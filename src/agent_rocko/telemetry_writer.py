"""Telemetry rows leave the thread doing the work.

P103: one telemetry row took about 1.4 s to save, most of it the commit, on the thread running a person's turn or a tool call.
A tool call wrote two and a turn several. All three sinks already fail open: a failed row is logged and the work goes on.
So moving the write changes when a row lands, not whether a failure can stop work.

One thread keeps the order, one row per transaction. That moves the wait, not the cost: under a busy run the queue can
grow, so the writer reports its backlog once a minute while it's busy, and at shutdown. A full queue writes on the
caller's thread, so memory stays bounded and nothing is dropped while the process runs. After `stop` the caller writes
too. Rows still queued when `stop` times out, or when the process is killed, are lost from the telemetry store only:
the operation log keeps its own line for each audit row.
"""
import collections
import logging
import math
import sqlite3
import threading
import time

LIMIT = 4096
REPORT_SECONDS = 60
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
                 coalesce_seconds=COALESCE_SECONDS):
        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be a positive integer")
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
        self._queue = collections.deque()
        self._ready = threading.Condition()
        self._stopping = False
        self.written = 0
        self.inline = 0
        self.failed = 0
        self._reported = (0, 0, 0)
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
            with self._ready:
                if not self._stopping and len(self._queue) < self._limit:
                    self._queue.append((sink, item, time.monotonic()))
                    self._ready.notify()
                    return
                self.inline += 1
            sink(item)

        return emit

    def pending(self):
        with self._ready:
            return len(self._queue)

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
                    authority = getattr(first[0], "_observability_authority", None)
                    if authority is not None:
                        coalesce_deadline = time.monotonic() + self._coalesce_seconds
                        while len(batch) < BATCH_ROWS:
                            if self._queue:
                                if getattr(self._queue[0][0], "_observability_authority", None) is not authority:
                                    break  # A row for another store stays queued for the next round.
                                batch.append(self._queue.popleft())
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
                    sink, item, _queued = batch[0]
                    try:
                        sink(item)
                        self.written += 1
                    except Exception:
                        self.failed += 1
                        logger.exception("A telemetry row could not be written")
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
                        logger.exception("A telemetry row could not be written")
        except Exception as error:
            committed = 0 if batch_state is None else batch_state["committed"]
            if not final and not committed and transient_lock_error(error):
                logger.warning("A telemetry batch met a locked store and is written again: %s", error)
                return False
            self.failed += row_failures
            if batch_state is not None:
                self.written += batch_state["committed"]
                self.failed += batch_state["uncommitted"]
            logger.exception("A telemetry batch could not be committed")
        else:
            self.failed += row_failures
            if batch_state is not None:
                self.written += batch_state["committed"] + batch_state["uncommitted"]
        return True

    def report(self, reason):
        """Send the backlog to `report`. Once a minute only if something changed or rows are waiting."""
        self._next_report = time.monotonic() + self._report_seconds
        with self._ready:
            oldest = self._queue[0][2] if self._queue else None
            details = {"reason": reason, "pending": len(self._queue), "written": self.written,
                       "inline": self.inline, "failed": self.failed,
                       "oldest_wait_ms": None if oldest is None else round((time.monotonic() - oldest) * 1000)}
        counts = (self.written, self.inline, self.failed)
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
        self._thread.join(timeout)
        self.report("shutdown")
        return self.pending()
