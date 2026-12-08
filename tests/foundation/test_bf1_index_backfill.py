"""BF1: the log index's backfill at a start. One commit per pass (or per spent budget inside a long file), not per
chunk; each file's offset moves with its rows in one transaction, so a kill at any moment neither loses a row nor indexes
one twice at the next start; a .gz rotated while AR was down is re-entered at its offset with no rest per skipped
chunk; the caught_up row says how many passes ran and the longest one.
Real log files, the real index with its own pass thread; a real child process killed with SIGKILL."""
from __future__ import annotations

import gzip
import json
import os
import queue
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import log_index as li
from agent_rocko.log_index import LogIndex

PAD = "p" * 400  # About 600 bytes a row, as AR's own rows.


def _lines(first: int, count: int, tag: str = "bf1") -> str:
    now = time.time_ns() - 3600 * 10**9
    return "".join(json.dumps({"event_id": f"{tag}-{number:06d}", "occurred_at_ns": now + number * 1000,
                               "event_type": f"{tag}.row{number % 5}", "level": "INFO", "component": "t",
                               "message": f"row {number}", "details": {"pad": PAD}, "correlation": {}}) + "\n"
                   for number in range(first, first + count))


def _archive_name(part: int) -> str:
    return f"operations.20261121T{100000000000 + part:012d}Z.{part:08x}.jsonl.pending"


def _logs(root: Path, archives: int, per: int, live: int) -> int:
    root.mkdir(parents=True, exist_ok=True)
    number = 0
    for part in range(archives):
        (root / _archive_name(part)).write_text(_lines(number, per), encoding="utf-8")
        number += per
    (root / "operations.jsonl").write_text(_lines(number, live), encoding="utf-8")
    return number + live


def _scan(root: Path) -> list[str]:
    """Every event_id in the store's files, read as the log's own reader would, in order."""
    ids = []
    for path in li.store_files(root):
        raw = gzip.decompress(path.read_bytes()) if path.name.endswith(".gz") else path.read_bytes()
        ids += [json.loads(line)["event_id"] for line in raw.splitlines() if line.strip()]
    return ids


def _indexed(root: Path) -> list[str]:
    db = sqlite3.connect(root / li.INDEX_FOLDER / li.INDEX_NAME)
    try:
        return [event_id for (event_id,) in db.execute("SELECT event_id FROM rows ORDER BY row_id")]
    finally:
        db.close()


def _counted(index: LogIndex) -> dict:
    """Counts on the index's own connection and methods: COMMITs, chunks (each _commit was a COMMIT before BF1),
    slices, passes, rows handed to _insert, rests."""
    seen = {"commits": 0, "chunks": 0, "slices": 0, "passes": 0, "inserted": 0, "rests": 0, "file": None,
            "rests_in": {}}
    commit, slice_, run_pass = index._commit, index._slice, index.run_pass
    insert, breathe, index_file, commit_open = index._insert, index._breathe, index._index_file, index._commit_open

    def counting_commit_open(db):  # B8: the passes' own commits (pass ends and slices), not retention's.
        seen["commits"] += not index._caught_up_said
        return commit_open(db)

    def counting_commit(*args, **kwargs):
        seen["chunks"] += 1
        return commit(*args, **kwargs)

    def counting_slice(db):
        before, read = index._slice_ends, index._slice_read
        slice_(db)
        if index._slice_ends != before and not index._caught_up_said:
            seen["slices"] += 1
            # Each slice was due: its budget spent (read after the real check, so never early) or CHUNK_BYTES read.
            seen.setdefault("due", []).append(time.monotonic() >= before or read >= li.CHUNK_BYTES)

    def counting_pass(*args, **kwargs):  # The pass thread calls run_pass(force_retain=False).
        if not index._caught_up_said:
            seen["passes"] += 1
        return run_pass(*args, **kwargs)

    def counting_insert(db, store, file_id, rows):
        seen["inserted"] += len(rows)
        return insert(db, store, file_id, rows)

    def counting_breathe():
        seen["rests"] += 1
        seen["rests_in"][seen["file"]] = seen["rests_in"].get(seen["file"], 0) + 1
        took = breathe()
        seen.setdefault("took_in", {}).setdefault(seen["file"], []).append(took)
        return took

    def naming_file(db, store, path, identity):
        seen["file"] = path.name
        return index_file(db, store, path, identity)

    index._commit, index._slice, index.run_pass = counting_commit, counting_slice, counting_pass
    index._insert, index._breathe, index._index_file = counting_insert, counting_breathe, naming_file
    index._commit_open = counting_commit_open
    return seen


def _start_until_caught_up(root: Path, timeout: float = 300, stop: bool = True) -> tuple[LogIndex, dict, dict]:
    said = []
    index = LogIndex(root, report=lambda kind, message, details: said.append((kind, details)))
    seen = _counted(index)
    index.start()
    deadline = time.monotonic() + timeout
    caught = None
    while caught is None and time.monotonic() < deadline:
        caught = next((details for kind, details in said if kind == "log_index.caught_up"), None)
        # A pass that raised is retried forever and never says caught_up: fail now, not after `timeout` s.
        raised = [details for kind, details in said if kind == "log_index.failures"
                  and any(key.startswith("pass:") for key in details["failures"])]
        if caught is None and raised:
            index.stop(30)
            pytest.fail(f"a pass raised before caught_up: {raised[-1]}")
        time.sleep(0.05)
    if stop:
        assert index.stop(30), "the index thread stopped"
    assert caught is not None, f"no caught_up row in {timeout} s"
    return index, seen, caught


def test_bf1_a_stall_s_rest_keeps_its_ceiling_and_the_rest_of_its_debt_is_carried_not_dropped(tmp_path):
    index = LogIndex(tmp_path / "logs")
    waits = []
    index._stop = SimpleNamespace(wait=lambda seconds: waits.append(seconds) or False, is_set=lambda: False)
    index._work_began = time.monotonic() - 10.0  # A ten-second disk stall.
    assert index._breathe() >= 10.0 and index._breathe() is not None
    assert waits == [li.BACKFILL_MAX_REST_SECONDS] * 2, "the second rest still pays the stall's debt"
    # w5: what is carried is capped at BACKFILL_MAX_REST_DEBT_SECONDS (a cold read once left a minute owed).
    assert li.BACKFILL_MAX_REST_DEBT_SECONDS - 1.0 < index._rest_owed() <= li.BACKFILL_MAX_REST_DEBT_SECONDS


def test_bf1_a_rest_taken_pays_the_debt_down(tmp_path):
    index = LogIndex(tmp_path / "logs")
    index._work_began = time.monotonic() - 0.2  # 0.2 s of work: 0.6 s owed.
    began = time.monotonic()
    assert index._breathe() is not None
    assert time.monotonic() - began >= 0.5, "the real rest was taken"
    assert index._rest_owed() < 0.1, "and it took the debt down"


def test_bf1_a_backfill_that_never_catches_up_banks_no_rest_credit(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    (root / "operations.jsonl").write_bytes(b"no whole first line")  # Behind at every pass, read at none.
    index = LogIndex(root)
    index.start()
    try:
        time.sleep(4 * li.MIN_PASS_GAP_SECONDS + 0.5)
        assert not index._caught_up_said and index._backfill_passes >= 3
        assert index._backfill_rested <= li.BACKFILL_REST_FACTOR * index._backfill_busy + 0.01, (
            "gaps count as rest only up to what was owed", index._backfill_rested, index._backfill_busy)
    finally:
        assert index.stop(30)


def test_bf1_rest_still_owed_at_caught_up_is_paid_after_it_and_a_search_is_not_held(tmp_path):
    root = tmp_path / "logs"
    _logs(root, archives=0, per=0, live=200)
    index, _, _ = _start_until_caught_up(root, stop=False)
    try:
        index._backfill_busy += 1.0  # 3 s owed when caught_up was said.
        began = time.monotonic()
        assert index.catch_up(5) and time.monotonic() - began < 1.0, "a search's ask cuts the rest short"
        deadline = time.monotonic() + 20
        while index._rest_owed() > 0.05 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert index._rest_owed() <= 0.05, "paid in the gaps after caught_up"
    finally:
        assert index.stop(30)


def test_bf1_a_pass_that_raises_keeps_its_finished_chunks_and_counts_as_a_pass(tmp_path, monkeypatch):
    root = tmp_path / "logs"
    total = _logs(root, archives=0, per=0, live=3000)
    index = LogIndex(root)
    index._breathe = lambda: 0.0  # Full pace; the chunks stay small (BACKFILL_CHUNK_START).
    parse, calls = index._parse, []

    def failing_parse(data, cutoff):
        calls.append(1)
        if len(calls) == 3:
            raise RecursionError("an error no file handler catches")
        return parse(data, cutoff)

    monkeypatch.setattr(index, "_parse", failing_parse)
    with pytest.raises(RecursionError):
        index.run_pass()
    kept = _indexed(root)
    assert 0 < len(kept) < total and kept == _scan(root)[:len(kept)], "the two finished chunks were committed"
    db = sqlite3.connect(root / li.INDEX_FOLDER / li.INDEX_NAME)
    try:
        offset = db.execute("SELECT offset FROM files").fetchone()[0]
    finally:
        db.close()
    assert sum(1 for line in (root / "operations.jsonl").read_bytes()[:offset].splitlines()) == len(kept)
    monkeypatch.setattr(index, "_parse", parse)
    index.run_pass()
    assert _indexed(root) == _scan(root) and index._caught_up_said
    assert index._backfill_passes == 2 and index._backfill_rows == total, "the raised pass counted; rows once"


def test_bf1_an_unthrottled_pass_commits_once_per_chunk_bytes_read(tmp_path):
    root = tmp_path / "logs"
    _logs(root, archives=0, per=0, live=10)
    index = LogIndex(root)
    index.run_pass()
    assert index._caught_up_said
    with open(root / "operations.jsonl", "a", encoding="utf-8") as stream:
        stream.write(_lines(10, 2 * li.CHUNK_BYTES // len(_lines(0, 1)) + 10))  # Over two CHUNK_BYTES new.
    commits, commit_open = [], index._commit_open
    index._commit_open = lambda db: commits.append(1) or commit_open(db)
    index.run_pass()
    assert len(commits) >= 2, "a slice is bounded by what it took in, not only by time"
    assert _indexed(root) == _scan(root)


def test_bf1_the_same_rows_are_indexed_with_one_commit_per_pass_not_one_per_chunk(tmp_path):
    root = tmp_path / "logs"
    total = _logs(root, archives=3, per=1500, live=3000)
    _, seen, caught = _start_until_caught_up(root)
    assert _indexed(root) == _scan(root) and len(_scan(root)) == total, "every row once, in the files' order"
    # Before BF1 each chunk (each _commit) was its own COMMIT; now one per pass, plus one per slice.
    assert seen["commits"] == seen["passes"] + seen["slices"], seen
    assert all(seen.get("due", [])), ("no commit before its budget or CHUNK_BYTES", seen)
    assert caught["passes"] == seen["passes"] and type(caught["passes"]) is int
    assert type(caught["longest_pass_ms"]) is int and 0 < caught["longest_pass_ms"] <= caught["backfill_seconds"] * 1000
    warnings.warn("BF1 commits: " + json.dumps({key: seen[key] for key in ("commits", "chunks", "slices", "passes")}
                                               | {"caught_up": caught}))


CHILD = r"""
import sys, time
from pathlib import Path
from agent_rocko import log_index as li
li.PASS_BUDGET_SECONDS = float(sys.argv[2])  # 0: the first chunk's slice commits; the archive's next chunk holds.
index = li.LogIndex(Path(sys.argv[1]))
commit, slice_, insert = index._commit, index._slice, index._insert
state = {"slices": 0}
def hold():
    print("hold", index._backfill_rows + index._pending_rows, flush=True)
    time.sleep(600)  # Held here, inside the pass, until the parent's SIGKILL.
def held_commit(*args, **kwargs):
    commit(*args, **kwargs)
    if state["slices"]:  # The first chunk after a committed slice: its rows and offset are in the open transaction.
        hold()
def held_insert(db, store, file_id, rows):
    insert(db, store, file_id, rows)
    index._pending_rows += len(rows)
    hold()  # Inside the first chunk's savepoint: its rows written, its offset not; nothing of the pass committed.
def said_slice(db):
    before = index._slice_ends
    slice_(db)
    state["slices"] += index._slice_ends != before
if sys.argv[3] == "after_a_slice":
    index._commit, index._slice = held_commit, said_slice
else:
    index._insert = held_insert
index.start()
time.sleep(600)
"""


@pytest.mark.skipif(os.name != "posix", reason="SIGKILL")
@pytest.mark.parametrize("kill_point", ["after_a_slice", "in_a_savepoint_before_any_commit"])
def test_bf1_a_real_child_killed_mid_pass_loses_no_row_and_the_next_start_indexes_none_twice(tmp_path, kill_point):
    root = tmp_path / "logs"
    total = _logs(root, archives=1, per=1000, live=7000)
    child = subprocess.Popen([sys.executable, "-c", CHILD, str(root), "0", kill_point], stdout=subprocess.PIPE,
                             text=True,
                             env=dict(os.environ))
    assert child.pid > 0
    lines: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: [lines.put(line.strip()) for line in child.stdout], daemon=True).start()
    try:
        line = lines.get(timeout=120)
        assert line.startswith("hold "), line
        handled = int(line.split()[1])  # Rows the child had put in the index, committed or not.
        os.kill(child.pid, signal.SIGKILL)  # Mid-pass: the chunk after the last commit is open.
        assert child.wait(30) == -signal.SIGKILL
    finally:
        if child.poll() is None:
            os.kill(child.pid, signal.SIGKILL)
            child.wait(30)
    # What the killed child left: for each file, its rows are exactly the lines up to its committed offset.
    db = sqlite3.connect(root / li.INDEX_FOLDER / li.INDEX_NAME)
    try:
        files = db.execute("SELECT file_id, name, offset FROM files").fetchall()
        for file_id, name, offset in files:
            lines_before = sum(1 for line in (root / name).read_bytes()[:offset].splitlines() if line.strip())
            assert db.execute("SELECT COUNT(*) FROM rows WHERE file_id=?", (file_id,)).fetchone()[0] == lines_before
    finally:
        db.close()
    kept = _indexed(root)
    if kill_point == "after_a_slice":
        assert 0 < len(kept) < handled < total, "killed mid-pass: a slice committed, the rows after it were not"
    else:
        assert 0 == len(kept) < handled < total, "killed in the first chunk's savepoint: nothing of it committed"
    assert kept == _scan(root)[:len(kept)]
    _, seen, _ = _start_until_caught_up(root)
    assert _indexed(root) == _scan(root) and len(set(_indexed(root))) == total, "every row once, none missing"
    assert seen["inserted"] == total - len(kept), "the next start read on from the committed offsets, nothing twice"
    warnings.warn(f"BF1 kill {kill_point}: {len(kept)} of {total} rows committed at the kill; the next start inserted "
                  f"{seen['inserted']}")


class _SlowSkip(gzip.GzipFile):
    """A slow disk for the .gz skip only: its reads are CHUNK_BYTES long, a backfill chunk's are shorter."""

    def read(self, size=-1):
        if size == li.CHUNK_BYTES:
            time.sleep(0.5)
        return super().read(size)


def test_bf1_a_gz_rotated_while_ar_was_down_is_reentered_at_its_offset_with_no_rest_per_skipped_chunk(tmp_path,
                                                                                                     monkeypatch):
    root = tmp_path / "logs"
    first = _logs(root, archives=0, per=0, live=8000)
    _start_until_caught_up(root)
    live = root / "operations.jsonl"
    with open(live, "a", encoding="utf-8") as stream:
        stream.write(_lines(first, 300))
    rotated = root / _archive_name(50).replace(".jsonl.pending", ".jsonl.gz")
    rotated.write_bytes(gzip.compress(live.read_bytes(), 6))
    live.write_text(_lines(first + 300, 100), encoding="utf-8")
    skipped = 8000 * len(_lines(0, 1))
    assert skipped > 8 * li.BACKFILL_CHUNK_START and skipped > li.CHUNK_BYTES, "many skipped chunks"
    monkeypatch.setattr(li.gzip, "GzipFile", _SlowSkip)
    _, seen, _ = _start_until_caught_up(root)
    assert seen["took_in"][rotated.name][0] < 0.5, "B5: the skip's time is kept out of the first chunk's own time"
    assert _indexed(root) == _scan(root) and len(_indexed(root)) == first + 400
    assert seen["inserted"] == 400, "only what came after the old offset was read"
    assert seen["rests_in"].get(rotated.name, 0) <= 2, ("rests only after the new reading and the file's end",
                                                        seen["rests_in"])
    db = sqlite3.connect(root / li.INDEX_FOLDER / li.INDEX_NAME)
    try:
        row = db.execute("SELECT complete, rows, offset FROM files WHERE name=?", (rotated.name,)).fetchone()
    finally:
        db.close()
    assert row == (1, first + 300, len(gzip.decompress(rotated.read_bytes())))
