"""Source281 (A, shadow): a durable record of every model call, for a thinking stop learned per route later.

Nothing here stops a call or slows one. A call hands its row to a bounded queue and returns; one background thread
writes. A full queue drops the row and counts it, a write that fails counts too, and neither reaches the call
(auditor 065441 item 11). It is tuning data: WAL with synchronous NORMAL, so a crash can lose the newest rows.

What a row answers. The stop Build 2 would enforce is the one CallWatch has today (model_call_watch.check): a call
armed with `stop_thinking`, with no text yet, ended once `now - started_at` reaches the limit. So the shadow stop is
learned and tested on that same clock, from the watch's start (process launch included), and `would_have_stopped`
applies exactly that rule. The time from the first event is kept beside it, with a marker for a call whose first
event never came (a keep-alive does not set it), so Build 2 can choose the other clock from data (item 13).

Learning, computed and stored, never enforced here:
- Samples are one key's calls of one measurement kind (a Grok thought, a Claude block, an HTTP delta and a Codex
  agent message are different things to time). An unwatched call has no first text and never feeds a stop.
- A completed call gives its first-text time. A call stopped for thinking too long is censored: it took at least
  its stop, and counts as that.
- The key falls back from (route, model, effort, role, kind) to (route, model, role, kind) to (route, model,
  kind), using the first with at least MIN_SAMPLES, else the start value.
- Below 100 samples: max(largest × 1.25, median × 4); from 100: the 99th percentile × 1.25. Clamped to
  [FLOOR, START]: it can only lower the stop, and the floor keeps a cold disk start after a restart from a false stop.
- If more than 2% of the samples were stopped, the stop is too tight to learn from: the start value stands.

Bounds: the newest MAX_ROWS_PER_KEY rows per route key and MAX_ROWS in all, trimmed in the insert's own transaction;
auto_vacuum is incremental from creation, so trimmed rows return their pages.
"""
from __future__ import annotations

import math
import os
import queue
import sqlite3
import stat
import threading
import time
from pathlib import Path

from .log_failure_note import note_failure

SCHEMA_VERSION = 2  # Source307a: 2 adds the step table.
START_STOP_SECONDS = 200.0  # model_call_watch.CLI_LIMITS.thinking: the ceiling a learned stop never passes.
FLOOR_SECONDS = 30.0
MIN_SAMPLES = 30
EARLY_SAMPLES = 5  # Source320a: a job's window for new ground is first set from this many finished jobs,
EARLY_MARGIN = 3.0  # with this wide a margin over the largest of them, until the route has MIN_SAMPLES.
MAX_ROWS_PER_KEY = 200
MAX_ROWS = 20_000
QUEUE_ROWS = 256
BUSY_TIMEOUT_SECONDS = 0.05
CENSORED_SHARE = 0.02
JOURNAL_LIMIT_BYTES = 4 * 1024 ** 2
CHECKPOINT_PAGES = 256
KINDS = frozenset({"grok_text", "claude_block", "codex_agent_message", "http_delta", "unwatched",
                   # Source291: a whole CLI job's longest gaps, by what it waited on (cli_job_watch).
                   "job_model_gap", "job_tool_gap", "job_quiet",
                   # Source320a: a job's longest stretch without new ground.
                   "job_new_gap"})
JOB_KINDS = {"job_model_gap": "longest_model_gap_s", "job_tool_gap": "longest_tool_run_s",
             "job_quiet": "longest_quiet_s", "job_new_gap": "longest_no_new_s"}
# A job stopped by one of these was still waiting: its value was at least what is recorded.
JOB_CENSORED_BY = {"job_model_gap": ("no_progress", "learned_quiet"), "job_new_gap": ("nothing_new",)}
# Characters sent, at about 3 a token: under 16k tokens, 16k to 64k, over 64k.
INPUT_BUCKETS = ((48_000, "under_16k"), (192_000, "16k_64k"))

_SCHEMA = (
    """CREATE TABLE call (
        id INTEGER PRIMARY KEY,
        recorded_at_ns INTEGER NOT NULL,
        route TEXT NOT NULL, transport TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('interactive', 'worker')),
        kind TEXT NOT NULL, armed INTEGER NOT NULL CHECK (armed IN (0, 1)),
        input_bucket TEXT NOT NULL,
        outcome TEXT NOT NULL,
        censored INTEGER NOT NULL CHECK (censored IN (0, 1)),
        seconds REAL NOT NULL,
        first_event_s REAL, first_text_s REAL, first_text_after_event_s REAL,
        first_event_missing INTEGER NOT NULL CHECK (first_event_missing IN (0, 1)),
        longest_gap_s REAL,
        shadow_stop_s REAL NOT NULL, shadow_basis TEXT NOT NULL,
        would_have_stopped INTEGER NOT NULL CHECK (would_have_stopped IN (0, 1)))""",
    "CREATE INDEX call_key ON call (route, model, effort, role, kind, id)",
    "CREATE INDEX call_kind ON call (route, model, kind, id)",
)
# Source307a: one row per workflow step attempt. step_key (operation, workload, attempt) makes a replayed write a no-op.
_STEP_SCHEMA = (
    """CREATE TABLE step (
        id INTEGER PRIMARY KEY,
        step_key TEXT NOT NULL UNIQUE,
        recorded_at_ns INTEGER NOT NULL,
        route TEXT NOT NULL, model TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('worker', 'reviewer', 'test', 'research')),
        kind TEXT NOT NULL CHECK (kind IN ('model', 'own_tools', 'host_test')),
        outcome TEXT NOT NULL,
        censored INTEGER NOT NULL CHECK (censored IN (0, 1)),
        seconds REAL NOT NULL CHECK (seconds >= 0))""",
    "CREATE INDEX step_route ON step (route, model, role, kind, id)",
)
STEP_ROLES = frozenset({"worker", "reviewer", "test", "research"})
STEP_KINDS = frozenset({"model", "own_tools", "host_test"})
MAX_STEP_ROWS_PER_KEY = 200
MAX_STEP_ROWS = 5_000
STEP_PERCENTILE = 0.9
STEP_MARGIN = 1.25


def input_bucket(chars: int) -> str:
    for bound, name in INPUT_BUCKETS:
        if chars < bound:
            return name
    return "over_64k"


def learned_stop(samples: list[tuple[float, bool]]) -> float | None:
    """The shadow stop from (seconds, censored) samples, or None when they can't set one."""
    if len(samples) < MIN_SAMPLES:
        return None
    if sum(1 for _, censored in samples if censored) > CENSORED_SHARE * len(samples):
        return START_STOP_SECONDS
    return min(START_STOP_SECONDS, max(FLOOR_SECONDS, _learned_value(sorted(seconds for seconds, _ in samples))))


def _learned_value(values: list[float]) -> float:
    """The learning rule itself, on sorted values, with no bounds."""
    if len(values) < 100:
        return max(values[-1] * 1.25, values[len(values) // 2] * 4)
    return values[min(len(values) - 1, int(0.99 * len(values)))] * 1.25


def job_window(samples: list[tuple[float, bool]], *, floor: float, start: float) -> tuple[float, str]:
    """Source320a: a route's window for new ground, from (longest stretch without new ground, censored) samples of
    its own finished jobs, and its basis. Under EARLY_SAMPLES jobs: `start` ("start"). From EARLY_SAMPLES: the largest
    x EARLY_MARGIN ("early"). From MIN_SAMPLES: the learning rule the stops use ("learned"). Its own bounds, not a
    stop's: never under `floor` (the job's alive limit), never over `start` (the ceiling it replaces). If more than
    CENSORED_SHARE of the jobs were stopped by the window it is too tight to learn from: `start` again."""
    if len(samples) < EARLY_SAMPLES or sum(1 for _, censored in samples if censored) > CENSORED_SHARE * len(samples):
        return start, "start"
    values = sorted(seconds for seconds, _ in samples)
    if len(values) < MIN_SAMPLES:
        return min(start, max(floor, values[-1] * EARLY_MARGIN)), "early"
    return min(start, max(floor, _learned_value(values))), "learned"


def would_have_stopped(row: dict, stop: float) -> bool:
    """CallWatch.check's thinking rule at `stop`: armed, no text by then, and the call lasted that long."""
    if not row["armed"]:
        return False
    text = row["first_text_s"]
    return (text is None or text >= stop) and row["seconds"] >= stop


class CallRecord:
    """One file, one writer thread. `submit` never blocks and never raises."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._queue: queue.Queue = queue.Queue(maxsize=QUEUE_ROWS)
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
        self.dropped = 0  # The queue was full.
        self.failed = 0  # The write failed (busy, disk, a bad row).
        self.written = 0
        self._reported = 0  # Source282: dropped + failed at the last trouble row.
        self._last_error: str | None = None

    def submit(self, row: dict) -> bool:
        try:
            self._ensure_thread()
            self._queue.put_nowait(row)
            return True
        except queue.Full:
            self.dropped += 1
        except Exception:  # A thread that can't start: the call still goes on.
            self.failed += 1
        return False

    def _ensure_thread(self) -> None:
        if self._thread is not None:
            return
        with self._start_lock:
            if self._thread is None:
                thread = threading.Thread(target=self._run, name="model-call-record", daemon=True)
                thread.start()
                self._thread = thread

    def _run(self) -> None:
        while True:
            row = self._queue.get()
            try:
                if row is None:
                    return
                self._write(row)
                self.written += 1
            except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as error:
                self.failed += 1
                self._last_error = type(error).__name__
                if self._db is not None and self._db.in_transaction:
                    try:
                        self._db.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
            finally:
                self._report_trouble()
                self._queue.task_done()

    def _report_trouble(self) -> None:
        """Source282: the first dropped or failed row, then every 100th more, as one operation-log row. On this
        thread, never the call's; a writer that never started can't report, and submit() counts that as failed."""
        trouble = self.dropped + self.failed
        if not trouble or (self._reported and trouble - self._reported < 100):
            return
        self._reported = trouble
        from . import model_call_watch
        log = model_call_watch._log
        if log is None:
            return
        try:
            log.emit(level="INFO", event_type="model_call.record_trouble", component="harness.model-call-record",
                     message="The model call record dropped or failed rows; calls were not affected",
                     details={**self.stats(), "last_error": self._last_error}, outcome="degraded", durable=False)
        except Exception:
            pass

    def flush(self, timeout: float = 5.0) -> bool:
        """For tests and a clean stop: wait until every row handed over so far is written or counted."""
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True

    def _connect(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink() or (self.path.exists() and not stat.S_ISREG(self.path.lstat().st_mode)):
            raise ValueError("model call record must be a regular file")
        db = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None, check_same_thread=False)
        try:
            if os.name != "nt":
                os.chmod(self.path, 0o600)
            db.execute("PRAGMA auto_vacuum=INCREMENTAL")  # Before the first table, so it holds from creation.
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
                raise ValueError("model call record could not use WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute(f"PRAGMA journal_size_limit={JOURNAL_LIMIT_BYTES}")
            db.execute(f"PRAGMA wal_autocheckpoint={CHECKPOINT_PAGES}")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN IMMEDIATE")
            try:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                        raise ValueError("unrecognized model call record")
                    for statement in _SCHEMA + _STEP_SCHEMA:
                        db.execute(statement)
                    db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                elif version == 1:  # Source307a: a record made before steps were kept gets their table.
                    for statement in _STEP_SCHEMA:
                        db.execute(statement)
                    db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                elif version != SCHEMA_VERSION:
                    raise ValueError("unsupported model call record version")
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        except BaseException:
            db.close()
            raise
        self._db = db
        return db

    def _samples(self, db, where: str, args: tuple) -> list[tuple[float, bool]]:
        rows = db.execute(
            "SELECT CASE WHEN censored THEN seconds ELSE first_text_s END, censored FROM call "
            f"WHERE {where} AND (censored = 1 OR (outcome = 'completed' AND first_text_s IS NOT NULL)) "
            "ORDER BY id DESC LIMIT ?", (*args, MAX_ROWS_PER_KEY)).fetchall()
        return [(float(seconds), bool(censored)) for seconds, censored in rows]

    def shadow_stop(self, db, row: dict) -> tuple[float, str]:
        if row["kind"] == "unwatched":
            return START_STOP_SECONDS, "start"
        levels = (
            ("key", "route = ? AND model = ? AND effort = ? AND role = ? AND kind = ?",
             (row["route"], row["model"], row["effort"], row["role"], row["kind"])),
            ("role", "route = ? AND model = ? AND role = ? AND kind = ?",
             (row["route"], row["model"], row["role"], row["kind"])),
            ("model", "route = ? AND model = ? AND kind = ?", (row["route"], row["model"], row["kind"])),
        )
        for basis, where, args in levels:
            value = learned_stop(self._samples(db, where, args))
            if value is not None:
                return value, basis
        return START_STOP_SECONDS, "start"

    def _write_step(self, row: dict) -> None:
        if row["role"] not in STEP_ROLES or row["kind"] not in STEP_KINDS:
            raise ValueError("unknown step role or kind")
        db = self._connect()
        db.execute("BEGIN IMMEDIATE")
        columns = ("step_key", "recorded_at_ns", "route", "model", "role", "kind", "outcome", "censored", "seconds")
        added = db.execute(
            f"INSERT OR IGNORE INTO step ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
            tuple(int(row[name]) if isinstance(row[name], bool) else row[name] for name in columns)).rowcount
        trimmed = 0
        if added:
            key = tuple(row[name] for name in ("route", "model", "role", "kind"))
            trimmed = db.execute(
                "DELETE FROM step WHERE route = ? AND model = ? AND role = ? AND kind = ? AND id NOT IN "
                "(SELECT id FROM step WHERE route = ? AND model = ? AND role = ? AND kind = ? ORDER BY id DESC LIMIT ?)",
                (*key, *key, MAX_STEP_ROWS_PER_KEY)).rowcount
            trimmed += db.execute("DELETE FROM step WHERE id < (SELECT id FROM step ORDER BY id DESC LIMIT 1 OFFSET ?)",
                                  (MAX_STEP_ROWS - 1,)).rowcount
        if trimmed:
            db.execute("PRAGMA incremental_vacuum(64)")
        db.execute("COMMIT")

    def _write(self, row: dict) -> None:
        if row.get("table") == "step":
            return self._write_step(row)
        if row["kind"] not in KINDS:
            raise ValueError("unknown measurement kind")
        db = self._connect()
        db.execute("BEGIN IMMEDIATE")
        # The stop learned from the calls before this one: what Build 2 would have used for it.
        stop, basis = self.shadow_stop(db, row)
        values = dict(row, shadow_stop_s=round(stop, 3), shadow_basis=basis,
                      would_have_stopped=int(would_have_stopped(row, stop)))
        columns = ("recorded_at_ns", "route", "transport", "model", "effort", "role", "kind", "armed",
                   "input_bucket", "outcome", "censored", "seconds", "first_event_s", "first_text_s",
                   "first_text_after_event_s", "first_event_missing", "longest_gap_s", "shadow_stop_s",
                   "shadow_basis", "would_have_stopped")
        db.execute(f"INSERT INTO call ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                   tuple(int(values[name]) if isinstance(values[name], bool) else values[name] for name in columns))
        trimmed = db.execute(
            "DELETE FROM call WHERE route = ? AND model = ? AND effort = ? AND role = ? AND kind = ? AND id NOT IN "
            "(SELECT id FROM call WHERE route = ? AND model = ? AND effort = ? AND role = ? AND kind = ? "
            "ORDER BY id DESC LIMIT ?)",
            (*tuple(row[name] for name in ("route", "model", "effort", "role", "kind")) * 2, MAX_ROWS_PER_KEY)).rowcount
        trimmed += db.execute("DELETE FROM call WHERE id <= (SELECT MAX(id) FROM call) - ?", (MAX_ROWS,)).rowcount
        if trimmed:
            db.execute("PRAGMA incremental_vacuum(64)")
        db.execute("COMMIT")

    def stats(self) -> dict:
        """Counts and the file's physical size (main file plus WAL), for the System page and the week report."""
        size = sum(item.stat().st_size for item in (self.path, Path(str(self.path) + "-wal")) if item.exists())
        return {"written": self.written, "dropped": self.dropped, "failed": self.failed, "bytes": size}


_record: CallRecord | None = None


def use_record(path: Path | None) -> None:
    """Handed the record's file once at the app's start. Unset in tests and short-lived tools: nothing is kept."""
    global _record
    _record = None if path is None else CallRecord(path)


def current() -> CallRecord | None:
    return _record


def _forget_in_child() -> None:
    # A forked child has no writer thread, and the queue's lock may have been held at the fork.
    global _record
    _record = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_forget_in_child)


def note(*, watch, route: str, transport: str, model: str | None, effort: str, kind: str, request,
         started_at: float, error: BaseException | None) -> None:
    """Build one row from what the call already knows and hand it over. Never raises, never waits."""
    record = _record
    if record is None:
        return
    try:
        from .model_provider import ModelRequest
        messages = request.messages if isinstance(request, ModelRequest) else ()
        stream = isinstance(request, ModelRequest) and request.stream
        input_chars = sum(len(message.content) for message in messages)
        code = None if error is None else getattr(error, "code", None) or type(error).__name__
        reason = getattr(error, "watch_reason", None) if error is not None else None
        if watch is not None:
            summary = watch.summary()
            first_event, first_text = summary["first_event_seconds"], summary["first_text_seconds"]
            seconds, gap = summary["seconds"], summary["longest_gap_seconds"]
            armed = bool(watch.limits.stop_thinking and watch.limits.enforce)
        else:
            kind, first_event, first_text, gap, armed = "unwatched", None, None, None, False
            seconds = round(max(0.0, time.time() - started_at), 3)
        outcome = "completed" if error is None else (f"stopped:{reason}" if reason else f"failed:{code}")
        record.submit({
            "recorded_at_ns": time.time_ns(), "route": str(route), "transport": str(transport),
            "model": str(model or "configured-default"), "effort": str(effort),
            "role": "interactive" if stream else "worker", "kind": kind, "armed": armed,
            "input_bucket": input_bucket(input_chars), "outcome": outcome[:80],
            "censored": reason == "thinking_too_long", "seconds": seconds,
            "first_event_s": first_event, "first_text_s": first_text,
            "first_text_after_event_s": (None if first_text is None or first_event is None
                                         else round(first_text - first_event, 3)),
            "first_event_missing": first_event is None, "longest_gap_s": gap,
        })
    except Exception:
        if record is not None:
            record.failed += 1


def note_job(*, route: str, transport: str, model: str | None, effort: str, outcome) -> None:
    """Source291: one row per job-mode kind, its value the job's longest gap of that kind. Never raises, never waits.
    A job stopped for going quiet is censored: its gap was at least that long."""
    record = _record
    if record is None:
        return
    try:
        watch = outcome.watch
        reason = outcome.stopped_by
        result = "completed" if outcome.ok else (f"stopped:{reason}" if reason else f"failed:{outcome.code}")
        for kind, field in JOB_KINDS.items():
            value = watch.get(field)
            if not isinstance(value, (int, float)) or value <= 0:
                continue
            record.submit({
                "recorded_at_ns": time.time_ns(), "route": str(route), "transport": str(transport),
                "model": str(model or "configured-default"), "effort": str(effort), "role": "worker",
                "kind": kind, "armed": False, "input_bucket": "job", "outcome": result[:80],
                "censored": reason in JOB_CENSORED_BY.get(kind, ()),
                "seconds": float(watch.get("seconds") or 0.0), "first_event_s": None,
                "first_text_s": round(float(value), 3), "first_text_after_event_s": None,
                "first_event_missing": True, "longest_gap_s": round(float(value), 3)})
    except Exception:
        if record is not None:
            record.failed += 1


def note_step(*, step_key: str, route: str, model: str | None, role: str, kind: str, outcome: str, censored: bool,
              seconds: float) -> None:
    """Source307a: one workflow step attempt as it ended. Never raises, never waits."""
    record = _record
    if record is None:
        return
    try:
        record.submit({"table": "step", "step_key": str(step_key)[:256], "recorded_at_ns": time.time_ns(),
                       "route": str(route), "model": str(model or "configured-default"), "role": str(role),
                       "kind": str(kind), "outcome": str(outcome)[:80], "censored": bool(censored),
                       "seconds": round(max(0.0, float(seconds)), 3)})
    except Exception:
        record.failed += 1


def step_allowance(samples: list[float]) -> float | None:
    """Source307a: the 90th percentile (nearest rank) x 1.25 of a route's step seconds, from MIN_SAMPLES; None
    before. No clamp: a step allowance is a size, not a stop."""
    if len(samples) < MIN_SAMPLES:
        return None
    ordered = sorted(samples)
    return ordered[math.ceil(STEP_PERCENTILE * len(ordered)) - 1] * STEP_MARGIN


def _sqlite_busy(error: BaseException) -> bool:
    """A busy or locked file, by SQLite's primary code (its extended codes too: BUSY_SNAPSHOT, LOCKED_SHAREDCACHE and
    the like), as harness_event_store.is_sqlite_busy reads it; never by text."""
    code = getattr(error, "sqlite_errorcode", None)
    return (isinstance(error, sqlite3.OperationalError) and type(code) is int
            and code & 0xff in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED))


def learned_step_allowance(*, route: str, model: str | None, role: str, kind: str) -> float | None:
    """Source307a: the step allowance for this route, model, role and kind, or None (use the start value). Completed
    steps and censored ones (at least their seconds) count; fast failures don't. Read through its own read-only
    connection, so the writer thread is never touched. Never raises."""
    record = _record
    if record is None or not record.path.exists():
        return None
    try:
        db = sqlite3.connect(f"file:{record.path}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_SECONDS)
        try:
            rows = db.execute(
                "SELECT seconds FROM step WHERE route = ? AND model = ? AND role = ? AND kind = ? "
                "AND (censored = 1 OR outcome IN ('completed', 'waiting_children')) ORDER BY id DESC LIMIT ?",
                (str(route), str(model or "configured-default"), str(role), str(kind), MAX_STEP_ROWS_PER_KEY)).fetchall()
        finally:
            db.close()
    except Exception as noted:
        # A busy or locked file is asked again by the next call.
        if not _sqlite_busy(noted):
            note_failure("model_call_record.step_allowance_read_failed",
                         "The call record could not be read for a step's learned allowance; "
                         "the start allowance was used.",
                         component="model_call_record", error=noted, code="step_allowance_unreadable",
                         route=route, step_kind=kind, role=role)
        return None
    return step_allowance([float(seconds) for seconds, in rows])


def _job_samples(route: str, model: str | None, kind: str) -> list[tuple[float, bool]]:
    """One route's newest samples of one job kind. Read through its own read-only connection, so the writer thread
    is never touched. Never raises: no record, or one that can't be read, gives none."""
    record = _record
    if record is None or not record.path.exists():
        return []
    try:
        db = sqlite3.connect(f"file:{record.path}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_SECONDS)
        try:
            return record._samples(db, "route = ? AND model = ? AND kind = ?",
                                   (str(route), str(model or "configured-default"), kind))
        finally:
            db.close()
    except Exception as noted:
        # A busy or locked file is asked again by the next call.
        if not _sqlite_busy(noted):
            note_failure("model_call_record.job_samples_read_failed",
                         "The call record could not be read for a job's learned limits; "
                         "the start values were used.",
                         component="model_call_record", error=noted, code="job_samples_unreadable",
                         route=route, job_kind=kind)
        return []


def learned_job_gap(*, route: str, model: str | None) -> tuple[float | None, float | None]:
    """Source291: (a stop, only with MIN_SAMPLES; a warning, from the first sample) for a job's quiet model wait."""
    samples = _job_samples(route, model, "job_model_gap")
    if not samples:
        return None, None
    warning = min(START_STOP_SECONDS, max(FLOOR_SECONDS, max(seconds for seconds, _ in samples) * 1.25))
    return learned_stop(samples), warning


def learned_job_window(*, route: str, model: str | None, floor: float, start: float) -> tuple[float, str]:
    """Source320a: this route's window for new ground and its basis (job_window), from its own finished jobs."""
    return job_window(_job_samples(route, model, "job_new_gap"), floor=floor, start=start)
