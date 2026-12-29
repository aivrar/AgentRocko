"""Telemetry rows leave the thread doing the work.

P103: one telemetry row took about 1.4 s to save, most of it the commit, on the thread running a person's turn or a tool call.
A tool call wrote two and a turn several. All three sinks already fail open: a failed row is logged and the work goes on.
So moving the write changes when a row lands, not whether a failure can stop work.

One thread keeps the order, one row per transaction. That moves the wait, not the cost: under a busy run the queue can
grow, so the writer reports its backlog once a minute while it's busy, and at shutdown. W19.5: a full queue waits
up to FULL_WAIT_SECONDS for room, then drops the row and counts it (`dropped`, in each report, with a warning at most
once a minute), so memory stays bounded and a turn or tool thread never pays a slow synchronous commit exactly when
the store is under load. After `stop` the caller writes too. Rows dropped, or still queued when `stop` times out or
the process is killed, are lost from the telemetry store only: the operation log keeps its own line for each audit row.
A row failure that keeps repeating logs its traceback once a minute, with a count of the repeats in between.
"""
import collections
import logging
import math
import sqlite3
import threading
import time

LIMIT = 4096
REPORT_SECONDS = 60
FULL_WAIT_SECONDS = 0.05  # W19.5: how long a caller waits for room in a full queue before the row is dropped.
WARN_SECONDS = 60  # W19.5: at most one drop warning, and one traceback per repeating row failure, per minute.
STOP_SECONDS = 10
COALESCE_SECONDS = 0.25
BATCH_ROWS = 64  # Rows for one store per write_batch transaction (one commit).
# W7: a batch whose commit met a transient SQLite lock, with none of its rows saved, is written again
# up to this many times, waiting RETRY_SECONDS * attempt first. The store matches rows by identity,
# so a row written twice is saved once. The retries add at most 1.5 s, also while stop() drains.
BUSY_RETRIES = 2
RETRY_SECONDS = 0.5
logger = logging.getLogger(__name__)


def transient_lock_error(error):
    """True for SQLite's "database is locked" (SQLITE_BUSY/SQLITE_LOCKED): another connection held a lock."""
    if not isinstance(error, sqlite3.OperationalError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    if isinstance(code, int) and code & 0xFF in (5, 6):
        return True
    return "locked" in str(error).lower()


def batch_context(authority):
    """`authority.write_batch()` when it is a real context manager, else None (rows are then written one by one)."""
    if authority is None:
        return None
    try:
        manager = authority.write_batch()
    except Exception:
        return None
    kind = type(manager)
    if not (hasattr(kind, "__enter__") and hasattr(kind, "__exit__")):
        return None
    return manager


class TelemetryWriter:
    def __init__(self, *, limit=LIMIT, report=None, report_seconds=REPORT_SECONDS,
                 coalesce_seconds=COALESCE_SECONDS, full_wait_seconds=FULL_WAIT_SECONDS):
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be a positive integer")
        if not (isinstance(full_wait_seconds, (int, float)) and not isinstance(full_wait_seconds, bool)
                and math.isfinite(full_wait_seconds) and 0 <= full_wait_seconds <= 1.0):
            raise ValueError("full_wait_seconds must be a finite number from 0 to 1")
        if not (isinstance(coalesce_seconds, (int, float)) and not isinstance(coalesce_seconds, bool)
                and math.isfinite(coalesce_seconds) and 0 <= coalesce_seconds <= 1.0):
            raise ValueError("coalesce_seconds must be a finite number from 0 to 1")
        if report is not None and not callable(report):
            raise TypeError("report must be callable")
        self._limit = limit
        self._report_to = report
        self._report_seconds = report_seconds
        # CLI12: how long the writer waits after a row for more rows to the same store, so a quick
        # started/completed pair shares one transaction and one commit. stop() ends the wait at once.
        self._coalesce_seconds = float(coalesce_seconds)
        self._full_wait_seconds = float(full_wait_seconds)
        self._queue = collections.deque()
        lock = threading.RLock()
        self._ready = threading.Condition(lock)  # Rows queued (or stopping): wakes the writer.
        self._room = threading.Condition(lock)  # Rows taken off a full queue (or stopping): wakes waiting callers.
        self._stopping = False
        self._in_flight = 0
        self.written = 0
        self.inline = 0
        self.failed = 0
        self.dropped = 0
        self._next_drop_warning = 0.0
        # Writer thread only: error signature -> [next monotonic time a traceback may be logged, repeats since].
        self._failure_logs = {}
        self._reported = (0, 0, 0, 0)
        self._next_report = time.monotonic() + report_seconds
        self._thread = threading.Thread(target=self._run, name="ar-telemetry-writer", daemon=True)
        self._thread.start()

    def wrap(self, sink, *, stamp=False):
        """`stamp` keeps the time the row happened, for a sink that would otherwise take the time it is written."""
        if not callable(sink):
            raise TypeError("sink must be callable")

        def emit(value):
            item = dict(value)
            if stamp:
                item.setdefault("observed_at_ns", max(time.time_ns(), 1))
            warning = None
            with self._ready:
                if not self._stopping and len(self._queue) >= self._limit and self._full_wait_seconds > 0:
                    deadline = time.monotonic() + self._full_wait_seconds
                    while not self._stopping and len(self._queue) >= self._limit:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        self._room.wait(remaining)
                if self._stopping:
                    self.inline += 1
                elif len(self._queue) < self._limit:
                    self._queue.append((sink, item, time.monotonic()))
                    self._ready.notify()
                    return
                else:
                    # W19.5: still full. Never write inline on the caller's (turn, tool or request) thread.
                    self.dropped += 1
                    now = time.monotonic()
                    if now < self._next_drop_warning:
                        return
                    self._next_drop_warning = now + WARN_SECONDS
                    warning = (self.dropped, len(self._queue))
            if warning is not None:
                logger.warning("The telemetry queue is full: %d rows dropped so far (%d waiting)", *warning)
                return
            try:
                sink(item)
                with self._ready:
                    self.written += 1
            except Exception as error:
                with self._ready:
                    self.failed += 1
                self._log_failure("A telemetry row could not be written", error)

        return emit

    def pending(self):
        with self._ready:
            return len(self._queue) + self._in_flight

    def _run(self):
        while True:
            batch = []
            authority = None
            with self._ready:
                if not self._queue and not self._stopping:
                    self._ready.wait(max(0.05, self._next_report - time.monotonic()))
                if self._queue:
                    first = self._queue.popleft()
                    batch.append(first)
                    # W19.5 review2 P2-8: increment _in_flight at each dequeue under self._ready so pending()
                    # never drops to 0 while the writer releases the lock during coalescing.
                    self._in_flight += 1
                    authority = getattr(first[0], "_observability_authority", None)
                    if authority is not None:
                        coalesce_deadline = time.monotonic() + self._coalesce_seconds
                        while len(batch) < BATCH_ROWS:
                            if self._queue:
                                if getattr(self._queue[0][0], "_observability_authority", None) is not authority:
                                    break  # A row for another store stays queued for the next round.
                                batch.append(self._queue.popleft())
                                self._in_flight += 1
                                continue
                            if self._stopping or self._coalesce_seconds <= 0:
                                break
                            remaining = coalesce_deadline - time.monotonic()
                            if remaining <= 0:
                                break
                            self._ready.wait(remaining)
                elif self._stopping:
                    return
                if batch:
                    self._room.notify_all()  # W19.5: rows left the queue; a caller waiting on a full one may queue.
            if batch:
                try:
                    # Every round for a store, a single row included, goes through write_batch: the
                    # store's lock is taken once and its segment/collector metadata written once per commit.
                    manager = batch_context(authority)
                    if manager is not None:
                        attempt = 0
                        while not self._write_round(manager, batch, final=attempt >= BUSY_RETRIES):
                            attempt += 1
                            time.sleep(RETRY_SECONDS * attempt)
                            manager = batch_context(authority)
                            if manager is None:
                                self.failed += len(batch)
                                break
                    else:
                        for sink, item, _queued in batch:
                            try:
                                sink(item)
                                self.written += 1
                            except Exception as error:
                                self.failed += 1
                                self._log_failure("A telemetry row could not be written", error)
                finally:
                    with self._ready:
                        self._in_flight -= len(batch)
            if time.monotonic() >= self._next_report:
                self.report("minute")

    def _write_round(self, manager, batch, *, final):
        """Write one round in one write_batch. False (nothing counted) asks for one more try."""
        batch_state = None
        row_failures = 0
        try:
            with manager as batch_state:
                for r_sink, r_item, _ in batch:
                    try:
                        r_sink(r_item)
                        if batch_state["in_tx"]:
                            batch_state["uncommitted"] += 1
                        else:
                            batch_state["committed"] += 1
                    except Exception as error:
                        if (not final and transient_lock_error(error)
                                and not batch_state["committed"] and not batch_state["uncommitted"]):
                            # BEGIN met a transient lock before any row of this round was saved:
                            # leave write_batch (nothing to roll back) so the whole round is tried again.
                            raise
                        row_failures += 1
                        self._log_failure("A telemetry row could not be written", error)
        except Exception as error:
            committed = 0 if batch_state is None else batch_state["committed"]
            if not final and not committed and transient_lock_error(error):
                logger.warning("A telemetry batch met a locked store and is written again: %s", error)
                return False
            self.failed += row_failures
            if batch_state is not None:
                self.written += batch_state["committed"]
                self.failed += batch_state["uncommitted"]
            self._log_failure("A telemetry batch could not be committed", error)
        else:
            self.failed += row_failures
            if batch_state is not None:
                self.written += batch_state["committed"] + batch_state["uncommitted"]
        return True

    def _log_failure(self, message, error):
        """Log a failure with its traceback; the same failure repeating logs once a minute, with its repeat count.

        W19.5: a store that refuses every row (a full telemetry store, say) logged one traceback per row. The first
        occurrence of each failure is always logged in full. Called from the writer thread only.
        """
        key = (message, type(error).__name__, str(error)[:200])
        now = time.monotonic()
        with self._ready:
            entry = self._failure_logs.get(key)
            if entry is not None and now < entry[0]:
                entry[1] += 1
                return
            repeats = 0 if entry is None else entry[1]
            if entry is None and len(self._failure_logs) >= 64:
                self._failure_logs.clear()
            self._failure_logs[key] = [now + WARN_SECONDS, 0]
        if repeats:
            logger.error("%s (the same failure repeated %d times in the last minute)", message, repeats,
                         exc_info=(type(error), error, error.__traceback__))
        else:
            logger.error(message, exc_info=(type(error), error, error.__traceback__))

    def report(self, reason):
        """Send the backlog to `report`. Once a minute only if something changed or rows are waiting."""
        self._next_report = time.monotonic() + self._report_seconds
        with self._ready:
            oldest = self._queue[0][2] if self._queue else None
            details = {"reason": reason, "pending": len(self._queue) + self._in_flight, "written": self.written,
                       "inline": self.inline, "failed": self.failed, "dropped": self.dropped,
                       "oldest_wait_ms": None if oldest is None else round((time.monotonic() - oldest) * 1000)}
        counts = (self.written, self.inline, self.failed, self.dropped)
        if reason == "minute" and not details["pending"] and counts == self._reported:
            return None
        self._reported = counts
        if self._report_to is not None:
            try:
                self._report_to(details)
            except Exception:
                logger.exception("The telemetry backlog could not be reported")
        return details

    def stop(self, timeout=STOP_SECONDS):
        """Write what's queued for up to `timeout` seconds, report, and return how many rows are still waiting."""
        with self._ready:
            self._stopping = True
            self._ready.notify_all()
            self._room.notify_all()
        self._thread.join(timeout)
        self.report("shutdown")
        return self.pending()
