"""Source340a (baby step 6, build 2): a disposable search index beside AR's logs.

One background thread reads the log files the way any reader may: it lists them, opens each, reads the whole lines
written since its cursor, and closes it. It never runs inside `emit`, never takes `operations.lock`, and holds no file
open between passes (on Windows it opens with delete-sharing, so a rotation's rename can never fail on its account).
A rotated file is followed by its identity (a hash of its first line), not by its name or offset alone, so
`operations.jsonl` -> `.pending` -> `.gz` is one file to the index. A file the log has deleted takes its rows with it.

The index is disposable: `<log root>/index/log-index.sqlite3` holds nothing the logs don't, and a missing, old or
unreadable index is deleted and rebuilt from the logs. Its own failures are counted and reported at most once a minute
in one `log_index.failures` row; they can never fail, slow or block a log write or a call. Searches read it with their
own short-lived connections, each within a time budget, and say what they covered; when it is missing, behind or below
the time asked, the caller falls back to the linear scan.

`task_links` holds the ties between task IDs, each side with its kind: every row that carries two of the declared ID
kinds (a task_ids block) ties them, and so does an `ids.linked` row's parent and child. One task ID of any kind expands
through them to the workflow, its rounds, its step attempts, its jobs and its requests.

Fix round (R4-R10): any per-file error leaves the store behind and forgets nothing that pass; a line longer than a chunk
is skipped to its next newline and counted; an asked pass starts at once; correlation IDs and every query run in SQL
within a time budget; the cap measures the pages in use; trimming goes oldest first by time and keeps a floor per store;
ties keep their kinds; `contains` compares casefolded text exactly as the scan does.
"""

from __future__ import annotations

import contextlib
import errno
import gc
import gzip
import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time
import zlib
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from . import log_failure
from .log_failure import _FACT_CHECKS, FACT_NAMES, FAILURE_KINDS, _code_value, _words_value, failure_of
from .operation_debug_log import TASK_ID_KINDS, archive_stamp_ns, log_disk_cap_bytes, log_history_days


def _failure_rules_id() -> str:
    """lf1: the failure rules' identity (log_failure.py's bytes). The index keeps each row's failure as read when the
    row was indexed, so other rules make it another index: rebuilt from the logs, like any old schema."""
    try:
        return hashlib.sha256(Path(log_failure.__file__).read_bytes()).hexdigest()[:12]
    except OSError:
        return "unread"


# lf7: the shape of a format ID (INDEX_SCHEMA): a short version token, a colon, hex. An old value of any other shape is
# said as "other" (a row says fixed words only).
_FORMAT_ID = re.compile(r"[a-z0-9][a-z0-9.]{0,15}:[0-9a-f]{1,64}")
_NS_MAX = 2**63 - 1


class _OtherFormat(Exception):
    """lf7: a readable index of another format (schema, or the failure rules it was built with). Rebuilt as planned;
    not a failure. `standing`: where it stood (floors, files read whole, ties), read and checked before its files go;
    None when it could not be, and `unread` is then the error's class."""

    def __init__(self, found: str, standing: tuple | None = None, unread: str | None = None) -> None:
        super().__init__("log index of another format")
        self.found = found
        self.standing = standing
        self.unread = unread


class _BadStanding(ValueError):
    """lf7: an old index's standing that does not have the shape this build writes."""


class _CapNotRows(Exception):
    """lf7: the index is over its cap and removing rows can't bring it under: what is over is not rows (ties)."""


class _TrimStopped(Exception):
    """bf2 (B3): a trim past the cap ended above its target with no rows left, or as rows freed no page (spin)."""


class _CountsDrifted(Exception):
    """bf2 (B7): a file's kept row count did not match its rows; the counts are made again."""


class _Rounds:
    """bf2 (B2): the size of the next retention round of one kind (rows, or pages for the vacuum), about
    TRIM_ROUND_SECONDS of work. A trim starts with TRIM_FIRST_ROUND_ROWS; a round that took all it asked for lets
    the next be at most twice as large; a pace (rows a second) is read only from a round of at least
    TRIM_MIN_ROUND_ROWS that took at least TRIM_MIN_PACE_SECONDS, and then the next is never more than that pace
    times TRIM_ROUND_SECONDS (it shrinks on a slow disk); always within TRIM_MIN_ROUND_ROWS..TRIM_MAX_ROUND_ROWS."""

    def __init__(self) -> None:
        self.size = TRIM_FIRST_ROUND_ROWS

    def reset(self) -> None:
        self.size = TRIM_FIRST_ROUND_ROWS

    def done(self, asked: int, removed: int, took: float) -> None:
        size = 2 * asked if removed >= asked else asked
        if removed >= TRIM_MIN_ROUND_ROWS and took >= TRIM_MIN_PACE_SECONDS:
            size = min(size, int(removed / took * TRIM_ROUND_SECONDS))
        self.size = max(TRIM_MIN_ROUND_ROWS, min(TRIM_MAX_ROUND_ROWS, size))


def _rebuild_code(error: BaseException) -> str:
    """lf7: a fixed code for why an index could not be opened (never the message)."""
    name = getattr(error, "sqlite_errorname", None)
    if isinstance(name, str) and re.fullmatch(r"SQLITE_[A-Z_]{1,40}", name):
        return name
    if isinstance(error, OSError) and error.errno in errno.errorcode:
        return errno.errorcode[error.errno]
    if isinstance(error, ValueError):
        return "schema_missing"
    return "unreadable"


INDEX_FOLDER = "index"
INDEX_NAME = "log-index.sqlite3"
INDEX_SCHEMA = "lf1.3:" + _failure_rules_id()  # Rebuild indexes whose live-file cursors may have crossed a rotation.
FAILURE_GROUPS = 40  # lf1: a failure count by kind, code, event type or component names at most this many.
# The stores this index covers, by folder under the log root ("" is the root itself). Others are not covered yet.
STORE_FOLDERS = {"main": "", "reads": "reads"}
PASS_SECONDS = 5.0  # A pass at least this often; a wake (a row was written) brings the next one sooner.
MIN_PASS_GAP_SECONDS = 1.0  # Wake-driven passes no closer than this, so a busy log is read in batches.
ASKED_PASS_GAP_SECONDS = 0.1  # A pass a search asked for starts at once, never closer than this to the last.
PASS_BUDGET_SECONDS = 5.0  # A pass reads whole files until this much time is spent; the rest waits for the next.
CHUNK_BYTES = 4 * 1024 * 1024  # Read and committed per step.
BACKFILL_PAUSE_SECONDS = 0.05  # Between chunks of a long file, so the server's threads keep the CPU.
MESSAGE_CHARS = 1024  # The part of a message `contains` searches (the scan reads the same part).
REPORT_SECONDS = 60.0
MAX_EXPANDED_IDS = 256
MAX_EXPANSION_ROUNDS = 4
QUERY_BUDGET_SECONDS = 2.0  # Every index query (search, ties, event types) stops by this and says so.
QUERY_TIMEOUT_SECONDS = 0.5  # Waiting on SQLite's own lock, which WAL readers rarely meet.
CATCH_UP_WAIT_SECONDS = 2.0
# Source342a (X1): the index may never slow AR's start or its work. No pass before AR serves (ready(), from cli.py just
# before the listener serves), or, with no such signal, before this fixed wait after the thread starts.
READY_FALLBACK_SECONDS = 600.0
# While behind (until the first catch-up), after each piece of work the thread rests this many times as long as the
# work took: at most a quarter of one core, and AR's own threads keep the rest. Then the ordinary passes, as before.
# BF1: the share is kept over the whole backfill: the rest owed is this many times all its work (its commits and .gz
# skips included) less the rests already taken; one rest is at most BACKFILL_MAX_REST_SECONDS and the rest of the debt
# is carried to the next rests (w5: up to BACKFILL_MAX_REST_DEBT_SECONDS; what is owed above it is dropped).
# bf3: after caught_up the first housekeeping step waits until what is left is paid (_pay_rest), paid in the gaps and
# in each pass only up to its next read of new rows (F6: the debt never holds a pass).
BACKFILL_REST_FACTOR = 3.0
BACKFILL_CHUNK_START = 256 * 1024  # A backfill chunk's first size; then sized to take about BACKFILL_CHUNK_SECONDS.
BACKFILL_CHUNK_MIN = 64 * 1024
BACKFILL_CHUNK_SECONDS = 0.1  # Well under a second, so a rest comes often.
EXTENT_EVENT_TYPES = 40  # X4: a task's count per event type names at most this many types.
# Fix round: one rest's ceiling (Y2), so a disk stall never turns into a rest three times as long (BF1: what is left
# owed is carried, not dropped); and a task's outline gets at most this much of its query's own budget (Y7), so it never
# adds seconds to a page.
BACKFILL_MAX_REST_SECONDS = 2.0
# w5: the most rest ever owed. Live, one slow cold read left a minute of rest to pay and held caught_up 62 s.
BACKFILL_MAX_REST_DEBT_SECONDS = 4.0
EXTENT_BUDGET_SECONDS = 0.5
# Fix Z2: how many SQLite steps between two checks of a query's deadline. Each check takes the GIL, and with another
# Python thread busy each one waits for it. Measured on a made-up index of 496,400 rows with one busy thread: at 2000 a
# store-wide event_types took 29 s (0.5 s idle); at 100000, 1.3 s, and every query still stopped within 0.06 s of its
# deadline (at 500000 one went 0.12 s past). Source345a letter.
PROGRESS_STEPS = 100000
JOURNAL_SIZE_LIMIT_BYTES = 64 * 1024 * 1024  # The WAL is cut back to this after a checkpoint.
# bf2 (V4): the failures counts' own index: every column they count, for the failure rows only, so a count reads
# this index alone, never the rows. Made with the tables of a new or rebuilt index only, where it costs nothing; a
# carried index counts with rows_failed as before (the format ID does not move: an index without it is the same
# format; the planner picks). Made on a carried index it was one statement of 72-203 s on a cold disk at live scale.
# w5: a new index no longer makes rows_failed (the cover answers its queries); one that has the cover drops it.
# bf2 (round b, B2): a retention round is sized to about this much work (_Rounds): every trim's first round removes
# TRIM_FIRST_ROUND_ROWS; the next at most twice the last, never past the measured pace. At live scale one 5,000-row
# round took 53 s on a cold disk and 3 s warm: a fixed size cannot keep a pass's budget.
TRIM_ROUND_SECONDS = 1.0
TRIM_FIRST_ROUND_ROWS = 50  # w5: was 250; live, a cold disk's trimmed stage took 53.8 s.
TRIM_MIN_ROUND_ROWS = 50
TRIM_MAX_ROUND_ROWS = 2000
TRIM_MIN_PACE_SECONDS = 0.05  # bf2 (B2): a round shorter than this (or of under TRIM_MIN_ROUND_ROWS) is no pace.
TRIM_INTERVAL_SECONDS = 900.0  # Routine retention runs at most once per 15 min unless byte/row pressure is high.
TRIM_PRESSURE_ROWS = 50_000  # High-water ingested rows since the last retention sweep that bypasses the interval.
TRIM_PASS_BUDGET_SECONDS = 0.75  # Routine retention budget per pass, well under the 2s reader IndexTimeout budget.
REST_PAID_SECONDS = 0.001  # bf2 (B1): a rest owed under this is paid.
# w5: free pages are given back only while at least this many are free; fewer are left for SQLite to use again.
VACUUM_MIN_FREE_PAGES = 1024
FAILURE_COVER_SQL = ("CREATE INDEX IF NOT EXISTS rows_failed_cover ON rows(store, occurred_ns, failure_kind, "
                     "failure_code, event_type, component) WHERE failed = 1")
_ARCHIVE = re.compile(r"^operations\.(\d{8}T\d{12}Z)\.[0-9a-f]{8}\.jsonl\.(gz|pending)$")
_LIVE = "operations.jsonl"


class Budget:
    """bud1 (U1): the time an index query of one read may take: up to `deadline_ns`, the read's own deadline less the
    scan's margin, on `clock` (the clock that deadline is read by; time.monotonic_ns). `word` says which bound it is
    (request: the caller's deadline; task_budget: the end of the run the call is made under, when that is earlier).
    Every query of the read gets only what is left of it; once one runs out, the read is spent (ran_out) and no
    further statement of it starts. `said`: the facts of its one query_timed_out row (the seconds that query had).
    A query with no Budget has QUERY_BUDGET_SECONDS (word "default"), as before bud1."""

    def __init__(self, deadline_ns: int, word: str, clock=None, cancelled=None) -> None:
        self.deadline_ns, self.word, self.clock = deadline_ns, word, clock or time.monotonic_ns
        self.cancelled = cancelled  # F3b: the read's own cancel check (Stop, the workflow's end), or None.
        self.ran_out: str | None = None  # F6: the statement that ran out of the read's own time, the first one.
        self.said: dict | None = None  # F6: the one log_index.query_timed_out row of this read (its facts).
        self.was_cancelled = False  # F3b: a statement this read began was stopped by its cancel check.

    def seconds(self) -> float:
        return max(0.0, (self.deadline_ns - self.clock()) / 1e9)


class IndexTimeout(Exception):
    """An index query ran out of its time budget (QUERY_BUDGET_SECONDS). Source345a: `stage` names the query."""

    def __init__(self, stage: str) -> None:
        super().__init__(stage)
        self.stage = stage


def open_for_read(path: Path):
    """A binary reader that never stands in the way of the log's own rename or unlink. POSIX allows both while a
    file is open; on Windows that needs FILE_SHARE_DELETE, which Python's open() does not ask for."""
    if sys.platform != "win32":
        return open(path, "rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel32.CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE]
    handle = create(str(path), 0x80000000, 0x1 | 0x2 | 0x4, None, 3, 0x80, None)  # GENERIC_READ, share all
    if handle is None or handle == wintypes.HANDLE(-1).value:
        error = ctypes.get_last_error()
        if error in (2, 3):
            raise FileNotFoundError(str(path))
        raise OSError(error, "cannot open log file for reading", str(path))
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0)), "rb")


def _archive_key(name: str) -> str:
    match = _ARCHIVE.match(name)
    return match.group(1) if match else ""


def store_files(root: Path) -> list[Path]:
    """The log files of one store, oldest first, the live file last. Listed, never locked."""
    try:
        names = [entry.name for entry in os.scandir(root) if entry.is_file(follow_symlinks=False)]
    except FileNotFoundError:
        return []
    archives = sorted((name for name in names if _ARCHIVE.match(name)), key=_archive_key)
    return [root / name for name in archives] + ([root / _LIVE] if _LIVE in names else [])


def fold(text: str) -> str:
    """The one text comparison of `contains`, for the index and the scan alike: the message's first MESSAGE_CHARS
    characters, casefolded (full Unicode folding, not SQLite's ASCII-only LIKE)."""
    return text[:MESSAGE_CHARS].casefold()


def row_failure(record: Mapping[str, Any], on_error: Callable[[BaseException], None] | None = None
                ) -> dict[str, Any] | None:
    """lf1: a row's failure, one answer for the index and the scan: the writer's stamped `failure` block when the row
    has one, else log_failure.failure_of read from the row itself (old rows, guardian rows). None: not a failure. A row
    the rules can't read counts as no failure on both paths alike (`on_error` hears of it). Fix 5: a stamped block is
    never passed on whole: the answer is built from its permitted fields only, under log_failure's own bounds (kind from
    the closed list, the code and words bounded, the six typed facts); a block without a valid kind and code is read
    as no stamp (derived)."""
    stamped = record.get("failure")
    code = _code_value(stamped.get("code")) if isinstance(stamped, Mapping) else None
    if code is not None and stamped.get("kind") in FAILURE_KINDS:
        facts = stamped.get("facts") if isinstance(stamped.get("facts"), Mapping) else {}
        return {"kind": stamped["kind"], "code": code, "words": _words_value(stamped.get("words")),
                "facts": {name: value for name in FACT_NAMES
                          if (value := _FACT_CHECKS[name](facts.get(name))) is not None}}
    try:
        found = failure_of(record)
    except Exception as error:
        if on_error is not None:
            on_error(error)
        return None
    return dict(found) if isinstance(found, Mapping) else None


def failure_text(failure: Mapping[str, Any] | None) -> str | None:
    """lf1: the failure's code and words as `contains` compares them (folded like a message), or None."""
    if not failure:
        return None
    parts = [failure.get(key) for key in ("code", "words")]
    return fold(" ".join(part for part in parts if isinstance(part, str))) or None


def _task_ids(value: Any) -> list[tuple[str, str]]:
    """The declared task-ID kinds in a mapping, as (kind, value) pairs; qualifiers and shared kinds never count."""
    if not isinstance(value, Mapping):
        return []
    found = []
    for kind in TASK_ID_KINDS:
        item = value.get(kind)
        if isinstance(item, str) and 0 < len(item) <= 512:
            found.append((kind, item))
    return found


def row_ids_and_links(record: Mapping[str, Any]) -> tuple[list[tuple[str, str]], list[tuple[tuple[str, str],
                                                                                              tuple[str, str]]]]:
    """A row's task IDs, and the ties it makes: its correlation's IDs with each other, and with an `ids.linked` row's
    parent and child IDs. Each side of a tie keeps its kind; both directions are searched."""
    ids = _task_ids(record.get("correlation"))
    tied = list(ids)
    if record.get("event_type") == "ids.linked" and isinstance(record.get("details"), Mapping):
        for side in ("parent", "child"):
            tied += _task_ids(record["details"].get(side))
    pairs = list(dict.fromkeys(tied))
    links = [(pairs[0], other) for other in pairs[1:] if other[1] != pairs[0][1]] if len(pairs) > 1 else []
    return ids, links


NO_VALUE = "(none)"  # lf1: a failure count's name for rows with no value in that field.
FAILURE_COUNTS = (("by_kind", "failure_kind"), ("by_code", "failure_code"), ("by_event_type", "event_type"),
                  ("by_component", "component"))  # lf1: each count's name and its column (the row's field).


def split_correlation(correlation: Mapping[str, Any] | None) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """The correlation pairs the index holds (row_ids: a task-ID kind with one ID), and the keys it can only test on
    the rows themselves."""
    sql_ids, python_keys = [], {}
    for key, value in dict(correlation or {}).items():
        if key in TASK_ID_KINDS and isinstance(value, str) and 0 < len(value) <= 512:
            sql_ids.append((key, value))  # Exactly the pairs row_ids holds for the row's correlation.
        else:
            python_keys[key] = value
    return sql_ids, python_keys


class _Read:
    """One read-only connection with a time budget: SQLite's progress handler interrupts a query past the deadline."""

    def __init__(self, path: Path, budget: float, cancelled=None) -> None:
        if not path.exists():
            raise FileNotFoundError(str(path))
        self.started = time.monotonic()
        self.budget = budget  # Source345a: said in the row of a query that ran out of time.
        self.timed_out = False
        self.cancelled = False  # bud1 (F3b): stopped by the read's cancel check, not by its time.
        self._cancelled_check = cancelled
        self.word, self.owner = "default", None  # bud1 (U5, F6): the budget's word, and its Budget (or None).
        self._guard = threading.Lock()  # idx2 (I3b): the timer's interrupt and close() never overlap.
        self._timer: threading.Timer | None = None
        self._closed = False
        self.db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=QUERY_TIMEOUT_SECONDS)
        self.db.execute("PRAGMA query_only=ON")
        self.db.execute("PRAGMA cache_size=-16384")  # w5: a 16 MiB page cache per read.
        self.db.set_progress_handler(self._progress, PROGRESS_STEPS)
        self.deadline = self.started + budget

    @property
    def deadline(self) -> float:
        return self._deadline

    @deadline.setter
    def deadline(self, value: float) -> None:
        """idx2 (I3b): the progress handler is called only every PROGRESS_STEPS steps, and one step on a slow disk can
        take seconds (live: 12.4 s on a 2 s budget). A timer at the deadline interrupts this read's own connection,
        which SQLite looks at between rows. Set again (the extent's shorter deadline): the timer moves with it."""
        self._deadline = value
        with self._guard:
            self._arm()

    def _arm(self) -> None:
        """Under the guard: one timer, at the deadline."""
        if self._timer is not None:
            self._timer.cancel()
        self._timer = None
        if self._closed:
            return
        wait = max(0.0, self._deadline - time.monotonic())
        if self._cancelled_check is not None:  # bud1 (F3b): wakes in steps to look at the read's cancel check.
            wait = min(wait, QUERY_BUDGET_SECONDS)
        timer = threading.Timer(wait, self._interrupt)
        timer.daemon = True
        try:
            timer.start()
        except RuntimeError:  # No thread to spare: the progress handler still checks, as before.
            return
        self._timer = timer

    def _interrupt(self) -> None:
        stop = False
        if self._cancelled_check is not None and time.monotonic() < self._deadline:
            try:  # bud1 (F3b): outside the guard, so a slow check never holds up close().
                stop = bool(self._cancelled_check())
            except Exception:
                stop = False
        with self._guard:  # Never after close(), never on another connection, never before the deadline.
            if self._closed or self._timer is not threading.current_thread():
                return  # Closed, or a timer since replaced.
            if not stop and time.monotonic() < self._deadline:
                self._arm()  # R6: woke early: armed again for the rest.
                return
            self.timed_out = True
            self.cancelled = stop
            self.db.interrupt()

    def _progress(self) -> int:
        if time.monotonic() > self.deadline:
            self.timed_out = True
            return 1  # Interrupts the statement: sqlite3.OperationalError("interrupted").
        return 0

    def late(self) -> bool:
        if time.monotonic() > self.deadline:
            self.timed_out = True
        return self.timed_out

    def check(self) -> None:
        """Out of time already (before or between statements): stop as an interrupted statement would."""
        if self.late():
            raise sqlite3.OperationalError("interrupted")

    def close(self) -> None:
        with self._guard:  # idx2 (I3b): once closed, the timer does nothing.
            self._closed = True
            if self._timer is not None:
                self._timer.cancel()
        try:
            self.db.close()
        except sqlite3.Error:
            pass


class LogIndex:
    """The index and its one writer thread. Every public method is safe to call from any thread and never raises
    into a log write."""

    def __init__(self, log_root: str | Path, *, report: Callable[[str, str, dict], None] | None = None,
                 clock: Callable[[], int] = time.time_ns) -> None:
        self.log_root = Path(os.path.abspath(os.fspath(log_root)))
        self.path = self.log_root / INDEX_FOLDER / INDEX_NAME
        self.history_ns = log_history_days() * 86400 * 10**9  # The person's history days and the index's part of
        self.cap_bytes = log_disk_cap_bytes("index")  # the disk cap (Settings, exported at start).
        self._report = report
        self._clock = clock
        self._wake = threading.Event()  # A row was written.
        self._asked = threading.Event()  # A search wants a pass now.
        self._stop = threading.Event()
        self._passed = threading.Condition()
        self._asks = 0  # Searches that asked for a pass, and the last of them a finished pass had seen first.
        self._served = 0
        self._thread: threading.Thread | None = None
        self._db: sqlite3.Connection | None = None
        self._failures: dict[str, int] = {}
        self._failures_reported_at = 0.0
        # Rows the retention removed and not yet said: one log_index.trimmed row at most every REPORT_SECONDS (lf7).
        self._trimmed = {"older_than_history": 0, "over_cap": 0, "passes": 0, "rounds": 0}
        self._trimmed_reported_at = 0.0
        self._behind: dict[str, int] = {}  # Bytes (or files, at least 1) not yet read, per store, at the last pass.
        self._last_pass_ns = 0
        self._last_pass_end = 0.0
        # idx2 (R2, R3): the last finished pass's start and end, on the clock that never steps (None: none yet).
        self._last_pass_mono: tuple[float, float] | None = None
        self._caught_up_said = False
        # early1 (E1): the index was opened as it stood (no rebuild) and had said caught_up once before (its meta
        # marker): None until _connect ran; False after any rebuild (_forget_passes).
        self._carried: bool | None = None
        self._marker_owed = False  # early1 (V7): caught_up said, its meta marker not written yet (tried each pass).
        # early1 (V3): each listed file's identity by its path and (device, inode, size, mtime): first lines are read
        # once (w5: by the passes too, _known_identity).
        self._identities: dict[str, tuple[tuple[int, int, int, int], str | None]] = {}
        self._identities_lock = threading.Lock()
        self._pass_due: float | None = None  # F6: when this pass's next read of new rows is due (begin + PASS_SECONDS).
        # Source342a (X1): set unless hold() was called; no pass runs until it is set.
        self._ready = threading.Event()
        self._ready.set()
        self._ready_by = "not_held"
        self._fallback_seconds = READY_FALLBACK_SECONDS
        self._chunk = BACKFILL_CHUNK_START
        self._work_began = 0.0
        self._backfill_began: float | None = None
        self._backfill_busy = 0.0
        self._backfill_rested = 0.0  # BF1: the rests taken, against REST_FACTOR times the busy time.
        self._backfill_passes = 0  # BF1: passes until the first catch-up, and the longest one (said in its row).
        self._backfill_longest = 0.0
        self._backfill_files = 0
        self._backfill_rows = 0
        self._pass_read = False  # Y1: this pass has read a file that was not complete.
        self._pass_deadline: float | None = None
        self._slice_ends = 0.0  # BF1: a long file's reading commits and goes on once the pass's budget is spent,
        self._slice_read = 0  # or once CHUNK_BYTES were read into it (B7).
        self._pending_rows = 0  # BF1 (B3): rows and work in the open transaction, counted once it commits.
        self._pending_busy = 0.0
        self._backfill_committed_busy = 0.0
        self._pass_undone = False  # BF1 (B2): SQLite undid the whole transaction itself during this pass.
        self._trim: dict | None = None  # bf2 (B3): the trim past the cap under way: start, target, rows, rounds.
        self._trim_from: int | None = None  # bf2 (B3): after a trim that ended above its target, where the next starts.
        self._aged_rounds, self._tie_rounds = _Rounds(), _Rounds()  # bf2 (B2): each kind's round size.
        self._cap_rounds, self._vacuum_rounds = _Rounds(), _Rounds()
        # bf2 (B4): free pages to give back (at a start: whatever was left before; bf3 R1: after caught_up).
        self._vacuum_owed = True
        self._checkpoint_owed = False
        self._pass_steps = 0  # bf2 (B1): this pass's working retention steps.
        self._recount_left: list[int] | None = None  # bf2 (B5): the files the recount has still to count.
        self._recount_files = 0
        self._recount_s = 0.0
        self._retain_s = 0.0  # bf2 (V5): retention's work since the last trimmed row (rests not counted),
        self._backfill_retain_s = 0.0  # and before caught_up, with the rows it removed then.
        self._backfill_trimmed = 0
        self._upkeep_done = False  # bf2 (B5): the per-file row counts are exact (rows_exact read, or the recount
        # committed and said).
        self._last_retain_mono: float | None = None  # Monotonic time the last routine retention sweep completed.
        self._last_retain_clock_ns: int | None = None  # Logical clock time of that completed retention sweep.
        self._retain_pending = False  # True when a retention sweep yielded before finishing and must resume.
        self._rows_since_retain = 0  # Rows inserted since the last completed retention sweep.

    # --- The writer thread ------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="ar-log-index", daemon=True)
        self._thread.start()
        self._say("log_index.started", "The log search index started", {
            "stores": sorted(STORE_FOLDERS), "history_days": self.history_ns // (86400 * 10**9),
            "cap_mb": self.cap_bytes // (1024 * 1024),
            "waits_for_ready": not self._ready.is_set(),  # Source342a (X1)
            "fallback_seconds": self._fallback_seconds if not self._ready.is_set() else None})

    def hold(self, fallback_seconds: float = READY_FALLBACK_SECONDS, *, post_ready_delay: float = 0.0) -> None:
        """Source342a (X1a): before start(). No pass (no file read, no SQLite work) until ready() is called, or, with
        no such call, until `fallback_seconds` after the thread starts."""
        self._fallback_seconds = float(fallback_seconds)
        self._post_ready_delay = max(0.0, float(post_ready_delay))
        self._ready.clear()

    def ready(self) -> None:
        """Source342a (X1a): AR serves now; the passes may begin."""
        if not self._ready.is_set():
            self._ready_by = "signal"
            self._ready.set()

    def stop(self, timeout: float = 2.0) -> bool:
        """Stop the thread, waiting at most `timeout` (a pass stops between chunks). True when it stopped."""
        self._stop.set()
        self._wake.set()
        self._asked.set()
        self._ready.set()  # Source342a: a held thread stops too (it runs no pass: _stop is checked first).
        thread = self._thread
        if thread is not None:
            thread.join(max(0.0, timeout))
        stopped = thread is None or not thread.is_alive()
        if stopped:
            self._close()
        return stopped

    def wake(self, _record: Any = None) -> None:
        """A row was written: read it soon. The only thing a log's record sink may do for the index."""
        self._wake.set()

    def _run(self) -> None:
        if not self._ready.is_set() and not self._ready.wait(self._fallback_seconds):
            self._ready_by = "fallback"  # Source342a (X1a): no signal came; the fixed wait is over.
            self._ready.set()
        post_delay = getattr(self, "_post_ready_delay", 0.0)
        if post_delay > 0.0 and not self._stop.is_set() and not self._asked.is_set():
            # Give cold-boot foreground chat opens an uncontested disk window unless a search explicitly asks.
            deadline = time.monotonic() + post_delay
            while not self._stop.is_set() and not self._asked.is_set():
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self._stop.wait(min(left, 1.0))
        while not self._stop.is_set():
            if self._asked.is_set():  # An asked pass starts at once, after a small floor.
                self._stop.wait(max(0.0, self._last_pass_end + ASKED_PASS_GAP_SECONDS - time.monotonic()))
            started = time.monotonic()
            self._wake.clear()
            self._asked.clear()
            try:
                self.run_pass(force_retain=False)
            except Exception as error:  # Anything at all: counted, and the next pass tries again.
                self._count("pass", error)
                self._close()
            self._last_pass_end = time.monotonic()
            self._report_failures()
            self._report_trimmed()
            if self._stop.is_set() or self._asked.is_set():
                continue
            if not any(self._behind.values()):
                self._wake.wait(max(0.0, PASS_SECONDS - (time.monotonic() - started)))
                if self._asked.is_set():
                    continue
            # Wake-driven (or backfill) passes: a gap, cut short by a search. BF1: at least the rest the backfill still
            # owes (its pass's commit included), taken here with no transaction open; B4: also after caught_up is said,
            # until the debt is paid (a search's ask still cuts the gap short); B1: credited only up to what was owed.
            owed = self._rest_owed()
            rest_began = time.monotonic()
            self._asked.wait(max(MIN_PASS_GAP_SECONDS, min(owed, BACKFILL_MAX_REST_SECONDS)))
            self._backfill_rested += min(owed, time.monotonic() - rest_began)
        self._report_trimmed(final=True)  # Removals not yet said are said once as the thread stops.

    def run_pass(self, *, force_retain: bool = True) -> None:
        """One pass over every store: new lines, files gone, retention. On the index's own thread (tests call it).
        Direct calls force retention immediately (`force_retain=True`); the background loop passes `force_retain=False`
        so routine retention is throttled to `TRIM_INTERVAL_SECONDS` unless high-water pressure or unfinished work
        requires an immediate sweep."""
        with self._passed:
            serving = self._asks  # Every search that asked before this point is answered by this pass.
        pass_began = time.monotonic()
        deadline = pass_began + PASS_BUDGET_SECONDS
        self._pass_deadline = deadline
        self._pass_due = pass_began + PASS_SECONDS  # bf3 (F6): a rest paid in this pass ends by then.
        self._slice_ends, self._slice_read, self._pass_undone = deadline, 0, False
        backfill = not self._caught_up_said
        if backfill:
            self._backfill_passes += 1  # B3: every pass that ran, one that raises too.
            if self._backfill_began is None:
                self._backfill_began = time.monotonic()  # Source342a (X1c): the backfill's own time starts here.
        try:
            self._work_began = time.monotonic()
            self._pass_read = False
            db = self._connect()
            if not backfill and not self._caught_up_said:  # bf3 (F1): built again by _connect, in this pass: R1 holds.
                backfill = True
                self._backfill_passes += 1
            behind = {}
            # BF1: the pass's reading is ONE transaction (a long file's reading commits once per spent budget or
            # CHUNK_BYTES read, _slice): each chunk's rows and its file's offset are a savepoint in it, so a kill at
            # any moment loses no row and indexes none twice (the next pass, or start, reads on from the last
            # committed offset).
            db.execute("BEGIN")
            try:
                for store, folder in STORE_FOLDERS.items():
                    root = self.log_root / folder if folder else self.log_root
                    behind[store] = self._index_store(db, store, root, deadline)
            finally:
                # B2: also when the pass raises, its finished chunks are kept: the unfinished one was undone alone (its
                # savepoint, _atomic), and each released savepoint is rows and offset together.
                if db.in_transaction:
                    self._commit_open(db)
            if self._pass_undone:
                # B2: SQLite undid the whole transaction itself (since the last commit): rows and offsets together,
                # for every store read so far in this pass. None of them is said to be caught up; the next pass reads
                # them again from their committed offsets.
                behind = {store: max(1, left) for store, left in behind.items()}
            if not backfill:  # bf3 (R1): until caught_up is said a pass reads and does nothing else: no retention
                if self._should_retain(db, force=force_retain):
                    retain_deadline = deadline if force_retain else min(deadline,
                                                                        time.monotonic() + TRIM_PASS_BUDGET_SECONDS)
                    self._retain(db, retain_deadline)  # round, recount, vacuum or checkpoint; they begin with the next pass.
        finally:
            if backfill:
                self._backfill_longest = max(self._backfill_longest, time.monotonic() - pass_began)
        self._behind = behind
        self._last_pass_ns = self._clock()
        self._last_pass_mono = (deadline - PASS_BUDGET_SECONDS, time.monotonic())  # idx2 (R2, R3)
        with self._passed:
            self._served = max(self._served, serving)
            self._passed.notify_all()
        if not any(behind.values()) and not self._caught_up_said:
            self._caught_up_said = True
            files, rows = db.execute("SELECT COUNT(*), COALESCE(SUM(rows), 0) FROM files").fetchone()
            # bf3 (R1): the recount has not run yet; counts already exact (a new index, or one counted before) say so.
            if not self._upkeep_done and db.execute("SELECT 1 FROM meta WHERE key='rows_exact'").fetchone():
                self._upkeep_done = True
            began = self._backfill_began if self._backfill_began is not None else time.monotonic()
            # Source342a (X1c): what the backfill took. busy_seconds: its work, without its rests.
            # bf2 (B5): rows only from exact counts; on a carried index still being counted, None (the upkeep row
            # says the rows when the recount ends).
            self._say("log_index.caught_up", "The log search index has read every log file", {
                "files": files, "rows": rows if self._upkeep_done else None,
                "backfill_seconds": round(time.monotonic() - began, 3),
                "backfill_files_read": self._backfill_files, "backfill_rows_read": self._backfill_rows,
                "busy_seconds": round(self._backfill_committed_busy, 3), "rest_factor": BACKFILL_REST_FACTOR,
                "ready_by": self._ready_by, "passes": self._backfill_passes,  # BF1: so a slow start can be read.
                "longest_pass_ms": int(self._backfill_longest * 1000),
                # bf2 (V5): retention's work before caught_up (ms, rests not counted) and the rows it removed (bf3 R1:
                # none runs before it; the fields stay, 0).
                "retain_ms": int(self._backfill_retain_s * 1000), "trimmed_rows": self._backfill_trimmed})
            self._marker_owed = True
        if self._marker_owed:  # early1 (E1): a later start that opens this index as it stands may answer early.
            try:  # V7: a write that failed is tried again at the end of each later pass, until it is written.
                db.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('caught_up_once', '1')")
                self._marker_owed = False
            except sqlite3.Error as error:
                self._count("marker", error)

    def catch_up(self, timeout: float = CATCH_UP_WAIT_SECONDS) -> bool:
        """For a search: ask for a pass now and wait for it, briefly. True when that pass left nothing unread.
        Source342a: False at once while the index waits for AR to serve, and while it reads the old files for the
        first time (fix Y3: no search waits for a backfill; it scans and says so)."""
        if self._thread is None or not self._thread.is_alive() or not self._ready.is_set():
            return False
        if not self._caught_up_said:
            return False
        with self._passed:
            self._asks += 1
            mine = self._asks
        self._asked.set()
        self._wake.set()
        with self._passed:
            done = self._passed.wait_for(lambda: self._served >= mine, timeout)
        return bool(done) and not any(self._behind.values())

    def _breathe(self, db: sqlite3.Connection | None = None) -> float | None:
        """Source342a (X1b): while behind, after each piece of work, rest BACKFILL_REST_FACTOR times as long as it
        took (its wall time, so a busy AR, which slows the work, also lengthens the rest). Release any open SQLite
        write transaction before sleeping so readers and foreground writes never stall on a resting writer. Returns
        the time the work took, or None when the index is stopping."""
        took = max(0.0, time.monotonic() - self._work_began)
        self._backfill_busy += took
        self._pending_busy += took
        reopen = False
        if db is not None and db.in_transaction:
            self._commit_open(db)
            reopen = True
        owed = self._rest_owed()
        rest_began = time.monotonic()
        # BF1: the rest owed over the whole backfill; Y2: one rest never past its ceiling (the rest is carried).
        if self._stop.wait(min(owed, BACKFILL_MAX_REST_SECONDS)):
            return None
        self._backfill_rested += min(owed, time.monotonic() - rest_began)  # B1: never more than was owed.
        if reopen and db is not None and not db.in_transaction:
            db.execute("BEGIN")
            self._slice_ends, self._slice_read = time.monotonic() + PASS_BUDGET_SECONDS, 0
        self._work_began = time.monotonic()
        return took

    def _rest_owed(self) -> float:
        """BF1: the rest the backfill still owes: BACKFILL_REST_FACTOR times all its work so far, less the rests
        already taken. w5: never more than BACKFILL_MAX_REST_DEBT_SECONDS: what is owed above it is dropped (counted
        as rested), so work that ran slow (a stalled or cold disk) never leaves a minute of rest to pay."""
        owed = BACKFILL_REST_FACTOR * self._backfill_busy - self._backfill_rested
        if owed > BACKFILL_MAX_REST_DEBT_SECONDS:
            self._backfill_rested += owed - BACKFILL_MAX_REST_DEBT_SECONDS
            owed = BACKFILL_MAX_REST_DEBT_SECONDS
        return max(0.0, owed)

    def _slice(self, db: sqlite3.Connection) -> None:
        """BF1: inside a long file's reading, once the pass's budget is spent or CHUNK_BYTES were read into this
        transaction (B7: what it writes is bounded too, as the commit per chunk bounded it before), what was read is
        committed (each offset with its rows) and the reading goes on in a new transaction. The commit is the
        backfill's work (its rest is owed), kept out of the chunk's own time (its next size)."""
        if not db.in_transaction or (time.monotonic() < self._slice_ends and self._slice_read < CHUNK_BYTES):
            return
        began = time.monotonic()
        self._commit_open(db)
        db.execute("BEGIN")
        self._work_began += time.monotonic() - began
        self._slice_ends, self._slice_read = time.monotonic() + PASS_BUDGET_SECONDS, 0

    def _commit_open(self, db: sqlite3.Connection) -> None:
        """BF1: commit the open transaction. B3: its rows and its work count in the caught_up row only once
        committed; its commit's time is the backfill's work (its rest is owed). A commit that fails undoes it."""
        began = time.monotonic()
        try:
            db.execute("COMMIT")
        except BaseException:
            self._pending_rows, self._pending_busy = 0, 0.0
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        if not self._caught_up_said:
            took = time.monotonic() - began
            self._backfill_busy += took
            self._backfill_committed_busy += self._pending_busy + took
        self._backfill_rows += self._pending_rows
        self._pending_rows, self._pending_busy = 0, 0.0

    # --- Reading the log files --------------------------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            db = self._open_schema()
            # early1 (E1): opened as it stood, and it had said caught_up before (a new file has no marker): carried.
            self._carried = db.execute("SELECT 1 FROM meta WHERE key='caught_up_once'").fetchone() is not None
        except _OtherFormat as other:
            # lf7: planned (an update changed the format): built again from the logs, said as a rebuild, not counted,
            # from where the old index stood (not from the history days: rows the cap would remove again). A standing
            # that could not be read, or carried, is a plain rebuild from the history days, said and counted.
            self._remove_files()
            db = self._open_schema()
            said = {"reason": "format_changed",
                    "format_was": other.found if _FORMAT_ID.fullmatch(other.found or "") else "other",
                    "format_now": INDEX_SCHEMA}
            if other.standing is None:
                self._count("standing", _BadStanding(other.unread))
                said.update(standing="unread", error=other.unread, starts_ns={}, files_not_read_again=0,
                            ties_carried=0)
            else:
                try:
                    starts, carried, ties = self._start_where_it_stood(db, *other.standing)
                    said.update(standing="carried", starts_ns=starts, files_not_read_again=carried, ties_carried=ties)
                except Exception as error:
                    self._count("standing", error)
                    try:
                        db.close()
                    except sqlite3.Error:
                        pass
                    self._remove_files()
                    db = self._open_schema()
                    said.update(standing="carry_failed", error=type(error).__name__, starts_ns={},
                                files_not_read_again=0, ties_carried=0)
            self._forget_passes()  # R1: built again: nothing it read before counts.
            self._say("log_index.rebuilt", "The log search index is of an older format and is being built again "
                      "from the logs", said)
        except (sqlite3.Error, OSError, ValueError) as error:
            # Disposable: an index that can't be opened goes, and is built again. A failure: counted.
            self._count("rebuild", error)
            self._remove_files()
            db = self._open_schema()
            self._forget_passes()  # R1
            self._say("log_index.rebuilt", "The log search index was unreadable and is being built again",
                      {"reason": "unreadable", "error": type(error).__name__, "code": _rebuild_code(error)})
        self._db = db
        return db

    def _forget_passes(self) -> None:
        """idx2 (R1): an index built again holds nothing it read before: not usable until a pass reads every file."""
        self._caught_up_said = False
        self._carried = False  # early1 (E1): built again: nothing it holds may answer before a full reading.
        self._marker_owed = False  # early1 (V7): the file built again is marked when it says caught_up itself.
        self._behind = {}
        self._last_pass_ns = 0
        self._last_pass_mono = None
        self._last_retain_mono = None
        self._last_retain_clock_ns = None
        self._retain_pending = False
        self._rows_since_retain = 0

    def _old_standing(self, db: sqlite3.Connection) -> tuple[dict[str, int], list[tuple], list[tuple]]:
        """lf7: where an index of another format stood: its floor per store, the files it had read whole (a file's
        identity is its first line's hash, the same in every format) and its ties seen within the history days.
        Every value is checked against the shape this build writes; anything else raises (_BadStanding, or SQLite's
        own error when a table or column is missing), and the rebuild then starts from the history days."""
        def ns(value, nullable=False):
            if value is None and nullable:
                return None
            if type(value) is not int or not 0 <= value <= _NS_MAX:
                raise _BadStanding("a time out of range")
            return value

        def text(value, limit):
            if not isinstance(value, str) or not 0 < len(value) <= limit:
                raise _BadStanding("a name out of shape")
            return value

        floors = {}
        for key, value in db.execute("SELECT key, value FROM meta WHERE key LIKE 'floor:%'"):
            store = key[len("floor:"):]
            if store in STORE_FOLDERS:
                if not isinstance(value, str) or not value.isdigit():
                    raise _BadStanding("a floor out of shape")
                floors[store] = ns(int(value))
        files = []
        for store, identity, name, offset, oldest in db.execute(
                "SELECT store, identity, name, offset, oldest_ns FROM files WHERE complete=1"):
            if store in STORE_FOLDERS:
                files.append((store, text(identity, 128), text(name, 255), ns(offset), ns(oldest, nullable=True)))
        ties = []
        for a, a_kind, b, b_kind, seen in db.execute(
                "SELECT a, a_kind, b, b_kind, seen_ns FROM task_links WHERE seen_ns >= ?",
                (self._clock() - self.history_ns,)):
            if a_kind not in TASK_ID_KINDS or b_kind not in TASK_ID_KINDS:
                raise _BadStanding("a tie of an unknown kind")
            ties.append((text(a, 512), a_kind, text(b, 512), b_kind, ns(seen)))
        return floors, files, ties

    def _start_where_it_stood(self, db: sqlite3.Connection, floors: Mapping[str, int], files: list[tuple],
                              ties: list[tuple]) -> tuple[dict[str, int], int, int]:
        """lf7: a store the old index had a floor for starts there (the history days win when the floor is older; a
        floor later than this clock is no standing and is ignored): the floor is set, and the files the old index had
        read whole that were renamed before it (every row in them is older: the rule the log's own reader skips files
        by) are entered as read, with rows 0 (this build read none of them), never read again. Its ties seen within
        the history days are kept with their seen time, so a task-ID search still expands through a tie whose row
        sits in a file not read again. A store with no floor is read from the history days, as before. Returns each
        store's start, the files entered and the ties kept."""
        now = self._clock()
        cutoff = now - self.history_ns
        starts = {store: max(floor, cutoff) for store, floor in floors.items()
                  if store in STORE_FOLDERS and floor <= now}
        carried = 0
        db.execute("BEGIN")
        try:
            for store, start in starts.items():
                self._raise_floor(db, store, start)
            for store, identity, name, offset, oldest in files:
                stamp = archive_stamp_ns(Path(name))
                if store in starts and stamp is not None and stamp < starts[store]:
                    carried += db.execute(
                        "INSERT OR IGNORE INTO files(store, identity, name, offset, complete, rows, oldest_ns) "
                        "VALUES(?,?,?,?,1,0,?)", (store, identity, name, offset, oldest)).rowcount
            db.executemany("INSERT INTO task_links(a, a_kind, b, b_kind, seen_ns) VALUES(?,?,?,?,?) "
                           "ON CONFLICT(a, a_kind, b, b_kind) DO UPDATE SET seen_ns=max(seen_ns, excluded.seen_ns)",
                           ties)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        return starts, carried, len(ties)

    def _remove_files(self) -> None:
        for suffix in ("", "-wal", "-shm", "-journal"):
            target = str(self.path) + suffix
            try:
                os.unlink(target)
            except FileNotFoundError:
                pass
            except PermissionError:
                gc.collect()
                try:
                    os.unlink(target)
                except FileNotFoundError:
                    pass

    def _open_schema(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=0.05, isolation_level=None, check_same_thread=False)
        try:
            db.execute("PRAGMA auto_vacuum=INCREMENTAL")  # Before the first table, or it has no effect.
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute(f"PRAGMA journal_size_limit={JOURNAL_SIZE_LIMIT_BYTES}")
            db.execute("PRAGMA cache_size=-65536")  # w5: a 64 MiB page cache for the writer.
            db.execute("PRAGMA temp_store=MEMORY")
            found = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
            if found is None:
                db.executescript("""
                    BEGIN;
                    CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE files(file_id INTEGER PRIMARY KEY, store TEXT NOT NULL, identity TEXT NOT NULL,
                        name TEXT NOT NULL, offset INTEGER NOT NULL, complete INTEGER NOT NULL,
                        rows INTEGER NOT NULL DEFAULT 0, oldest_ns INTEGER, UNIQUE(store, identity));
                    CREATE TABLE rows(row_id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL, store TEXT NOT NULL,
                        event_id TEXT NOT NULL UNIQUE, occurred_ns INTEGER NOT NULL, level TEXT, component TEXT,
                        event_type TEXT, outcome TEXT, message_folded TEXT, record BLOB NOT NULL,
                        failed INTEGER NOT NULL DEFAULT 0, failure_kind TEXT, failure_code TEXT,
                        failure_folded TEXT);
                    CREATE INDEX rows_time ON rows(store, occurred_ns);
                    CREATE INDEX rows_type ON rows(event_type, occurred_ns);
                    CREATE INDEX rows_file ON rows(file_id);
                    CREATE TABLE row_ids(row_id INTEGER NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL);
                    CREATE INDEX row_ids_value ON row_ids(value, kind, row_id);
                    CREATE INDEX row_ids_row ON row_ids(row_id);
                    CREATE TABLE task_links(a TEXT NOT NULL, a_kind TEXT NOT NULL, b TEXT NOT NULL,
                        b_kind TEXT NOT NULL, seen_ns INTEGER NOT NULL, PRIMARY KEY(a, a_kind, b, b_kind))
                        WITHOUT ROWID;
                    CREATE INDEX task_links_b ON task_links(b, b_kind);
                    CREATE INDEX task_links_seen ON task_links(seen_ns);
                    COMMIT;""")
                db.execute(FAILURE_COVER_SQL)  # bf2 (V4): on an empty table, nothing to walk.
                db.execute("INSERT INTO meta VALUES('rows_exact', '1')")  # bf2 (V1): files.rows counts what is held.
                db.execute("INSERT INTO meta VALUES('schema', ?)", (INDEX_SCHEMA,))
            else:
                row = db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
                if row is None:
                    raise ValueError("log index has no schema")  # Made but never finished: unreadable.
                if row[0] != INDEX_SCHEMA:
                    try:  # Read and checked here, while the old index is still there (lf7).
                        standing, unread = self._old_standing(db), None
                    except Exception as error:
                        standing, unread = None, type(error).__name__
                    raise _OtherFormat(str(row[0]), standing, unread)
                # w5: rows_failed_cover answers what rows_failed did; a carried index without the cover keeps it.
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name='rows_failed_cover'").fetchone():
                    try:
                        db.execute("DROP INDEX IF EXISTS rows_failed")
                    except sqlite3.OperationalError:
                        pass  # Busy: dropped at a later open (an error here would build the index again).
        except BaseException:
            db.close()
            raise
        return db

    def _close(self) -> None:
        db, self._db = self._db, None
        if db is not None:
            try:
                db.close()
            except sqlite3.Error:
                pass

    @staticmethod
    def _identity(path: Path) -> str | None:
        """A file's identity: the hash of its first whole line (each row has its own event_id). None when the file
        has no whole first line (empty, or not a log file)."""
        with open_for_read(path) as raw:
            stream = gzip.GzipFile(fileobj=raw, mode="rb") if path.name.endswith(".gz") else raw
            with stream:
                return LogIndex._first_line_identity(stream)

    @staticmethod
    def _first_line_identity(stream) -> str | None:
        first = stream.readline(128 * 1024)
        if not first.endswith(b"\n"):
            return None
        return hashlib.sha256(first).hexdigest()[:32]

    def _known_identity(self, path: Path) -> tuple[tuple[int, int, int, int], str | None]:
        """w5 (early1 V3): a file's (device, inode, size, mtime) and its identity; the first line is read only when
        the file is new or changed (the live file, which grows, has its one line read again; a .gz never)."""
        stat = path.stat()
        key = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
        with self._identities_lock:
            known = self._identities.get(str(path))
        return key, (known[1] if known is not None and known[0] == key else self._identity(path))

    def _remember_identities(self, root: Path, listed: dict, whole: bool) -> None:
        """w5: the identities just listed are remembered; after a whole listing, only the files it listed (bounded)."""
        with self._identities_lock:
            if whole:
                for name in [name for name in self._identities if Path(name).parent == root]:
                    del self._identities[name]
            self._identities.update(listed)

    def _index_store(self, db: sqlite3.Connection, store: str, root: Path, deadline: float) -> int:
        """Read what is new in one store. Returns what is still unread: bytes, or at least 1 for each file that could
        not be read this pass. Files are forgotten only after a pass that read every file it listed."""
        seen, behind, unsure = set(), 0, False
        listed: dict[str, tuple[tuple[int, int, int, int], str | None]] = {}
        whole = True
        for path in store_files(root):
            # Fix Y1: the budget ends a pass only after it read a file that was not complete, so every pass makes
            # progress, however many complete files come first.
            if self._stop.is_set() or (time.monotonic() > deadline and self._pass_read):
                behind, unsure, whole = behind + 1, True, False  # The rest waits for the next pass.
                break
            try:
                key, identity = self._known_identity(path)  # w5: an unchanged .gz is not opened again.
                listed[str(path)] = (key, identity)
                if identity is None:
                    if key[2]:  # A first line that can't be read: unread, and said so.
                        self._count("first_line", ValueError("no whole first line"))
                        behind, unsure = behind + 1, True
                    continue
                seen.add(identity)
                file_left = self._index_file(db, store, path, identity)
                behind += file_left
                if file_left:
                    unsure, whole = True, False
                    break
            except FileNotFoundError:
                behind, unsure = behind + 1, True  # Renamed or deleted since the listing: the next pass finds it.
            except (OSError, EOFError, sqlite3.Error, zlib.error, ValueError) as error:
                self._count("file", error)
                behind, unsure = behind + 1, True
                # BF1: a chunk that failed was undone alone (_commit's savepoint); what this pass read before it
                # stays, each file's offset with its rows. Should SQLite itself have ended the pass's transaction
                # (it undid it whole: offsets with rows), the pass goes on in a new one, and no store read in this
                # pass is said to be caught up (run_pass, B2); the rows undone are not counted (B3).
                if not db.in_transaction:
                    self._pass_undone = True
                    self._pending_rows, self._pending_busy = 0, 0.0
                    db.execute("BEGIN")
        self._remember_identities(root, listed, whole)
        if not unsure and not self._stop.is_set():  # A file that could not be read this pass is not "gone".
            self._forget_gone(db, store, seen)
        return behind

    def _index_file(self, db: sqlite3.Connection, store: str, path: Path, identity: str) -> int:
        """Read a file from its cursor to its end, each chunk's rows with its offset (BF1: a savepoint in the pass's
        transaction, committed with the pass or once per spent budget). A rotated file is read to its last byte
        (its last line, even without a newline, is read as tail() reads it); the live file to its last whole line.
        Returns 0 when read to its end, else 1 (stopped)."""
        row = db.execute("SELECT file_id, offset, complete, name FROM files WHERE store=? AND identity=?",
                         (store, identity)).fetchone()
        if row is not None and row[2]:
            if row[3] != path.name:  # w5: a .pending read whole, now its .gz: the name it has now.
                db.execute("UPDATE files SET name=? WHERE file_id=?", (path.name, row[0]))
            return 0
        if row is None:
            db.execute("INSERT INTO files(store, identity, name, offset, complete) VALUES(?,?,?,0,0)",
                       (store, identity, path.name))
            row = db.execute("SELECT file_id, offset, complete FROM files WHERE store=? AND identity=?",
                             (store, identity)).fetchone()
        file_id, offset = row[0], row[1]
        finished = path.name != _LIVE  # A rotated file is never written again: once read to its end, it is done.
        cutoff = self._clock() - self.history_ns
        # Source342a (X1b): while behind, small chunks and a rest after each; once caught up, as before.
        throttled = not self._caught_up_said
        size = min(CHUNK_BYTES, self._chunk) if throttled else CHUNK_BYTES
        if throttled:
            self._backfill_files += 1
            self._work_began = time.monotonic()  # Fix Y1: listing complete files costs no rest; reading does.
        with open_for_read(path) as raw:
            stream = gzip.GzipFile(fileobj=raw, mode="rb") if path.name.endswith(".gz") else raw
            with stream:
                if path.name == _LIVE and self._first_line_identity(stream) != identity:
                    # Rotation can replace the live path between identity lookup and this open.
                    # The store treats a vanished generation as unread and keeps its indexed files.
                    raise FileNotFoundError(errno.ENOENT, "live log changed after identity lookup", str(path))
                if stream is raw:
                    stream.seek(offset)
                else:
                    # BF1: a file rotated while AR was down is decompressed up to the old offset with no rest per
                    # skipped chunk (a rotated file is at most the log's file cap); the time is the backfill's work
                    # and its rest is owed at the first rest after it.
                    skip, skip_began = offset, time.monotonic()
                    while skip:
                        if self._stop.is_set():
                            return 1
                        got = stream.read(min(skip, CHUNK_BYTES))
                        if not got:
                            break
                        skip -= len(got)
                    if throttled:  # B5: owed as work, kept out of the next chunk's own time (its size).
                        skipped = time.monotonic() - skip_began
                        self._backfill_busy += skipped
                        self._pending_busy += skipped
                        self._work_began += skipped
                position, buffer, skipping, full, began = offset, b"", False, False, False
                deadline = self._pass_deadline
                while True:
                    if self._stop.is_set():
                        return 1
                    if throttled:
                        if began:
                            took = self._breathe(db)
                            if took is None:
                                return 1
                            size = self._chunk = _next_chunk(size, took)
                            if deadline is not None and self._pass_read and time.monotonic() > deadline:
                                return 1
                    else:
                        if deadline is not None and began and self._pass_read and time.monotonic() > deadline:
                            return 1
                        if full:
                            time.sleep(BACKFILL_PAUSE_SECONDS)  # Only between chunks of a long file.
                    data = stream.read(size)
                    began = True
                    if not data:
                        break
                    self._pass_read = True  # Fix Y1b: bytes read (a live file with nothing new is not).
                    self._slice_read += len(data)  # B7: what this transaction took in.
                    full = len(data) == size
                    if skipping:  # The rest of a line longer than a chunk: dropped up to its newline.
                        cut = data.find(b"\n")
                        if cut < 0:
                            position += len(data)
                            self._slice(db)  # B6: the over-long-line path is bounded like the others.
                            continue
                        position, data, skipping = position + cut + 1, data[cut + 1:], False
                    buffer += data
                    end = buffer.rfind(b"\n") + 1
                    if end == 0:
                        if len(buffer) > CHUNK_BYTES:
                            self._count("oversize_line", ValueError("a line longer than a chunk was skipped"))
                            position, buffer, skipping = position + len(buffer), b"", True
                            self._commit(db, store, file_id, path, [], position, False, None)
                            self._slice(db)  # B6.
                        continue
                    rows, oldest, aged = self._parse(buffer[:end], cutoff)
                    position += end
                    buffer = buffer[end:]
                    self._commit(db, store, file_id, path, rows, position, False, oldest, aged)
                    self._slice(db)  # BF1: a long file commits once per spent budget, not per chunk.
        if finished:
            rows, oldest, aged = ([], None, None) if skipping or not buffer.strip() else \
                self._parse(buffer + b"\n", cutoff)
            self._commit(db, store, file_id, path, rows, position + len(buffer), True, oldest, aged)
        if throttled:
            self._breathe(db)  # Fix Y1: the rest after a file's last reading (a stop is seen by the next file).
        return 0

    def _commit(self, db: sqlite3.Connection, store: str, file_id: int, path: Path, rows: list[tuple],
                offset: int, complete: bool, oldest: int | None, aged: int | None = None) -> None:
        # BF1: rows and the offset after them, together: a savepoint inside the pass's transaction (committed with the
        # pass, or the slice), a transaction of its own when called alone.
        inside = db.in_transaction
        with _atomic(db):
            inserted = self._insert(db, store, file_id, rows)  # bf2 (V1): files.rows counts the rows held.
            db.execute("UPDATE files SET offset=?, complete=?, name=?, rows=rows+?, "
                       "oldest_ns=CASE WHEN ? IS NULL THEN oldest_ns WHEN oldest_ns IS NULL THEN ? "
                       "ELSE min(oldest_ns, ?) END WHERE file_id=?",
                       (offset, 1 if complete else 0, path.name, inserted, oldest, oldest, oldest, file_id))
            if aged is not None:
                self._raise_floor(db, store, aged + 1)  # Rows older than the history days were not taken in.
        if inserted:
            self._rows_since_retain += inserted
        if inside:  # Source342a (X1c): said once, at the first catch-up. B3: counted once committed.
            self._pending_rows += len(rows)
        else:
            self._backfill_rows += len(rows)

    def _parse(self, data: bytes, cutoff_ns: int) -> tuple[list[tuple], int | None, int | None]:
        """Rows to keep, the oldest time seen (kept or not), and the newest time of a row left out by age."""
        rows, oldest, aged = [], None, None
        for line in data.splitlines(keepends=True):
            if not line.strip():
                continue
            kept = line
            try:
                try:
                    record = json.loads(line)
                except UnicodeDecodeError:
                    # Wave 7: a row with bytes that are not UTF-8 (a writer's cut multi-byte character, say) is read
                    # with U+FFFD in their place, and kept as that valid UTF-8, so search() and failures() read it
                    # back. A line that is still not a JSON row is counted as one, like any other.
                    decoded = line.decode("utf-8", errors="replace")
                    record, kept = json.loads(decoded), decoded.encode("utf-8")
                if not isinstance(record, dict) or type(record.get("occurred_at_ns")) is not int:
                    raise ValueError("not a log row")
            except (ValueError, TypeError) as error:
                self._count("row", error)
                continue
            occurred = record["occurred_at_ns"]
            oldest = occurred if oldest is None else min(oldest, occurred)
            if occurred < cutoff_ns:
                aged = occurred if aged is None else max(aged, occurred)
                continue
            message = record.get("message")
            failure = row_failure(record, lambda error: self._count("failure_rules", error))  # lf1
            rows.append((record, occurred, str(record.get("event_id") or hashlib.sha256(line).hexdigest()),
                         fold(message) if isinstance(message, str) else None, zlib.compress(kept, 1), failure))
        return rows, oldest, aged

    def _insert(self, db: sqlite3.Connection, store: str, file_id: int, rows: list[tuple]) -> int:
        """The rows given, as the index keeps them. bf2 (V1): returns how many it added (one already indexed is
        not counted again)."""
        inserted = 0
        for record, occurred, event_id, folded, blob, failure in rows:
            cursor = db.execute(
                "INSERT OR IGNORE INTO rows(file_id, store, event_id, occurred_ns, level, component, event_type, "
                "outcome, message_folded, record, failed, failure_kind, failure_code, failure_folded) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (file_id, store, event_id, occurred, _text(record.get("level")), _text(record.get("component")),
                 _text(record.get("event_type")), _text(record.get("outcome")), folded, blob,
                 1 if failure else 0, _text(failure.get("kind")) if failure else None,
                 _text(failure.get("code")) if failure else None, failure_text(failure)))
            if not cursor.rowcount:
                continue  # Already indexed (a file read again after an index rebuild mid-way).
            inserted += 1
            row_id = cursor.lastrowid
            ids, links = row_ids_and_links(record)
            db.executemany("INSERT INTO row_ids(row_id, kind, value) VALUES(?,?,?)",
                           [(row_id, kind, value) for kind, value in ids])
            # A tie seen again is still in use: its time moves on, so it does not age out.
            db.executemany("INSERT INTO task_links(a, a_kind, b, b_kind, seen_ns) VALUES(?,?,?,?,?) "
                           "ON CONFLICT(a, a_kind, b, b_kind) DO UPDATE SET seen_ns=max(seen_ns, excluded.seen_ns)",
                           [(a, a_kind, b, b_kind, occurred) for (a_kind, a), (b_kind, b) in links])
        return inserted

    def _forget_gone(self, db: sqlite3.Connection, store: str, seen: set[str]) -> None:
        """Files the log deleted (retention) take their rows with them."""
        gone = [file_id for file_id, identity in db.execute(
            "SELECT file_id, identity FROM files WHERE store=?", (store,)) if identity not in seen]
        if not gone:
            return
        with _atomic(db):  # BF1: inside the pass's transaction, a savepoint.
            for file_id in gone:
                db.execute("DELETE FROM row_ids WHERE row_id IN (SELECT row_id FROM rows WHERE file_id=?)", (file_id,))
                db.execute("DELETE FROM rows WHERE file_id=?", (file_id,))
                db.execute("DELETE FROM files WHERE file_id=?", (file_id,))

    @staticmethod
    def _raise_floor(db: sqlite3.Connection, store: str, floor_ns: int) -> None:
        """Every row at or after a store's floor that the logs hold is in the index; below it, rows were left out
        (history days, disk cap). Called inside a transaction."""
        db.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET "
                   "value=CAST(max(CAST(value AS INTEGER), CAST(excluded.value AS INTEGER)) AS TEXT)",
                   ("floor:" + store, str(int(floor_ns))))

    def _should_retain(self, db: sqlite3.Connection, *, force: bool) -> bool:
        """Whether this pass should run retention.
        Explicit/forced passes and unfinished upkeep/trim/vacuum/checkpoint always run immediately. Routine background
        passes are throttled to at most once every `TRIM_INTERVAL_SECONDS` unless byte or row pressure crosses its
        high-water threshold."""
        if force or not self._upkeep_done or self._trim is not None or self._retain_pending:
            return True
        if self._vacuum_owed or self._checkpoint_owed:
            return True
        if self._last_retain_mono is None or self._last_retain_clock_ns is None:
            return True
        if self._rows_since_retain >= TRIM_PRESSURE_ROWS:
            return True
        if self._disk_pressure_bytes(db) > max(self.cap_bytes, self._trim_from or 0):
            return True
        if time.monotonic() - self._last_retain_mono >= TRIM_INTERVAL_SECONDS:
            return True
        if self._clock() - self._last_retain_clock_ns >= int(TRIM_INTERVAL_SECONDS * 10**9):
            return True
        return False

    def _has_retention_work(self, db: sqlite3.Connection, cutoff: int) -> bool:
        """Cheap read-only check before taking any write lock or starting retention rounds."""
        if not self._upkeep_done or self._trim is not None or self._checkpoint_owed:
            return True
        if self._vacuum_owed:
            if db.execute("PRAGMA freelist_count").fetchone()[0] >= VACUUM_MIN_FREE_PAGES:
                return True
            self._vacuum_owed = False
        if self._disk_pressure_bytes(db) > max(self.cap_bytes, self._trim_from or 0):
            return True
        for store in STORE_FOLDERS:
            if db.execute("SELECT 1 FROM rows WHERE store=? AND occurred_ns < ? LIMIT 1",
                          (store, cutoff)).fetchone() is not None:
                return True
        if db.execute("SELECT 1 FROM task_links WHERE seen_ns < ? LIMIT 1", (cutoff,)).fetchone() is not None:
            return True
        return False

    def _retain(self, db: sqlite3.Connection, deadline: float | None = None) -> None:
        """Rows older than the history days go; past the cap (pages in use), the oldest rows by time go; ties age out
        too; each store's floor rises with what left. bf2:
        - Only after caught_up (bf3 R1): until it is said, a pass reads and does nothing else.
        - Paced (B1): before every step the rest owed is paid (BACKFILL_REST_FACTOR times all the index's work so far,
          the backfill's first), in as many waits as it takes (_pay_rest); a search's ask or a stop ends this
          pass's retention instead, and the work goes on in the next pass; a pass a search waits on takes no step.
          Otherwise a pass takes at least one working step; once its budget is spent it takes no more.
        - Sized (B2): each step is one round of about TRIM_ROUND_SECONDS (_Rounds): small at a trim's start, at most
          twice the last after it.
        - In order: a carried index's recount (_recount; B5: retention decides nothing before the counts are exact),
          aged rows, aged ties, the trim past the cap, then the steps owed (the vacuum, the checkpoint; B4).
        - The trim past the cap (B3): it starts once the pages in use pass the cap (after a trim that ended above its
          target, once they grew one day's share past where it ended), runs while they are over its target (the cap
          less one day's share, cap // (days + 1)) and ends below it; or when no rows are left (no_older_rows); or
          when TRIM_MAX_ROUND_ROWS removed rows freed no page (spin); or when removing rows cannot reach the target
          (rows_cannot_reach: only once this trim freed pages, and even with each row left holding the pages in use
          per row at the trim's start, an upper bound, the rest is over the target; lf7: the rows then stay). One
          log_index.trim row at its end (B8).
        - Each round's removals are counted as it commits (B6); retain_ms counts the passes that removed rows."""
        work = {"removed": 0, "busy": 0.0}
        finished = False
        try:
            cutoff = self._clock() - self.history_ns
            if not self._has_retention_work(db, cutoff):
                finished = True
                return
            finished = self._retain_steps(db, deadline, work) is not False
        finally:
            if work["removed"]:
                self._retain_s += work["busy"]
                self._trimmed["passes"] += 1
            if not self._caught_up_said:
                self._backfill_retain_s += work["busy"]
            if (finished and self._upkeep_done and self._trim is None
                    and not self._vacuum_owed and not self._checkpoint_owed):
                self._retain_pending = False
                self._last_retain_mono = time.monotonic()
                self._last_retain_clock_ns = self._clock()
                self._rows_since_retain = 0
            else:
                self._retain_pending = True

    def _retain_steps(self, db: sqlite3.Connection, deadline: float | None, work: dict) -> bool:
        self._pass_steps = 0

        def may_go() -> bool:
            if self._stop.is_set() or (self._pass_steps and deadline is not None and time.monotonic() > deadline):
                return False
            with self._passed:  # A search waits on this pass (catch_up): retention goes on in a later pass.
                if self._asks > self._served:
                    return False
            return self._pay_rest()

        if not self._upkeep_done and not self._recount(db, may_go):
            return False  # B5: the counts are not exact yet: the recount goes on in the next pass; retention waits for it.
        cutoff = self._clock() - self.history_ns
        aged_found = False
        for store in STORE_FOLDERS:
            while True:
                if not may_go():
                    return False
                asked = self._aged_rounds.size
                began = time.monotonic()
                batch = db.execute("SELECT row_id, occurred_ns FROM rows WHERE store=? AND occurred_ns < ? "
                                   "ORDER BY occurred_ns LIMIT ?", (store, cutoff, asked)).fetchall()
                if not batch:
                    self._work(time.monotonic() - began, work)
                    break
                aged_found = True
                removed = self._round(db, {store: batch}, work, "older_than_history", began)
                self._aged_rounds.done(asked, removed, time.monotonic() - began)
                if removed < asked:
                    break
        if not aged_found:
            self._aged_rounds.reset()
        while True:  # Aged ties, in rounds sized like the others (B4), each its own statement.
            if not may_go():
                return False
            asked = self._tie_rounds.size
            began = time.monotonic()
            # Cheap read-only probe so we never take a write lock via DELETE when no aged ties exist.
            if db.execute("SELECT 1 FROM task_links WHERE seen_ns < ? LIMIT 1", (cutoff,)).fetchone() is None:
                self._work(time.monotonic() - began, work)
                self._tie_rounds.reset()
                break
            gone = db.execute("DELETE FROM task_links WHERE (a, a_kind, b, b_kind) IN (SELECT a, a_kind, b, b_kind "
                              "FROM task_links WHERE seen_ns < ? LIMIT ?)", (cutoff, asked)).rowcount
            took = time.monotonic() - began
            self._work(took, work)
            self._tie_rounds.done(asked, gone, took)
            if gone:
                self._pass_steps += 1
                self._vacuum_owed = self._checkpoint_owed = True
            if gone < asked:
                if not gone:
                    self._tie_rounds.reset()
                break
        checkpoint_tried = False
        cap_limit = max(self.cap_bytes, self._trim_from or 0)
        wal = self._wal_bytes()
        if wal > 0 and self._used_bytes(db) + wal > cap_limit:
            # First reclaim unblocked WAL bytes via non-blocking checkpoint before trimming live rows.
            if not may_go():
                return False
            checkpoint_tried = not self._checkpoint_wal(db, work)
            wal = self._wal_bytes()
        used = self._used_bytes(db)
        if self._trim is not None:
            self._trim["target"] = max(0, self._trim_target() - wal)
        elif used + wal > cap_limit:
            if wal > 0:
                self._checkpoint_owed = True
            target = max(0, self._trim_target() - wal)
            if used > target:
                self._trim = {"used_before": used, "target": target, "rows": 0, "rounds": 0, "busy": 0.0,
                              "freed": 0, "unfreed": 0,
                              "rows_before": db.execute("SELECT COALESCE(SUM(rows), 0) FROM files").fetchone()[0]}
                self._cap_rounds.reset()  # B2: every trim's first round is the small one.
        while self._trim is not None:
            trim = self._trim
            if used <= trim["target"]:
                self._end_trim("below_target", used)
                break
            if not may_go():
                return False  # The trim goes on in the next pass.
            began = time.monotonic()
            # At most about the rows over the target (exact counts; the average row's share of the pages in use,
            # measured again every round), so a round grown to twice the last does not run past the target.
            count = db.execute("SELECT COALESCE(SUM(rows), 0) FROM files").fetchone()[0]
            asked = max(1, min(self._cap_rounds.size, int(count * (used - trim["target"]) / max(used, 1)) + 1))
            oldest = []
            for store in STORE_FOLDERS:
                oldest += [(occurred, row_id, store) for row_id, occurred in db.execute(
                    "SELECT row_id, occurred_ns FROM rows WHERE store=? ORDER BY occurred_ns LIMIT ?", (store, asked))]
            oldest.sort()
            by_store: dict[str, list] = {}
            for occurred, row_id, store in oldest[:asked]:
                by_store.setdefault(store, []).append((row_id, occurred))
            if not by_store:
                took = time.monotonic() - began
                self._work(took, work)
                trim["busy"] += took
                self._end_trim("no_older_rows", used)
                break
            removed = self._round(db, by_store, work, "over_cap", began)
            took = time.monotonic() - began
            self._cap_rounds.done(asked, removed, took)
            now_used = self._used_bytes(db)  # The freelist moves inside the round: no vacuum needed to measure.
            trim["rows"] += removed
            trim["rounds"] += 1
            trim["busy"] += took
            if now_used < used:
                trim["freed"] += used - now_used
                trim["unfreed"] = 0
            else:
                trim["unfreed"] += removed
            used = min(used, now_used)
            if trim["unfreed"] >= TRIM_MAX_ROUND_ROWS:
                self._end_trim("spin", used)
                break
            if used > trim["target"] and trim["freed"] > 0:
                rows_left = db.execute("SELECT COALESCE(SUM(rows), 0) FROM files").fetchone()[0]
                # A row holds at most the pages in use per row when the trim started (what is not rows counted in):
                # only when the rows left could not bring it to the target even so, the rows stay (lf7).
                if used - rows_left * trim["used_before"] / max(1, trim["rows_before"]) > trim["target"]:
                    self._end_trim("rows_cannot_reach", used)
                    break
        while self._vacuum_owed:  # B4: the free pages given back in time-sized steps, each fetched whole.
            if not may_go():
                return False
            asked = self._vacuum_rounds.size
            began = time.monotonic()
            free = db.execute("PRAGMA freelist_count").fetchone()[0]
            left = free
            if free >= VACUUM_MIN_FREE_PAGES:  # w5: fewer free pages are left for SQLite to use again.
                # Fetched: the pragma frees one page per row it returns; execute() alone stepped it once (one page),
                # and Python 3.11 sqlite3 fetchall() stops after one step on 0-column PRAGMAs (gh-106447).
                if not db.in_transaction:
                    db.executescript(f"PRAGMA incremental_vacuum({int(asked)});")
                else:
                    db.execute(f"PRAGMA incremental_vacuum({int(asked)})").fetchall()
                left = db.execute("PRAGMA freelist_count").fetchone()[0]
            took = time.monotonic() - began
            self._work(took, work)
            self._vacuum_rounds.done(asked, free - left, took)
            if free > left:
                self._pass_steps += 1
                self._checkpoint_owed = True
            if left < VACUUM_MIN_FREE_PAGES or left >= free:
                self._vacuum_owed = False
                self._vacuum_rounds.reset()
        if self._checkpoint_owed and not checkpoint_tried:
            if not may_go():
                return False
            self._checkpoint_wal(db, work)
        return True

    def _checkpoint_wal(self, db: sqlite3.Connection, work: dict | None = None) -> bool:
        """Non-blocking PASSIVE checkpoint; clears `_checkpoint_owed` only when every WAL frame is checkpointed
        (`busy == 0` and `checkpointed >= log`), then truncates the flushed WAL file. Partial checkpoints (pinned
        reader) or SQLite errors keep `_checkpoint_owed = True` for retry and count any error."""
        began = time.monotonic()
        done = False
        try:
            row = db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            if row is not None and row[0] == 0 and (row[1] < 0 or row[2] >= row[1]):
                if self._wal_bytes() > 0:
                    trunc = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                    done = trunc is not None and trunc[0] == 0 and (trunc[1] < 0 or trunc[2] >= trunc[1])
                else:
                    done = True
        except sqlite3.Error as error:
            self._count("checkpoint", error)
        self._work(time.monotonic() - began, work)
        self._checkpoint_owed = not done
        return done

    def _round(self, db: sqlite3.Connection, by_store: Mapping[str, list[tuple[int, int]]], work: dict, kind: str,
               began: float) -> int:
        """bf2 (B6): one round through _delete_rows (its selects' time included, from `began`); its rows counted as
        it commits, so a later round that raises loses none of the report; its time this pass's retention work."""
        try:
            removed = self._delete_rows(db, by_store, began)
        finally:
            work["busy"] += time.monotonic() - began
        work["removed"] += removed
        self._trimmed[kind] += removed
        self._trimmed["rounds"] += 1
        if not self._caught_up_said:
            self._backfill_trimmed += removed
        self._pass_steps += 1
        self._vacuum_owed = self._checkpoint_owed = True
        return removed

    def _trim_target(self) -> int:
        """bf2 (B3): the pages in use a trim past the cap ends below: the cap less one day's share of it."""
        return self.cap_bytes - self.cap_bytes // (max(1, self.history_ns // (86400 * 10**9)) + 1)

    def _end_trim(self, reason: str, used: int) -> None:
        """bf2 (B3, B8): a trim past the cap ends: one row says it. Ended below its target, the next starts at the
        cap; ended above it (no_older_rows, spin, rows_cannot_reach), only once one day's share more is in use than
        where it ended: never a trim at every pass. Those three are counted too (rows_cannot_reach as lf7's cap)."""
        trim, self._trim = self._trim, None
        share = self.cap_bytes - self._trim_target()
        self._trim_from = None if reason == "below_target" else used + self._wal_bytes() + share
        if reason == "rows_cannot_reach":
            self._count("cap", _CapNotRows("rows can't bring the index under its target"))
        elif reason != "below_target":
            self._count("trim_" + reason, _TrimStopped(reason))
        self._say("log_index.trim", "A trim of the log search index past its cap ended", {
            "reason": reason, "rows_removed": trim["rows"], "rounds": trim["rounds"],
            "busy_ms": int(trim["busy"] * 1000), "used_before": trim["used_before"], "used_after": used,
            "target": trim["target"], "cap": self.cap_bytes})

    def _work(self, seconds: float, work: dict | None = None) -> None:
        """bf2 (B4): retention's work outside a round's own accounting (a select that found nothing, a ties round, a
        vacuum step, the checkpoint, the recount): the index's work, its rest owed; before caught_up, the backfill's."""
        self._backfill_busy += seconds
        if not self._caught_up_said:
            self._backfill_committed_busy += seconds
        if work is not None:
            work["busy"] += seconds

    def _pay_rest(self) -> bool:
        """bf2 (B1): the rest owed (BACKFILL_REST_FACTOR times all work so far, less the rests taken), paid before a
        retention step, in waits of at most BACKFILL_MAX_REST_SECONDS (bf3: after caught_up, the backfill's first):
        the debt never grows across a trim. With no transaction open. False when a search asked for a pass or the
        index stops: the step waits for a later pass (what was rested is credited). bf3 (F6): paying never holds a
        pass: only up to the time this pass's next read of new rows is due (_pass_due); what is left is carried to
        the gaps and the next passes, and the step waits until it is paid (False)."""
        while True:
            owed = self._rest_owed()
            if owed <= REST_PAID_SECONDS:
                return True
            if self._stop.is_set() or self._asked.is_set():
                return False
            began = time.monotonic()
            left = float("inf") if self._pass_due is None else self._pass_due - began
            if left <= 0:
                return False  # F6: the next read of new rows is due: the rest goes on in the gap and later passes.
            self._asked.wait(min(owed, BACKFILL_MAX_REST_SECONDS, left))  # stop() sets it too.
            self._backfill_rested += min(owed, time.monotonic() - began)

    def _recount(self, db: sqlite3.Connection, may_go: Callable[[], bool]) -> bool:
        """bf2 (B5): a carried index's per-file row counts set from its rows before retention decides anything: one
        file's COUNT on rows_file at a time, about TRIM_ROUND_SECONDS of files per round, each round a transaction of
        its own and paced as every step; the last round sets rows_exact with its counts. A round that fails is undone
        and the pass's failure counts it; the files go on in a later pass. Done only once committed: then one
        log_index.upkeep row, with the rows held. True when the counts are exact."""
        if self._recount_left is None:
            if db.execute("SELECT 1 FROM meta WHERE key='rows_exact'").fetchone() is not None:
                self._upkeep_done = True
                return True
            self._recount_left = [row[0] for row in db.execute("SELECT file_id FROM files ORDER BY file_id DESC")]
            self._recount_files, self._recount_s = len(self._recount_left), 0.0
        while True:
            if not may_go():
                return False
            began = time.monotonic()
            done: list[int] = []
            db.execute("BEGIN")
            try:
                for file_id in reversed(self._recount_left):
                    if done and time.monotonic() - began >= TRIM_ROUND_SECONDS:
                        break
                    count = db.execute("SELECT COUNT(*) FROM rows WHERE file_id=?", (file_id,)).fetchone()[0]
                    db.execute("UPDATE files SET rows=? WHERE file_id=?", (count, file_id))
                    done.append(file_id)
                last = len(done) == len(self._recount_left)
                if last:
                    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('rows_exact', '1')")
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            finally:
                took = time.monotonic() - began
                self._work(took)
                self._recount_s += took
            del self._recount_left[len(self._recount_left) - len(done):]
            self._pass_steps += 1
            if last:
                break
        rows = db.execute("SELECT COALESCE(SUM(rows), 0) FROM files").fetchone()[0]
        self._recount_left = None
        self._upkeep_done = True
        self._say("log_index.upkeep", "The log search index counted the rows of each file again",
                  {"files_counted": self._recount_files, "rows": rows, "ms": int(self._recount_s * 1000)})
        return True

    def _delete_rows(self, db: sqlite3.Connection, by_store: Mapping[str, list[tuple[int, int]]],
                     began: float | None = None) -> int:
        """bf2 (V2): one round of retention, one transaction through the pass's savepoint and commit path: its rows,
        their IDs, each file's row count and the floors go together (a kill keeps the round whole or loses it whole).
        The deletes go by ranges of consecutive row IDs (the oldest rows were written together, so a round is a few
        ranges), not one statement over a list of random IDs. Its time (from `began`: the selects that chose its rows
        included) is work: in the backfill's busy time before caught_up (counted once committed, B3), and owed as rest
        in both; a round that raises is work too (B6).
        B7: the counts heal. A file whose count would go below zero, or whose count says rows are left when none are
        (or none when some are), drifted (an older build that added and never subtracted, say): it is counted, the
        file's count is kept at zero or above, and rows_exact is cleared in the same transaction, so the next pass
        counts every file again."""
        began = time.monotonic() if began is None else began
        ids = sorted(row_id for batch in by_store.values() for row_id, _ in batch)
        runs, first = [], 0
        for at in range(1, len(ids) + 1):
            if at == len(ids) or ids[at] != ids[at - 1] + 1:
                runs.append((ids[first], ids[at - 1]))
                first = at
        drift = False
        db.execute("BEGIN")
        try:
            with _atomic(db):
                removed_by_file: dict[int, int] = {}
                for low, high in runs:
                    for file_id, rows in db.execute("SELECT file_id, COUNT(*) FROM rows WHERE row_id BETWEEN ? AND ? "
                                                    "GROUP BY file_id", (low, high)).fetchall():
                        removed_by_file[file_id] = removed_by_file.get(file_id, 0) + rows
                    db.execute("DELETE FROM row_ids WHERE row_id BETWEEN ? AND ?", (low, high))
                    db.execute("DELETE FROM rows WHERE row_id BETWEEN ? AND ?", (low, high))
                for file_id, rows in removed_by_file.items():
                    kept = db.execute("SELECT rows FROM files WHERE file_id=?", (file_id,)).fetchone()
                    if kept is None:
                        continue
                    left = kept[0] - rows
                    some_left = db.execute("SELECT 1 FROM rows WHERE file_id=? LIMIT 1", (file_id,)).fetchone()
                    if left < 0 or (left > 0) != (some_left is not None):
                        drift, left = True, max(0, left)
                    db.execute("UPDATE files SET rows=? WHERE file_id=?", (left, file_id))
                if drift:
                    db.execute("DELETE FROM meta WHERE key='rows_exact'")
                for store, batch in by_store.items():
                    self._raise_floor(db, store, max(occurred for _, occurred in batch) + 1)
            work = time.monotonic() - began
            self._backfill_busy += work
            self._pending_busy += work
        except BaseException:
            self._pending_busy = 0.0
            self._backfill_busy += time.monotonic() - began  # B6: the failed round's time is work: its rest is owed.
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        committing = time.monotonic()
        self._commit_open(db)
        if self._caught_up_said:
            self._backfill_busy += time.monotonic() - committing  # Before caught_up _commit_open counts it.
        if drift:
            self._count("counts", _CountsDrifted("a file's kept row count did not match its rows"))
            self._upkeep_done, self._recount_left = False, None
        return len(ids)

    def _wal_bytes(self) -> int:
        """Current on-disk size of the SQLite WAL file (0 when absent)."""
        try:
            return os.stat(str(self.path) + "-wal").st_size
        except OSError:
            return 0

    def _disk_pressure_bytes(self, db: sqlite3.Connection) -> int:
        """Live database pages plus the WAL file, so WAL growth under a pinned reader cannot bypass `cap_bytes`."""
        return self._used_bytes(db) + self._wal_bytes()

    @staticmethod
    def _used_bytes(db: sqlite3.Connection) -> int:
        """The pages in use, not the file: a WAL and free pages are not rows (the WAL is cut back on its own)."""
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        free = db.execute("PRAGMA freelist_count").fetchone()[0]
        return (pages - free) * db.execute("PRAGMA page_size").fetchone()[0]

    @staticmethod
    def _floors(db: sqlite3.Connection) -> dict[str, int]:
        return {key[len("floor:"):]: int(value) for key, value in
                db.execute("SELECT key, value FROM meta WHERE key LIKE 'floor:%'")}

    # --- Failures and rows of its own -------------------------------------------------------------------------------

    def _count(self, where: str, error: BaseException) -> None:
        try:
            key = f"{where}:{type(error).__name__}"[:120]
            if key in self._failures or len(self._failures) < 32:
                self._failures[key] = self._failures.get(key, 0) + 1
            else:
                self._failures["other"] = self._failures.get("other", 0) + 1
        except Exception:
            pass

    def _report_trimmed(self, final: bool = False) -> None:
        """The rows retention removed since the last log_index.trimmed row, in one row at most every REPORT_SECONDS
        (and once at stop). A pass that removed nothing adds nothing; the row is itself a log row, which wakes the next
        pass, so one row per removing pass kept an idle index writing about itself."""
        now = time.monotonic()
        if not self._trimmed["passes"] or (not final and now - self._trimmed_reported_at < REPORT_SECONDS):
            return
        counts, retain_ms = self._trimmed, int(self._retain_s * 1000)
        self._retain_s = 0.0
        self._trimmed = {"older_than_history": 0, "over_cap": 0, "passes": 0, "rounds": 0}
        self._trimmed_reported_at = now
        try:
            floors = self._floors(self._db) if self._db is not None else {}
        except sqlite3.Error:
            floors = {}
        # bf2 (V5): retain_ms: retention's work since the last trimmed row (rests not counted); rounds: its
        # transactions.
        self._say("log_index.trimmed", "Old rows left the log search index",
                  {**counts, "retain_ms": retain_ms, "floors_ns": floors})

    def _report_failures(self) -> None:
        now = time.monotonic()
        if not self._failures or now - self._failures_reported_at < REPORT_SECONDS:
            return
        counts, self._failures = self._failures, {}
        self._failures_reported_at = now
        self._say("log_index.failures", "The log search index could not read or keep some rows; logging was not "
                  "affected", {"failures": counts, "total": sum(counts.values())})

    def _say(self, event_type: str, message: str, details: dict) -> None:
        if self._report is None:
            return
        try:
            self._report(event_type, message, details)
        except Exception:
            pass

    # --- Searching (any thread; its own connection, within QUERY_BUDGET_SECONDS) ---------------------------------

    def status(self) -> dict[str, Any]:
        """Whether the index can answer now: running, every file read at the last pass, and that pass recent."""
        running = self._thread is not None and self._thread.is_alive()
        passed, now = self._last_pass_mono, time.monotonic()
        fresh = passed is not None and now - passed[1] <= 3 * PASS_SECONDS  # idx2 (R2): a clock that never steps.
        return {"running": running, "complete": bool(running and fresh and not any(self._behind.values())),
                "behind": dict(self._behind), "last_pass_ns": self._last_pass_ns or None,
                # idx2 (R3): whole seconds, rounded up, since that pass BEGAN: every row older than that was read.
                "pass_age_s": None if passed is None else max(0, -int(-(now - passed[0]) // 1)),
                "ready": self._ready.is_set(),  # Source342a: False while it waits for AR to serve.
                "caught_up": self._caught_up_said,  # Fix Y3: False until it first read every old file.
                "carried": self._carried}  # early1 (E1): True / False; None until the index file was opened.

    def _reader(self, budget: Budget | float | None = None) -> _Read:
        if isinstance(budget, Budget):  # bud1: what is left of the read's own time, said by its word (U5).
            if budget.ran_out is not None:  # F6: the read's time ran out: no further statement of it.
                raise IndexTimeout(budget.ran_out)
            read = _Read(self.path, budget.seconds(), budget.cancelled)
            read.word, read.owner = budget.word, budget
            return read
        return _Read(self.path, QUERY_BUDGET_SECONDS if budget is None else budget)

    def _ran_out(self, stage: str, read: _Read, budget: float | None = None, stores: Iterable[str] | None = None,
                 word: str | None = None, spends: bool = True) -> None:
        """Source345a: one row for an index query that ran out of time, with its stage, its budget and the time the
        query had spent; never what it searched for. Like every row of the index's own, it cannot fail the search.
        idx2: and the stores it read (AR's own store names), where the query has them."""
        owner = read.owner
        if read.cancelled:  # bud1 (F3b): stopped by the read's cancel check: not a time-out, no row.
            if owner is not None:
                owner.was_cancelled = True
            return
        facts = {"stage": stage, "budget": word or read.word,  # bud1 (U5): request, task_budget or default.
                 "budget_s": round(read.budget if budget is None else budget, 3)}
        if owner is not None:
            if spends:  # F6: the read's own time ran out on a statement whose answer it needs: it is spent.
                owner.ran_out = owner.ran_out or stage
            if owner.said is not None:
                return  # F6: one row per read, naming the statement that ran out first.
            owner.said = facts
        self._say("log_index.query_timed_out", "A log search index query ran out of its time budget",
                  {**facts, "spent_s": round(time.monotonic() - read.started, 3),
                   **({} if stores is None else {"stores": sorted(set(stores))})})

    def early(self, stores: Iterable[str], budget: Budget | None = None) -> "EarlyRead | None":
        """early1 (E5): for a read before caught_up, the index as it stands, when it was carried (opened as it stood,
        having said caught_up on an earlier start: E1); None otherwise (the caller scans, as before). Its answers count
        only the rows of the files present on disk now (E3): a held file whose identity (its first line's hash) is not
        among the store's files, or a plain file now shorter than the offset held, counts none; a file whose presence
        cannot be told, or an identity two files on disk share (V2), is left out. So an answer is a lower bound: rows
        may be missing (the newest, not read yet), none is counted that the logs no longer hold. Per store,
        high_water_ns (E2): the newest row held of those files: rows written after it may not be in yet (each file's
        rows are read in order; across files of a store it is no guarantee).
        V1: one answer is one moment of the index. The read connection opened here holds ONE read transaction, in
        which the kept files are looked up and every query of the EarlyRead runs: a file id cannot be reused, nor a
        files row removed, between them. So an EarlyRead serves one request: the caller closes it (close(), or
        `with`); a use after that raises RuntimeError. A file removed from disk after the listing still counts in
        that answer: the gap any scan has (accepted).
        V3: the read's time begins before the listing; it is looked at between files. Raises IndexTimeout past the
        read's time (the caller scans)."""
        status = self.status()
        if not status["running"] or status["caught_up"] or status["carried"] is not True:
            return None
        stores = list(stores)
        read = self._reader(budget)
        try:
            began = time.monotonic()
            present = {store: self._present(store, read) for store in stores}  # First lines once per file (V3).
            listing_ms = int((time.monotonic() - began) * 1000)
            read.check()
            read.db.execute("BEGIN")
            files: dict[str, list[int]] = {}
            left_out: dict[str, int] = {}
            high: dict[str, int | None] = {}
            for store in stores:
                # V2: a held identity names one file (UNIQUE(store, identity) in files); one shared by two files on
                # disk is not in `present`.
                held = read.db.execute("SELECT file_id, identity, offset FROM files WHERE store=?", (store,)).fetchall()
                kept = [file_id for file_id, identity, offset in held if identity in present[store]
                        and (present[store][identity] is None or present[store][identity] >= offset)]
                files[store], left_out[store] = kept, len(held) - len(kept)
                read.check()
                # V5: the files table holds no newest time per file: the newest row of the kept files, by rows_time
                # from its top end (the live file is kept unless it was cut shorter).
                high[store] = read.db.execute(
                    f"SELECT MAX(occurred_ns) FROM rows WHERE store=? AND +file_id IN ({','.join('?' * len(kept))})",
                    (store, *kept)).fetchone()[0] if kept else None
        except sqlite3.OperationalError:
            read.close()
            if read.timed_out:
                self._ran_out("early", read, stores=stores)
                raise IndexTimeout("early") from None
            raise
        except BaseException:
            read.close()
            raise
        return EarlyRead(self, read, files, {"early": True, "lower_bound": True, "carried": True,
                                             "high_water_ns": high, "files_left_out": left_out,
                                             "listing_ms": listing_ms})

    def _present(self, store: str, read: _Read) -> dict[str, int | None]:
        """early1 (E3): the store's files on disk now, by identity: a plain file's size, or None for a .gz (never
        written again; its size is not the offset's measure). A file whose first line can't be read is left out; so
        is an identity two files share (V2: a .pending and its .gz mid-compression, or a copy: unsure). V3: a file's
        identity is remembered by its path and (inode, size, mtime); only a new or changed file has its first line
        read (the live file, which grows, has it read each time: one line). The read's time is looked at between
        files (sqlite3.OperationalError "interrupted", as a statement past its time)."""
        folder = STORE_FOLDERS[store]
        root = self.log_root / folder if folder else self.log_root
        found: dict[str, int | None] = {}
        twice: set[str] = set()
        listed: dict[str, tuple[tuple[int, int, int, int], str | None]] = {}
        for path in store_files(root):
            read.check()
            try:
                key, identity = self._known_identity(path)
            except (OSError, EOFError, zlib.error):
                continue
            listed[str(path)] = (key, identity)
            if identity is None:
                continue
            if identity in found or identity in twice:
                twice.add(identity)
                found.pop(identity, None)
                continue
            found[identity] = None if path.name.endswith(".gz") else key[2]
        self._remember_identities(root, listed, True)  # Only the files listed now are remembered.
        return found

    @staticmethod
    def _again(read: _Read, budget: Budget | float | None) -> _Read:
        """early1 (V1): the EarlyRead's one read connection, timed again for this query, as _reader times a new one."""
        if read._closed:
            raise RuntimeError("an EarlyRead serves one request: its read was closed")
        if isinstance(budget, Budget):
            if budget.ran_out is not None:  # F6: the read's time ran out: no further statement of it.
                raise IndexTimeout(budget.ran_out)
            seconds, read.word, read.owner, read._cancelled_check = (budget.seconds(), budget.word, budget,
                                                                      budget.cancelled)
        else:
            seconds = QUERY_BUDGET_SECONDS if budget is None else budget
            read.word, read.owner, read._cancelled_check = "default", None, None
        read.timed_out = read.cancelled = False
        read.started, read.budget = time.monotonic(), seconds
        read.deadline = read.started + seconds
        return read

    def span(self, stores: Iterable[str], budget: Budget | None = None,
             _files: Mapping[str, list[int]] | None = None, _read: _Read | None = None) -> dict[str, dict[str, int | None]]:
        """Per store: the time its indexed rows cover, its floor (rows below it were left out by the history days
        or the cap) and how far back the log files it read reach."""
        read = self._reader(budget) if _read is None else self._again(_read, budget)
        try:
            read.check()
            if _read is None:  # early1 (V1): an EarlyRead's moment is already held.
                read.db.execute("BEGIN")  # Fix Z4: every statement below reads one moment of the index.
            floors = self._floors(read.db)
            result = {}
            for store in stores:
                # Source345a: one aggregate per statement. A lone MIN or MAX is read from one end of rows_time;
                # both in one statement walk every row of the store (Run 16: past the budget at 494,343 rows).
                read.check()  # Fix Z4: the deadline between statements too, not only inside a long one.
                only, kept = _only(_files, store)  # early1 (E3): the files present, for an early answer.
                # early1 (V4): an early answer's logs reach back only as far as its kept files. V5: every row a file
                # holds is at or after the oldest row read from it, so the walk for the oldest held row of the kept
                # files begins at the oldest of the kept files that hold rows (not through the rows of files gone).
                # Only when files.rows is exact (rows_exact, this same moment); a kept file holding rows with no
                # oldest_ns: no start. Exact and no kept file holds a row: none.
                logs_from, start, unknown = read.db.execute(
                    f"SELECT MIN(oldest_ns), MIN(oldest_ns) FILTER (WHERE rows > 0), COUNT(*) FILTER (WHERE "
                    f"oldest_ns IS NULL AND rows > 0) FROM files WHERE store=?{only}", (store, *kept)).fetchone()
                read.check()
                exact = _files is not None and not unknown and read.db.execute(
                    "SELECT 1 FROM meta WHERE key='rows_exact'").fetchone() is not None
                if exact and start is None:
                    low = None
                else:
                    at = [start] if exact else []
                    low = read.db.execute(f"SELECT MIN(occurred_ns) FROM rows WHERE store=?"
                                          f"{' AND occurred_ns >= ?' if at else ''}{only}",
                                          (store, *at, *kept)).fetchone()[0]
                read.check()
                high = read.db.execute(f"SELECT MAX(occurred_ns) FROM rows WHERE store=?{only}",
                                       (store, *kept)).fetchone()[0]
                result[store] = {"from_ns": low, "to_ns": high, "floor_ns": floors.get(store, 0),
                                 "logs_from_ns": logs_from}
            return result
        except sqlite3.OperationalError:
            if read.timed_out:
                self._ran_out("span", read, stores=stores)
                raise IndexTimeout("span") from None
            raise
        finally:
            if _read is None:
                read.close()

    def expand(self, pairs: Iterable[tuple[str | None, str]], budget: Budget | None = None
               ) -> tuple[list[tuple[str | None, str]], bool, bool]:
        """Every task ID tied to these, through task_links, kind by kind; at most MAX_EXPANDED_IDS. A pair whose kind
        is None (the ID a person asked for) matches its value under any kind. (pairs, cut, out of time)."""
        found = list(dict.fromkeys((kind, value) for kind, value in pairs if isinstance(value, str) and value))
        any_kind = {value for kind, value in found if kind is None}
        read = self._reader(budget)
        try:
            read.check()
            frontier = list(found)
            for _ in range(MAX_EXPANSION_ROUNDS):
                if not frontier or len(found) >= MAX_EXPANDED_IDS:
                    break
                fresh = []
                for kind, value in frontier:
                    if kind is None:
                        fresh += read.db.execute("SELECT b_kind, b FROM task_links WHERE a=? UNION "
                                                 "SELECT a_kind, a FROM task_links WHERE b=?", (value, value)).fetchall()
                    else:
                        fresh += read.db.execute("SELECT b_kind, b FROM task_links WHERE a=? AND a_kind=? UNION "
                                                 "SELECT a_kind, a FROM task_links WHERE b=? AND b_kind=?",
                                                 (value, kind, value, kind)).fetchall()
                    if read.late():
                        raise sqlite3.OperationalError("interrupted")
                frontier = [pair for pair in dict.fromkeys(tuple(item) for item in fresh)
                            if pair not in found and pair[1] not in any_kind]
                found += frontier
        except sqlite3.OperationalError:
            if read.timed_out:
                self._ran_out("ties", read)
                return found[:MAX_EXPANDED_IDS], True, True
            raise
        finally:
            read.close()
        return found[:MAX_EXPANDED_IDS], len(found) > MAX_EXPANDED_IDS, False

    def kinds(self, values: list[str], budget: Budget | None = None) -> dict[str, list[str]]:
        """The ID kinds each value was seen as, in the rows indexed (a value tied only by `ids.linked` may have none)."""
        if not values:
            return {}
        read = self._reader(budget)
        try:
            read.check()
            found: dict[str, list[str]] = {}
            for value, kind in read.db.execute(f"SELECT DISTINCT value, kind FROM row_ids WHERE value IN "
                                               f"({','.join('?' * len(values))})", values):
                found.setdefault(value, []).append(kind)
        except sqlite3.OperationalError:
            if read.timed_out:
                self._ran_out("kinds", read)
                raise IndexTimeout("kinds") from None
            raise
        finally:
            read.close()
        return {value: sorted(kinds) for value, kinds in found.items()}

    def search(self, *, stores: Iterable[str], since_ns: int | None, until_ns: int | None, level=None,
               component=None, outcome=None, event_type=None, event_type_prefix=None, contains=None,
               task_pairs: list[tuple[str | None, str]] | None = None, correlation: Mapping[str, Any] | None = None,
               limit: int, extent: dict | None = None, failure: Mapping[str, Any] | None = None,
               budget: Budget | None = None, _files: Mapping[str, list[int]] | None = None, _read: _Read | None = None
               ) -> tuple[list[dict], bool, bool]:
        """The newest `limit` matching rows, oldest first; whether more matched; whether the time budget ran out
        (then the rows found so far, newest first in what was read). Source342a (X4): `extent`, a dict, is filled with
        every matching row's count, first and last time and count per event type (at most EXTENT_EVENT_TYPES), within
        the same time budget; it stays empty when the budget ran out, when a correlation key can only be tested on the
        row itself, or when the index could not count them (the rows found are answered all the same). Source345a: when
        its own time ran out it holds only ran_out="extent". Fix Z1: raises IndexTimeout("rows") when the time ran out
        before any row was found (the caller scans). lf1: `failure`, the failure filters (failed, failure_kind,
        failure_code)."""
        sql_ids, python_keys = split_correlation(correlation)
        where, args = self._where(stores, since_ns, until_ns, level, component, outcome, event_type,
                                  event_type_prefix, contains, task_pairs, sql_ids, failure, _files)
        read = self._reader(budget) if _read is None else self._again(_read, budget)
        found, more, rows_late = [], False, None
        try:
            read.check()
            if _read is None:  # early1 (V1): an EarlyRead's moment is already held.
                read.db.execute("BEGIN")  # Fix Y7: the rows and the extent are read from one moment of the index.
            # Source345a: the loop reads one row past the page and stops; SQLite stops there too (its sort keeps
            # only those), unless rows are tested here.
            cap, values = ("", args) if python_keys else (" LIMIT ?", [*args, limit + 1])
            for (blob,) in read.db.execute(f"SELECT record FROM rows WHERE {where} "
                                           f"ORDER BY occurred_ns DESC, row_id DESC{cap}", values):
                if read.late():
                    break
                record = json.loads(zlib.decompress(blob))
                if python_keys:
                    actual = record.get("correlation")
                    if not isinstance(actual, Mapping) or any(actual.get(key) != value
                                                              for key, value in python_keys.items()):
                        continue
                if len(found) == limit:
                    more = True
                    break
                found.append(record)
            rows_late = read.late()  # The rows' own answer: the extent's time never makes them "cut by time".
            if rows_late:
                self._ran_out("rows", read, stores=stores)
                if not found:  # Fix Z1: out of time with nothing in hand: the scan answers in this same call.
                    raise IndexTimeout("rows")
            if extent is not None and not python_keys and not rows_late:
                capped = time.monotonic() + EXTENT_BUDGET_SECONDS < read.deadline  # bud1 (F8)
                self._extent(read, where, args, extent)
                if extent.get("ran_out"):
                    # The extent is extra: the rows are whole, so it never spends the read (spends=False).
                    if read.owner is None or capped:
                        self._ran_out("extent", read, EXTENT_BUDGET_SECONDS, word="default", spends=False)
                    else:
                        self._ran_out("extent", read, spends=False)
        except sqlite3.OperationalError:
            if not read.timed_out:
                raise
            if rows_late is None:
                self._ran_out("rows", read, stores=stores)
                if not found:  # Fix Z1
                    raise IndexTimeout("rows") from None
        finally:
            if _read is None:
                read.close()
        found.reverse()
        return found, more, read.timed_out if rows_late is None else rows_late

    @staticmethod
    def _extent(read: _Read, where: str, args: list, extent: dict) -> None:
        """Source342a (X4): the matching rows' extent, or nothing (never a failed search for want of it). Fix Y7: at
        most EXTENT_BUDGET_SECONDS of what is left of the query's budget."""
        read.deadline = min(read.deadline, time.monotonic() + EXTENT_BUDGET_SECONDS)
        try:
            read.check()
            total, first, last = read.db.execute(f"SELECT COUNT(*), MIN(occurred_ns), MAX(occurred_ns) FROM rows "
                                                 f"WHERE {where}", args).fetchone()
            read.check()
            types = read.db.execute(f"SELECT event_type, COUNT(*) FROM rows WHERE {where} GROUP BY event_type "
                                    f"ORDER BY COUNT(*) DESC, event_type LIMIT ?",
                                    (*args, EXTENT_EVENT_TYPES + 1)).fetchall()
        except sqlite3.Error:
            if read.timed_out:
                extent["ran_out"] = "extent"  # Source345a: said, and never taken for the task's outline.
            return
        extent.update(matching_rows=total, first_ns=first, last_ns=last,
                      by_event_type={str(name): count for name, count in types[:EXTENT_EVENT_TYPES]},
                      more_event_types=len(types) > EXTENT_EVENT_TYPES)

    def event_types(self, *, stores: Iterable[str], since_ns: int | None, until_ns: int | None,
                    prefix: str | None, limit: int, level=None, component=None, outcome=None, event_type=None,
                    contains=None, task_pairs: list[tuple[str | None, str]] | None = None,
                    correlation: Mapping[str, Any] | None = None, failure: Mapping[str, Any] | None = None,
                    budget: Budget | None = None, _files: Mapping[str, list[int]] | None = None, _read: _Read | None = None
                    ) -> tuple[list[dict], bool]:
        """Event types present, with counts. Raises IndexTimeout past the time budget (the caller scans). lf1: every
        filter a search takes is applied here too; a correlation key the index does not hold raises ValueError (the
        caller scans: split_correlation), never ignored."""
        where, args = self._where_all(stores, since_ns, until_ns, level, component, outcome, event_type, prefix,
                                      contains, task_pairs, correlation, failure, _files)
        read = self._reader(budget) if _read is None else self._again(_read, budget)
        try:
            read.check()
            rows = read.db.execute(f"SELECT event_type, COUNT(*), MIN(occurred_ns), MAX(occurred_ns) FROM rows "
                                   f"WHERE {where} GROUP BY event_type ORDER BY COUNT(*) DESC, event_type LIMIT ?",
                                   (*args, limit + 1)).fetchall()
        except sqlite3.OperationalError:
            if read.timed_out:
                self._ran_out("event_types", read, stores=stores)
                raise IndexTimeout("event_types") from None
            raise
        finally:
            if _read is None:
                read.close()
        return ([{"event_type": row[0], "count": row[1], "first_ns": row[2], "last_ns": row[3]}
                 for row in rows[:limit]], len(rows) > limit)

    def failures(self, *, stores: Iterable[str], since_ns: int | None, until_ns: int | None, limit: int,
                 level=None, component=None, outcome=None, event_type=None, prefix=None, contains=None,
                 task_pairs: list[tuple[str | None, str]] | None = None, correlation: Mapping[str, Any] | None = None,
                 failure: Mapping[str, Any] | None = None, groups: int | None = FAILURE_GROUPS,
                 budget: Budget | None = None, _files: Mapping[str, list[int]] | None = None, _read: _Read | None = None
                 ) -> tuple[dict[str, Any], list[dict]]:
        """lf1: the failures matching a search, from one moment of the index: their count, first and last time, the
        counts by kind, code, event type and component (each most first, at most `groups`; None: all, for a caller
        that adds other rows and cuts once after), and the newest `limit` failure rows, oldest first. Raises IndexTimeout past the time budget (the caller scans), ValueError
        for a correlation key the index does not hold (the caller scans)."""
        where, args = self._where_all(stores, since_ns, until_ns, level, component, outcome, event_type, prefix,
                                      contains, task_pairs, correlation, {**dict(failure or {}), "failed": True},
                                      _files)
        read = self._reader(budget) if _read is None else self._again(_read, budget)
        try:
            read.check()
            if _read is None:  # early1 (V1): an EarlyRead's moment is already held.
                read.db.execute("BEGIN")  # The counts and the rows are read from one moment of the index.
            total, first, last = read.db.execute(f"SELECT COUNT(*), MIN(occurred_ns), MAX(occurred_ns) FROM rows "
                                                 f"WHERE {where}", args).fetchone()
            counts: dict[str, Any] = {"total": total, "first_ns": first, "last_ns": last}
            for name, column in FAILURE_COUNTS:
                read.check()
                found = read.db.execute(f"SELECT COALESCE({column}, ?) AS name, COUNT(*) FROM rows WHERE {where} "
                                        f"GROUP BY name ORDER BY COUNT(*) DESC, name LIMIT ?",
                                        (NO_VALUE, *args, -1 if groups is None else groups + 1)).fetchall()
                kept = found if groups is None else found[:groups]
                counts[name] = {str(key): count for key, count in kept}
                counts["more_" + name] = len(found) > len(kept)
            read.check()
            rows = [json.loads(zlib.decompress(blob)) for (blob,) in read.db.execute(
                f"SELECT record FROM rows WHERE {where} ORDER BY occurred_ns DESC, row_id DESC LIMIT ?",
                (*args, limit))]
        except sqlite3.OperationalError:
            if read.timed_out:
                self._ran_out("failures", read, stores=stores)
                raise IndexTimeout("failures") from None
            raise
        finally:
            if _read is None:
                read.close()
        rows.reverse()
        return counts, rows

    def _where_all(self, stores, since_ns, until_ns, level, component, outcome, event_type, prefix, contains,
                   task_pairs, correlation, failure, files=None):
        """lf1: the WHERE of a count, every filter in SQL. A correlation key only the row itself can show raises
        ValueError: a count can't test it here, so the caller scans."""
        sql_ids, python_keys = split_correlation(correlation)
        if python_keys:
            raise ValueError("a correlation key the index does not hold: scan")
        return self._where(stores, since_ns, until_ns, level, component, outcome, event_type, prefix, contains,
                           task_pairs, sql_ids, failure, files)

    @staticmethod
    def _where(stores, since_ns, until_ns, level, component, outcome, event_type, prefix, contains, task_pairs,
               sql_ids, failure=None, files=None):
        stores = list(stores)
        # Source345a: a search by IDs is led by its IDs. Its rows are looked up by row_id from row_ids and every other
        # term is tested on them; a unary + keeps SQLite from walking rows_time or rows_type instead. The work grows
        # with the rows of the IDs, not with the index (Run 16: a walk of 494,343 rows by time ran past the budget).
        on = "+" if task_pairs is not None or sql_ids else ""
        clauses = [f"{on}store IN ({','.join('?' * len(stores))})"]
        args: list[Any] = list(stores)
        if files is not None:  # early1 (E3): only the rows of files present on disk (a unary +: the plan is kept).
            kept = sorted({file_id for store in stores for file_id in files.get(store, ())})
            clauses.append(f"+file_id IN ({','.join('?' * len(kept))})" if kept else "0")
            args += kept
        if since_ns is not None:
            clauses.append(f"{on}occurred_ns >= ?")
            args.append(since_ns)
        if until_ns is not None:
            clauses.append(f"{on}occurred_ns <= ?")
            args.append(until_ns)
        for column, value in (("level", level), ("component", component), ("outcome", outcome),
                              ("event_type", event_type)):
            if value is not None:
                clauses.append(f"{on}{column} = ?")
                args.append(value)
        if prefix:
            clauses.append(f"{on}event_type >= ? AND {on}event_type < ?")
            args += [prefix, prefix + "\U0010ffff"]
        failure = failure or {}
        if failure.get("failed") is not None:  # lf1: whether the row is a failure (row_failure), however written.
            clauses.append("failed = 1" if failure["failed"] else "failed = 0")
        for column in ("failure_kind", "failure_code"):
            if failure.get(column) is not None:
                clauses.append(f"{column} = ?")
                args.append(failure[column])
        if contains:  # The scan's test: folded words in the folded message, or (lf1) in the failure's code and words.
            clauses.append("(instr(message_folded, ?) > 0 OR instr(COALESCE(failure_folded, ''), ?) > 0)")
            args += [contains.casefold()] * 2
        tested = sql_ids
        if task_pairs is None and sql_ids:  # Source345a: the first correlation ID leads; the rest are tested.
            (kind, value), tested = sql_ids[0], sql_ids[1:]
            clauses.append("row_id IN (SELECT row_id FROM row_ids WHERE value=? AND kind=?)")
            args += [value, kind]
        for kind, value in tested:
            clauses.append("EXISTS (SELECT 1 FROM row_ids AS c WHERE c.value=? AND c.kind=? AND c.row_id=rows.row_id)")
            args += [value, kind]
        if task_pairs is not None:
            any_kind = [value for kind, value in task_pairs if kind is None]
            typed = [(kind, value) for kind, value in task_pairs if kind is not None]
            parts = []
            if any_kind:
                parts.append(f"SELECT row_id FROM row_ids WHERE value IN ({','.join('?' * len(any_kind))})")
                args += any_kind
            if typed:
                parts.append("SELECT row_id FROM row_ids WHERE (value, kind) IN (VALUES "
                             + ",".join("(?,?)" for _ in typed) + ")")
                for kind, value in typed:
                    args += [value, kind]
            clauses.append(f"row_id IN ({' UNION '.join(parts)})" if parts else "0")
        return " AND ".join(clauses), args


def _only(files: Mapping[str, list[int]] | None, store: str) -> tuple[str, list[int]]:
    """early1 (E3): the clause and arguments that keep a statement to one store's present files (none: no row)."""
    if files is None:
        return "", []
    kept = list(files.get(store, ()))
    return (f" AND +file_id IN ({','.join('?' * len(kept))})", kept) if kept else (" AND 0", [])


class EarlyRead:
    """early1 (E5): what LogIndex.early() gives a read before caught_up on a carried index: the index's own queries
    (span, search, event_types, failures; the same arguments, answers and IndexTimeout), each counting only the rows
    of the files present on disk when early() looked (E3), and `facts`: early, lower_bound, carried, high_water_ns per
    store (E2: rows written after it may not be in yet), files_left_out per store, listing_ms.
    V1: it serves ONE request. Every query runs on the read connection early() opened, in its one read transaction
    (the moment the kept files were looked up in); close() (or leaving a `with`) ends it, and a query after that
    raises RuntimeError."""

    def __init__(self, index: "LogIndex", read: _Read, files: dict[str, list[int]], facts: dict[str, Any]) -> None:
        self._index, self._read, self._files, self.facts = index, read, files, facts

    def span(self, stores: Iterable[str], budget: Budget | None = None) -> dict[str, dict[str, int | None]]:
        return self._index.span(stores, budget, _files=self._files, _read=self._read)

    def search(self, **query: Any) -> tuple[list[dict], bool, bool]:
        return self._index.search(**query, _files=self._files, _read=self._read)

    def event_types(self, **query: Any) -> tuple[list[dict], bool]:
        return self._index.event_types(**query, _files=self._files, _read=self._read)

    def failures(self, **query: Any) -> tuple[dict[str, Any], list[dict]]:
        return self._index.failures(**query, _files=self._files, _read=self._read)

    def close(self) -> None:
        self._read.close()

    def __enter__(self) -> "EarlyRead":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def _text(value: Any) -> str | None:
    return value[:200] if isinstance(value, str) else None


def _next_chunk(size: int, took: float) -> int:
    """Source342a (X1b): the next backfill chunk, sized so one takes about BACKFILL_CHUNK_SECONDS; at most twice the
    last, never past CHUNK_BYTES (the longest line kept)."""
    wanted = size * 2 if took <= 0 else int(size * BACKFILL_CHUNK_SECONDS / took)
    return min(CHUNK_BYTES, max(BACKFILL_CHUNK_MIN, min(size * 2, wanted)))


@contextlib.contextmanager
def _atomic(db: sqlite3.Connection):
    """BF1: statements that stand or fall together. Inside a transaction (the pass's), a savepoint: on an error only
    they are undone and the transaction goes on; alone, a transaction of their own."""
    if db.in_transaction:
        db.execute("SAVEPOINT bf1_step")
        try:
            yield
        except BaseException:
            if db.in_transaction:  # SQLite may have undone the whole transaction itself (a full disk, an I/O error).
                db.execute("ROLLBACK TO bf1_step")
                db.execute("RELEASE bf1_step")
            raise
        db.execute("RELEASE bf1_step")
        return
    db.execute("BEGIN")
    try:
        yield
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    db.execute("COMMIT")


__all__ = ["INDEX_FOLDER", "INDEX_NAME", "IndexTimeout", "LogIndex", "STORE_FOLDERS", "fold", "open_for_read",
           "row_ids_and_links", "store_files"]
