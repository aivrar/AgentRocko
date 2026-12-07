"""bf2: what a pass of the log search index costs follows the rows it reads and removes, never the index's size.
Retention is paced like the backfill (a step only once the rest owed is paid, before and after caught_up) and its rounds
are sized by time (small at a trim's start, at most twice the last). A trim past the cap goes one day's share under it,
oldest rows first, ends with one row and then waits until that share has filled again; when removing rows cannot reach
its target it stops and the rows stay. The per-file row counts are exact: counted again on a carried index before
retention decides anything, and again when they drift. The failures counts' own index comes with a new index only.
The history days are set by each test (not read from the environment); the waits are on the index's rows."""
import json
import os
import sqlite3
import time
from pathlib import Path

from agent_rocko import log_index as li
from agent_rocko.log_index import LogIndex

DAY_NS = 86400 * 10**9
DAYS = 7


class Said(list):
    def __call__(self, event_type, message, details):
        self.append((event_type, details))

    def of(self, event_type):
        return [details for said, details in self if said == event_type]

    def order(self):
        return [said for said, _ in self]


def _write(root: Path, first: int, count: int, now: int, at=None, message=None) -> None:
    """Rows in time order unless `at` says otherwise, every tenth a stamped failure; each about 0.6 KB."""
    lines = []
    for n in range(first, first + count):
        row = {"event_id": f"e{n:06d}", "occurred_at_ns": at(n) if at else now - (100_000 - n) * 10**6,
               "level": "INFO", "component": "c" + str(n % 3), "event_type": f"row.{n % 7}", "outcome": "observed",
               "message": message() if message else "m" * 400, "correlation": {"operation_id": f"op-{n}"}}
        if n % 10 == 0:
            row["failure"] = {"kind": "process", "code": "cli_exit_error", "words": "it ended"}
        lines.append(json.dumps(row) + "\n")
    with (root / "operations.jsonl").open("a", encoding="utf-8") as stream:
        stream.write("".join(lines))


def _until(condition, seconds=180.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


def _index(root: Path, said: Said, cap: int | None = None) -> LogIndex:
    index = LogIndex(root, report=said)
    index.history_ns = DAYS * DAY_NS  # Set here: not the environment's history days.
    if cap is not None:
        index.cap_bytes = cap
    return index


def _run(root: Path, cap: int | None = None, wait_for=()) -> tuple[LogIndex, Said]:
    """The index's real thread, until caught_up and each row named in wait_for was said."""
    said = Said()
    index = _index(root, said, cap)
    index.start()
    for event_type in ("log_index.caught_up", *wait_for):
        assert _until(lambda: said.of(event_type)), (event_type, said.order())
    return index, said


def _look(index: LogIndex) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{index.path.as_posix()}?mode=ro", uri=True)


def _facts(db: sqlite3.Connection) -> dict:
    return {"rows": dict(db.execute("SELECT event_id, occurred_ns FROM rows").fetchall()),
            "row_ids": db.execute("SELECT COUNT(*) FROM row_ids").fetchone()[0],
            "orphans": db.execute("SELECT COUNT(*) FROM row_ids WHERE row_id NOT IN (SELECT row_id FROM rows)").fetchone()[0],
            "file_rows": db.execute("SELECT COALESCE(SUM(rows), 0) FROM files").fetchone()[0],
            "floors": dict(db.execute("SELECT key, value FROM meta WHERE key LIKE 'floor:%'").fetchall()),
            "used": LogIndex._used_bytes(db)}


def _failures(index: LogIndex, said: Said) -> dict:
    counted = dict(index._failures)
    for row in said.of("log_index.failures"):
        for key, count in row["failures"].items():
            counted[key] = counted.get(key, 0) + count
    return counted


def _round_log(monkeypatch) -> list:
    """Every _Rounds reset and finished round, as (the sizer's id, "reset", None) or (id, size asked, rows removed)."""
    log = []
    reset, done = li._Rounds.reset, li._Rounds.done

    def resetting(self):
        log.append((id(self), "reset", None))
        reset(self)

    def finishing(self, asked, removed, took):
        log.append((id(self), asked, removed))
        done(self, asked, removed, took)
    monkeypatch.setattr(li._Rounds, "reset", resetting)
    monkeypatch.setattr(li._Rounds, "done", finishing)
    return log


def _trims(log: list, sizer) -> list[list[int]]:
    """The sizes one sizer asked for, split at each reset (a trim's start)."""
    trims = [[]]
    for owner, what, _ in log:
        if owner == id(sizer):
            if what == "reset":
                trims.append([])
            else:
                trims[-1].append(what)
    return [sizes for sizes in trims if sizes]


def _removed(log: list, sizer) -> list[int]:
    return [removed for owner, what, removed in log if owner == id(sizer) and what != "reset"]


def test_a_trim_goes_a_day_s_share_under_the_cap_oldest_first_ends_with_one_row_and_waits_for_the_share(
        tmp_path, monkeypatch):
    # w5: the vacuum waits for VACUUM_MIN_FREE_PAGES free pages; this small index frees fewer, so the floor is
    # lowered here to keep B4's vacuum steps under test.
    monkeypatch.setattr(li, "VACUUM_MIN_FREE_PAGES", 1)
    now = time.time_ns()
    _write(tmp_path, 0, 3000, now)
    index, _ = _run(tmp_path)
    index.stop()
    used = _facts(_look(index))["used"]
    cap = used * 3 // 4
    mark = cap - cap // (DAYS + 1)
    log = _round_log(monkeypatch)
    index, said = _run(tmp_path, cap, wait_for=["log_index.trim"])

    def free_pages():
        with _look(index) as db:
            return db.execute("PRAGMA freelist_count").fetchone()[0]
    assert _until(lambda: free_pages() == 0), "B4: the freed pages are given back"
    index.stop()
    # B4: each vacuum step gives back what it asked for (its rows fetched), not one page a call.
    assert max(_removed(log, index._vacuum_rounds)) >= li.TRIM_MIN_ROUND_ROWS, _removed(log, index._vacuum_rounds)
    trim = said.of("log_index.trim")
    assert [row["reason"] for row in trim] == ["below_target"], trim
    assert trim[0]["target"] == mark and trim[0]["cap"] == cap and trim[0]["used_before"] > cap
    assert trim[0]["used_after"] <= mark and type(trim[0]["busy_ms"]) is int and trim[0]["rounds"] >= 1
    facts = _facts(_look(index))
    kept, every = facts["rows"], {f"e{n:06d}" for n in range(3000)}
    removed = every - set(kept)
    assert removed and facts["used"] <= mark < cap, (facts["used"], mark, cap)
    assert len(removed) == trim[0]["rows_removed"] and len(kept) > 3000 // 2, "a day's share went, not the index"
    times = {f"e{n:06d}": now - (100_000 - n) * 10**6 for n in range(3000)}
    assert max(times[name] for name in removed) < min(kept.values()), "the oldest by time went first"
    assert facts["file_rows"] == len(kept) and facts["orphans"] == 0, "the per-file counts are the rows held"
    caught = said.of("log_index.caught_up")[0]
    assert type(caught["retain_ms"]) is int and caught["rows"] == 3000 - caught["trimmed_rows"], caught
    trimmed = said.of("log_index.trimmed")
    assert sum(row["over_cap"] for row in trimmed) == len(removed)
    assert all(type(row["retain_ms"]) is int and row["rounds"] >= 1 for row in trimmed), trimmed
    # B2: the trim's first round is the small one; each next at most twice the last.
    sizes = _trims(log, index._cap_rounds)
    assert len(sizes) == 1 and sizes[0][0] == li.TRIM_FIRST_ROUND_ROWS, sizes
    assert all(after <= 2 * before for before, after in zip(sizes[0], sizes[0][1:])), sizes
    # A start after the trim: nothing trimmed at any pass (the share has not filled again).
    _write(tmp_path, 3000, 30, now)
    index, said = _run(tmp_path, cap)
    for _ in range(5):
        index.wake()
        assert index.catch_up()
    index.stop()
    facts = _facts(_look(index))
    assert not said.of("log_index.trim") and not said.of("log_index.trimmed")
    assert len(facts["rows"]) == len(kept) + 30
    assert said.of("log_index.caught_up")[0]["rows"] == facts["file_rows"] == len(facts["rows"])
    # Once the share has filled again (the cap is passed): one trim, a day's share under the cap again; its first
    # round the small one again.
    log.clear()
    _write(tmp_path, 3030, 600, now)
    index, said = _run(tmp_path, cap, wait_for=["log_index.trim"])
    for _ in range(5):
        index.wake()
        assert index.catch_up()
    index.stop()
    facts = _facts(_look(index))
    assert [row["reason"] for row in said.of("log_index.trim")] == ["below_target"]
    assert facts["used"] <= mark and facts["file_rows"] == len(facts["rows"])
    assert _trims(log, index._cap_rounds)[0][0] == li.TRIM_FIRST_ROUND_ROWS


def test_the_failures_index_comes_with_a_new_index_only_and_a_carried_one_is_counted_before_caught_up(tmp_path):
    """Round c: a new index has the failures cover index; a carried index (built before bf2) does not get it made and
    answers the failures counts the same with rows_failed. B5: its per-file counts are counted again before retention
    decides anything: one upkeep row with the rows held; bf3 (R1): after caught_up, whose rows are then null."""
    now = time.time_ns()
    _write(tmp_path, 0, 1000, now)
    index, said = _run(tmp_path)
    with_cover = index.failures(stores=["main"], since_ns=None, until_ns=None, limit=5)
    index.stop()
    db = _look(index)
    assert db.execute("SELECT 1 FROM sqlite_master WHERE name='rows_failed_cover'").fetchone(), "a new index has it"
    assert db.execute("SELECT value FROM meta WHERE key='rows_exact'").fetchone() == ("1",)
    assert not said.of("log_index.upkeep"), "a new index needs no upkeep"
    where, args = LogIndex._where(["main"], now - DAY_NS, now, None, None, None, None, None, None, None, [],
                                  {"failed": True})

    def plans(db):
        return [" ".join(row[3] for row in db.execute(
            f"EXPLAIN QUERY PLAN SELECT COALESCE({column}, ?) AS name, COUNT(*) FROM rows WHERE {where} "
            f"GROUP BY name ORDER BY COUNT(*) DESC, name LIMIT ?", ("(none)", *args, 41)))
            for column in ("failure_kind", "failure_code", "event_type", "component")]  # failures()' counts
    assert all("COVERING INDEX rows_failed_cover" in plan for plan in plans(db)), plans(db)
    db.close()
    # As an index built before bf2: no failures index, counts that still hold rows trimmed long ago.
    db = sqlite3.connect(index.path)
    db.execute("DROP INDEX rows_failed_cover")
    # w5: a new index no longer makes rows_failed; an index built before bf2 had it.
    db.execute("CREATE INDEX rows_failed ON rows(store, occurred_ns) WHERE failed = 1")
    db.execute("DELETE FROM meta WHERE key='rows_exact'")
    db.execute("UPDATE files SET rows=rows+500")
    db.commit()
    db.close()
    index, said = _run(tmp_path, wait_for=["log_index.upkeep"])
    order = said.order()
    assert order.index("log_index.caught_up") < order.index("log_index.upkeep"), order  # bf3 (R1).
    upkeep = said.of("log_index.upkeep")
    assert len(upkeep) == 1 and upkeep[0]["rows"] == 1000 and upkeep[0]["files_counted"] >= 1, upkeep
    assert set(upkeep[0]) == {"files_counted", "rows", "ms"} and type(upkeep[0]["ms"]) is int
    assert said.of("log_index.caught_up")[0]["rows"] is None, "bf3: said before the recount: no rows yet"
    without_cover = index.failures(stores=["main"], since_ns=None, until_ns=None, limit=5)
    assert without_cover == with_cover, "the same answer without the cover"
    counts, rows = without_cover
    assert counts["total"] == 100 and counts["by_code"] == {"cli_exit_error": 100} and len(rows) == 5
    index.stop()
    db = _look(index)
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='rows_failed_cover'").fetchone(), "not made"
    assert all("rows_failed" in plan for plan in plans(db)), plans(db)
    facts = _facts(db)
    assert facts["file_rows"] == len(facts["rows"]) == 1000
    db.close()
    index, said = _run(tmp_path)
    index.stop()
    assert not said.of("log_index.upkeep"), "counted once"


def test_a_recount_that_fails_is_undone_counted_and_done_in_a_later_pass_before_any_trim(tmp_path, monkeypatch):
    """B5: the recount's first round is refused by SQLite (an authorizer on the index's own connection denies its
    first count update): undone, counted as the pass's failure, not marked done; a later pass counts every file, says
    one upkeep row, and only then does retention trim (the cap is passed from the start)."""
    now = time.time_ns()
    _write(tmp_path, 0, 500, now)
    index, _ = _run(tmp_path)
    index.stop()
    used = _facts(_look(index))["used"]
    db = sqlite3.connect(index.path)
    db.execute("DELETE FROM meta WHERE key='rows_exact'")
    db.execute("UPDATE files SET rows=rows+50")
    db.commit()
    db.close()
    denied = [True]
    open_schema = LogIndex._open_schema

    def opened(self):
        db = open_schema(self)

        def authorizer(action, table, column, *_):
            if denied[0] and action == sqlite3.SQLITE_UPDATE and table == "files" and column == "rows":
                denied[0] = False
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        db.set_authorizer(authorizer)
        return db
    monkeypatch.setattr(LogIndex, "_open_schema", opened)
    index, said = _run(tmp_path, used // 2, wait_for=["log_index.upkeep", "log_index.trim"])
    index.stop()
    assert not denied[0], "the fault fired"
    assert _failures(index, said).get("pass:DatabaseError", 0) >= 1, _failures(index, said)
    order = said.order()
    assert order.count("log_index.upkeep") == 1 and order.index("log_index.upkeep") < order.index("log_index.trim")
    assert said.of("log_index.upkeep")[0]["rows"] == 500
    caught = said.of("log_index.caught_up")[0]
    assert caught["rows"] is None and caught["trimmed_rows"] == 0, caught  # bf3 (R1): before the recount.
    facts = _facts(_look(index))
    assert facts["file_rows"] == len(facts["rows"]) < 500


def test_a_recount_spread_over_passes_holds_every_trim_until_it_ends(tmp_path, monkeypatch):
    """B5: a carried index of three files whose recount takes one file a round and one round a pass (the pass's budget
    spent at once): no trim, though the cap is passed from the start, until the last file is counted and said."""
    import gzip
    now = time.time_ns()
    for number in range(2):  # Two archives, older, then the live file.
        _write(tmp_path, number * 200, 200, now - (2 - number) * 10**12)
        live = tmp_path / "operations.jsonl"
        name = f"operations.2026112{number}T000000000000Z.0000000{number}.jsonl.gz"
        (tmp_path / name).write_bytes(gzip.compress(live.read_bytes()))
        live.unlink()
    _write(tmp_path, 400, 200, now)
    index, _ = _run(tmp_path)
    index.stop()
    used = _facts(_look(index))["used"]
    with _look(index) as db:
        assert db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 3
    db = sqlite3.connect(index.path)
    db.execute("DELETE FROM meta WHERE key='rows_exact'")
    db.commit()
    db.close()
    monkeypatch.setattr(li, "PASS_BUDGET_SECONDS", 0.0)
    monkeypatch.setattr(li, "TRIM_ROUND_SECONDS", 0.0)
    rounds = []
    recount = LogIndex._recount

    def counting(self, db, may_go):
        left = None if self._recount_left is None else len(self._recount_left)
        result = recount(self, db, may_go)
        rounds.append((left, result))
        return result
    monkeypatch.setattr(LogIndex, "_recount", counting)
    index, said = _run(tmp_path, used // 2, wait_for=["log_index.upkeep", "log_index.trim"])
    index.stop()
    assert [result for _, result in rounds[:3]] == [False, False, True], rounds  # One file a pass.
    order = said.order()
    assert order.index("log_index.upkeep") < order.index("log_index.trim"), order
    assert said.of("log_index.upkeep")[0]["files_counted"] == 3


def test_counts_that_drifted_are_found_as_a_file_s_rows_go_and_counted_again(tmp_path):
    """B7: an index whose counts an older build left too high (it added and never subtracted) and still marked exact:
    once a file's rows are all gone and its count still says some are left, that is counted, rows_exact is cleared
    in the same round, and the next pass counts every file again."""
    now = time.time_ns()
    _write(tmp_path, 0, 300, now)
    index, _ = _run(tmp_path)
    index.stop()
    db = sqlite3.connect(index.path)
    db.execute("UPDATE files SET rows=rows+40")
    db.commit()
    db.close()
    said = Said()
    index = _index(tmp_path, said)
    index.history_ns = 10**9  # Every row is older than the history now: the file's rows all go.
    index.start()
    assert _until(lambda: said.of("log_index.upkeep")), said.order()
    index.stop()
    assert _failures(index, said).get("counts:_CountsDrifted", 0) >= 1, _failures(index, said)
    facts = _facts(_look(index))
    assert facts["rows"] == {} and facts["file_rows"] == 0
    assert _look(index).execute("SELECT value FROM meta WHERE key='rows_exact'").fetchone() == ("1",)


def test_on_a_slow_disk_retention_rounds_are_sized_by_time(tmp_path, monkeypatch):
    """bf2 round b, B2. Every removal is made slow (4 ms a row, as a cold disk at live scale made it: 5,000 rows in
    53 s). The first round removes 250 rows; the next rounds are sized from the measured pace to about a second each
    (never more than twice the last); in the end every aged row is gone and the per-file counts say so."""
    now = time.time_ns()
    _write(tmp_path, 0, 3000, now)
    index, _ = _run(tmp_path)
    index.stop()
    rounds = []
    original = LogIndex._delete_rows

    def slow(self, db, by_store, began=None):
        count = sum(len(rows) for rows in by_store.values())
        time.sleep(0.004 * count)
        rounds.append(count)
        return original(self, db, by_store, began)
    monkeypatch.setattr(LogIndex, "_delete_rows", slow)
    said = Said()
    index = _index(tmp_path, said)
    index.history_ns = 10**9  # Every row is older than the history now.
    index.start()
    assert _until(lambda: said.of("log_index.caught_up")), said.order()

    def left():
        with _look(index) as db:
            return db.execute("SELECT COUNT(*) FROM rows").fetchone()[0]
    assert _until(lambda: left() == 0, 300), (left(), rounds)
    index.stop()
    assert rounds[0] == li.TRIM_FIRST_ROUND_ROWS == 50, rounds  # w5: was 250.
    # About a second each at 250 rows a second; the last round takes what is left.
    assert all(50 <= count <= 400 for count in rounds[1:-1]) and rounds[-1] <= 400, rounds
    assert all(after <= 2 * before for before, after in zip(rounds, rounds[1:])), rounds
    assert sum(rounds) == 3000 and len(rounds) >= 10, rounds
    with _look(index) as db:
        assert db.execute("SELECT COALESCE(SUM(rows), 0) FROM files").fetchone()[0] == 0


def test_after_caught_up_no_retention_round_runs_with_its_rest_unpaid(tmp_path, monkeypatch):
    """B1, on the counters: every round of a trim that runs after caught_up comes straight after a paid rest (the
    rest owed, BACKFILL_REST_FACTOR times all the index's work, under REST_PAID_SECONDS); each round is made to take
    50 ms of real work and one wait is at most 50 ms here, so paying a round's rest takes several waits. B2: two trims
    in the one process, each starting with the small round."""
    monkeypatch.setattr(li, "BACKFILL_MAX_REST_SECONDS", 0.05)
    log = _round_log(monkeypatch)
    now = time.time_ns()
    _write(tmp_path, 0, 3000, now)
    index, _ = _run(tmp_path)
    index.stop()
    used = _facts(_look(index))["used"]
    events = []
    pay, delete = LogIndex._pay_rest, LogIndex._delete_rows

    def paying(self):
        paid = pay(self)
        events.append(("paid", self._rest_owed()) if paid else ("yielded", None))
        return paid

    def deleting(self, db, by_store, began=None):
        events.append(("round", self._caught_up_said))
        time.sleep(0.05)
        return delete(self, db, by_store, began)
    monkeypatch.setattr(LogIndex, "_pay_rest", paying)
    monkeypatch.setattr(LogIndex, "_delete_rows", deleting)
    said = Said()
    index = _index(tmp_path, said)
    index.start()
    assert _until(lambda: said.of("log_index.caught_up")), said.order()
    index.cap_bytes = used // 2  # Passed after caught_up: the trim runs after it.
    index.wake()
    assert _until(lambda: said.of("log_index.trim")), said.order()
    index.cap_bytes = said.of("log_index.trim")[0]["used_after"] // 2  # A second trim, in the same process.
    index.wake()
    assert _until(lambda: len(said.of("log_index.trim")) == 2), said.order()
    index.stop()
    sizes = _trims(log, index._cap_rounds)
    assert len(sizes) == 2 and [trim[0] for trim in sizes] == [li.TRIM_FIRST_ROUND_ROWS] * 2, sizes
    rounds = [at for at, event in enumerate(events) if event == ("round", True)]
    assert len(rounds) >= 3, events
    for at in rounds:
        kind, owed = events[at - 1]
        assert kind == "paid" and owed <= li.REST_PAID_SECONDS, events[max(0, at - 3):at + 1]
    # The share over the whole run: what is still owed at the stop is the last steps' rest, under a second here.
    assert index._backfill_rested >= li.BACKFILL_REST_FACTOR * index._backfill_busy - 1.0


def test_a_round_grows_at_most_twice_and_a_tiny_or_instant_round_is_no_pace():
    """B2: the sizer alone."""
    rounds = li._Rounds()
    assert rounds.size == li.TRIM_FIRST_ROUND_ROWS == 50  # w5: was 250.
    rounds.done(250, 250, 0.0005)  # Half a millisecond: no pace; twice the last at most, not 5,000.
    assert rounds.size == 500
    rounds.done(500, 500, 0.001)
    assert rounds.size == 1000
    rounds.done(1000, 1000, 0.2)  # 5,000 rows a second: twice the last bounds it.
    assert rounds.size == 2000
    rounds.done(2000, 2000, 4.0)  # 500 rows a second: a second's worth.
    assert rounds.size == 500
    rounds.done(500, 20, 0.5)  # Ran out with 20 rows: no pace, no growth.
    assert rounds.size == 500
    rounds.done(500, 500, 100.0)
    assert rounds.size == li.TRIM_MIN_ROUND_ROWS
    rounds.reset()
    assert rounds.size == li.TRIM_FIRST_ROUND_ROWS


def test_ties_over_the_cap_end_the_trim_as_rows_cannot_reach_and_the_rows_stay(tmp_path):
    """B3 with lf7's rule: the ties alone are over the cap; the trim's measure (once it freed pages) says removing rows
    cannot reach its target: one trim row, counted once, the rows that are left stay, and no trim at later passes."""
    now = time.time_ns()
    _write(tmp_path, 0, 2000, now)
    said = Said()
    index = _index(tmp_path, said)
    index.run_pass()
    db = index._connect()
    rows_used = LogIndex._used_bytes(db)
    db.execute("BEGIN")
    db.executemany("INSERT INTO task_links(a, a_kind, b, b_kind, seen_ns) VALUES(?,?,?,?,?)",
                   [("w" + str(n) + "x" * 200, "workflow_id", "o" + str(n) + "y" * 200, "operation_id", now)
                    for n in range(20000)])
    db.execute("COMMIT")
    index.cap_bytes = (LogIndex._used_bytes(db) - rows_used) // 2
    index.run_pass()
    left = db.execute("SELECT COUNT(*) FROM rows").fetchone()[0]
    assert 0 < left < 2000, left
    for _ in range(3):
        index.run_pass()
    assert db.execute("SELECT COUNT(*) FROM rows").fetchone()[0] == left, "later passes remove no more rows"
    assert [row["reason"] for row in said.of("log_index.trim")] == ["rows_cannot_reach"], said.of("log_index.trim")
    assert index._failures == {"cap:_CapNotRows": 1}
    index._close()


def test_a_healthy_trim_whose_first_round_frees_no_page_goes_on_to_its_target(tmp_path, monkeypatch):
    """B3's guard: the oldest 250 rows sit between the newest ones (each page keeps a newest row), so the first round
    frees almost nothing; that is no measure that rows cannot reach the target: the trim goes on and ends below it."""
    now = time.time_ns()
    old_and_newest = [now - 10**12 + n * 10**6 if n % 2 == 0 else now + n * 10**6 for n in range(500)]
    _write(tmp_path, 0, 500, now, at=lambda n: old_and_newest[n], message=lambda: os.urandom(500).hex())
    _write(tmp_path, 500, 3000, now, at=lambda n: now - 10**11 + n * 10**6, message=lambda: os.urandom(500).hex())
    said = Said()
    index = _index(tmp_path, said)
    index.run_pass()
    db = index._connect()
    used = LogIndex._used_bytes(db)
    freed = []
    delete = LogIndex._delete_rows

    def measured(self, db, by_store, began=None):
        before = LogIndex._used_bytes(db)
        removed = delete(self, db, by_store, began)
        freed.append((removed, before - LogIndex._used_bytes(db)))
        return removed
    monkeypatch.setattr(LogIndex, "_delete_rows", measured)
    index.cap_bytes = used * 3 // 4
    for _ in range(40):
        index.run_pass()
        if said.of("log_index.trim"):
            break
    page = db.execute("PRAGMA page_size").fetchone()[0]
    assert freed[0][0] == li.TRIM_FIRST_ROUND_ROWS and freed[0][1] <= 4 * page, freed[:3]  # The first round: (almost) no page.
    assert [row["reason"] for row in said.of("log_index.trim")] == ["below_target"], said.of("log_index.trim")
    assert LogIndex._used_bytes(db) <= index._trim_target() and db.execute("SELECT COUNT(*) FROM rows").fetchone()[0]
    index._close()


def test_over_the_cap_with_no_rows_left_ends_as_no_older_rows_once(tmp_path):
    """B3: nothing to remove (only ties): the trim ends at once with its row and its count, and the next trim waits
    for a share of growth: no trim at the later passes."""
    said = Said()
    index = _index(tmp_path, said)
    index.run_pass()
    db = index._connect()
    db.execute("BEGIN")
    db.executemany("INSERT INTO task_links(a, a_kind, b, b_kind, seen_ns) VALUES(?,?,?,?,?)",
                   [("w" + str(n) + "x" * 200, "workflow_id", "o" + str(n), "operation_id", time.time_ns())
                    for n in range(3000)])
    db.execute("COMMIT")
    index.cap_bytes = LogIndex._used_bytes(db) // 2
    for _ in range(4):
        index.run_pass()
    assert [row["reason"] for row in said.of("log_index.trim")] == ["no_older_rows"], said.of("log_index.trim")
    assert index._failures == {"trim_no_older_rows:_TrimStopped": 1}
    index._close()


def test_aged_ties_go_in_rounds_sized_like_the_rows(tmp_path, monkeypatch):
    """B4: ties older than the history days go in rounds (each its own statement): the first the small one, each next
    at most twice the last; the rows stay."""
    now = time.time_ns()
    _write(tmp_path, 0, 200, now)
    index, _ = _run(tmp_path)
    index.stop()
    db = sqlite3.connect(index.path)
    db.executemany("INSERT INTO task_links(a, a_kind, b, b_kind, seen_ns) VALUES(?,?,?,?,?)",
                   [(f"old-{n}", "job_id", f"wf-{n}", "workflow_id", 1000 + n) for n in range(20000)])
    db.commit()
    db.close()
    log = _round_log(monkeypatch)
    said = Said()
    index = _index(tmp_path, said)
    index.start()

    def old_ties():
        with _look(index) as db:
            return db.execute("SELECT COUNT(*) FROM task_links WHERE a LIKE 'old-%'").fetchone()[0]
    assert _until(lambda: old_ties() == 0), old_ties()
    index.stop()
    sizes = [size for trim in _trims(log, index._tie_rounds) for size in trim]
    assert sizes[0] == li.TRIM_FIRST_ROUND_ROWS and len(sizes) >= 3, sizes
    assert all(after <= 2 * before for before, after in zip(sizes, sizes[1:])), sizes
    with _look(index) as db:
        assert db.execute("SELECT COUNT(*) FROM rows").fetchone()[0] == 200, "only the old ties went"
