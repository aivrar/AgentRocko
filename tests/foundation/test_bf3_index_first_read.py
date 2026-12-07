"""bf3: until the log search index says caught_up, a pass reads the logs and does nothing else (R1: no retention round,
recount, vacuum step or checkpoint); F1: an index built again inside a pass after caught_up does nothing else in that
pass; F6: the rest owed at caught_up is paid in the gaps and never holds a pass. (early1: the hurry, R2/R2b/F2-F5,
is gone, and its tests with it.) The history days are set by each test; the waits are on the index's rows."""
import json
import sqlite3
import time
from pathlib import Path


from agent_rocko import log_index as li
from agent_rocko.log_index import LogIndex

DAY_NS = 86400 * 10**9


class Said(list):
    def __init__(self, hook=None):
        super().__init__()
        self.hook = hook

    def __call__(self, event_type, message, details):
        if self.hook is not None:
            self.hook(event_type, details)
        self.append((event_type, details))

    def of(self, event_type):
        return [details for said, details in self if said == event_type]

    def order(self):
        return [said for said, _ in self]


def _write(root: Path, first: int, count: int, now: int) -> None:
    lines = [json.dumps({"event_id": f"e{n:06d}", "occurred_at_ns": now - (100_000 - n) * 10**6, "level": "INFO",
                         "component": "c", "event_type": f"row.{n % 7}", "outcome": "observed", "message": "m" * 400,
                         "correlation": {"operation_id": f"op-{n}"}}) + "\n" for n in range(first, first + count)]
    with (root / "operations.jsonl").open("a", encoding="utf-8") as stream:
        stream.write("".join(lines))


def _until(condition, seconds=180.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


def _start(root: Path, said: Said, cap: int | None = None) -> LogIndex:
    index = LogIndex(root, report=said)
    index.history_ns = 7 * DAY_NS  # Set here: not the environment's history days.
    if cap is not None:
        index.cap_bytes = cap
    index.start()
    return index


def test_a_carried_index_over_its_cap_says_caught_up_before_any_housekeeping_and_then_does_it(tmp_path, monkeypatch):
    """R1: a carried index (counts not exact, as before bf2), over its cap, with new rows to read: caught_up comes
    first, with null rows; no retention step of any kind ran before it (recount, rounds, vacuum, checkpoint all go
    through _retain_steps); then the recount's upkeep row and the trim follow."""
    now = time.time_ns()
    _write(tmp_path, 0, 1000, now)
    said = Said()
    index = _start(tmp_path, said)
    assert _until(lambda: said.of("log_index.caught_up")), said.order()
    index.stop()
    look = sqlite3.connect(f"file:{index.path.as_posix()}?mode=ro", uri=True)
    used = LogIndex._used_bytes(look)
    look.close()
    db = sqlite3.connect(index.path)
    db.execute("DELETE FROM meta WHERE key='rows_exact'")
    db.execute("UPDATE files SET rows=rows+50")
    db.commit()
    db.close()
    _write(tmp_path, 1000, 300, now)  # New rows since: the backfill reads them.
    steps = []
    retain_steps = LogIndex._retain_steps

    def recording(self, db, deadline, work):
        steps.append(self._caught_up_said)
        return retain_steps(self, db, deadline, work)
    monkeypatch.setattr(LogIndex, "_retain_steps", recording)
    said = Said()
    index = _start(tmp_path, said, cap=used // 2)
    for event_type in ("log_index.caught_up", "log_index.upkeep", "log_index.trim"):
        assert _until(lambda: said.of(event_type)), (event_type, said.order())
    index.stop()
    order = said.order()
    first = order.index("log_index.caught_up")
    assert not {"log_index.upkeep", "log_index.trim", "log_index.trimmed"} & set(order[:first]), order
    assert steps and all(steps), "no retention step ran in a pass that began before caught_up"
    caught = said.of("log_index.caught_up")[0]
    assert caught["rows"] is None and caught["retain_ms"] == 0 and caught["trimmed_rows"] == 0, caught
    assert caught["backfill_rows_read"] == 300, caught
    assert said.of("log_index.upkeep")[0]["rows"] == 1300


def test_an_index_built_again_inside_a_pass_after_caught_up_does_nothing_else_in_that_pass(tmp_path, monkeypatch):
    """F1: the pass decides it is a backfill pass after _connect, which may build the index again: then R1 holds."""
    now = time.time_ns()
    _write(tmp_path, 0, 300, now)
    said = Said()
    index = LogIndex(tmp_path, report=said)
    index.history_ns = 7 * DAY_NS
    for _ in range(20):
        index.run_pass()
        if said.of("log_index.caught_up"):
            break
    assert said.of("log_index.caught_up") and index._caught_up_said
    index._close()
    for suffix in ("-wal", "-shm"):
        Path(str(index.path) + suffix).unlink(missing_ok=True)
    index.path.write_bytes(b"not a database at all " * 100)  # Unreadable: built again at the next connect.
    calls = []
    retain = LogIndex._retain

    def recording(self, db, deadline=None):
        calls.append(self._caught_up_said)
        return retain(self, db, deadline)
    monkeypatch.setattr(LogIndex, "_retain", recording)
    index.run_pass()
    index._close()
    assert said.of("log_index.rebuilt"), said.order()
    assert calls == [], "no retention in the pass that built the index again"


def test_a_large_debt_at_caught_up_never_holds_a_pass(tmp_path, monkeypatch):
    """F6: at caught_up the rest owed is made large (90 s); rows written meanwhile (two batches) are read within the
    usual pass interval, status stays complete, and no housekeeping step comes while the debt is being paid."""
    now = time.time_ns()
    _write(tmp_path, 0, 300, now)
    seen = {}

    def hearing(event_type, details):
        if event_type == "log_index.caught_up":
            seen["index"]._backfill_busy += 30.0  # 3 x 30 s owed.
            seen["caught"] = True
    work = LogIndex._work

    def working(self, seconds, *args, **kwargs):
        if self._caught_up_said and "first_step" not in seen:
            seen["first_step"] = True
        return work(self, seconds, *args, **kwargs)
    monkeypatch.setattr(LogIndex, "_work", working)
    said = Said(hearing)
    index = seen["index"] = _start(tmp_path, said)
    assert _until(lambda: "caught" in seen), said.order()
    complete = []

    def indexed(count):
        def look_now():
            complete.append(index.status()["complete"])
            look = sqlite3.connect(f"file:{index.path.as_posix()}?mode=ro", uri=True)
            try:
                return look.execute("SELECT COUNT(*) FROM rows").fetchone()[0] == count
            finally:
                look.close()
        return look_now
    try:
        # Two batches: the first may be read before a held payment; the second comes while the debt is being paid.
        for batch, count in ((300, 350), (350, 400)):
            _write(tmp_path, batch, 50, now)
            index.wake()
            assert _until(indexed(count), li.PASS_SECONDS + 2 * li.BACKFILL_MAX_REST_SECONDS + 3), ("read", count)
        assert all(complete), "status stayed complete"
        assert "first_step" not in seen, "no housekeeping step while the debt is paid"
        # w5: the 90 s made owed above is capped, so a slow read never leaves a minute of rest to pay.
        assert index._rest_owed() <= li.BACKFILL_MAX_REST_DEBT_SECONDS
    finally:
        index.stop()
