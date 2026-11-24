"""lf7: log_index.trimmed said as often as the work needs. A pass that removes nothing says nothing; passes that remove
rows are summed into one row at most every REPORT_SECONDS (the index's own cadence for its failures row), and what is
left is said once when the thread stops. What is removed, and when, is unchanged. Real log files, a real index; the
index's own clock moves so rows indexed while fresh age out (a row already too old is never indexed at all)."""
from __future__ import annotations

import json
import sqlite3
import time

import pytest

from agent_rocko import log_index as li
from agent_rocko.log_index import LogIndex

KEEP_NS = 2**62  # Far beyond any history (SQLite integers stop at 2**63): never ages out.


class Said:
    def __init__(self):
        self.rows = []

    def __call__(self, event_type, message, details):
        self.rows.append((event_type, details))

    def trimmed(self):
        return [details for event_type, details in self.rows if event_type == "log_index.trimmed"]


class Made:
    def __init__(self, root):
        self.root = root
        self.said = Said()
        self.now = [time.time_ns()]
        self.index = LogIndex(root, report=self.said, clock=lambda: self.now[0])
        self.index._trimmed_reported_at = time.monotonic() - li.REPORT_SECONDS  # Nothing said in the last minute.

    def append(self, rows):
        with (self.root / "operations.jsonl").open("a", encoding="utf-8") as stream:
            for event_id, occurred_ns in rows:
                stream.write(json.dumps({"event_id": event_id, "occurred_at_ns": occurred_ns,
                                         "event_type": "row." + event_id, "correlation": {}, "message": "m"}) + "\n")

    def age_out(self, names):
        """Rows written now and indexed while fresh; then the clock passes the history days and a pass removes them."""
        at = self.now[0]
        self.append([(name, at + n) for n, name in enumerate(names)])
        self.index.run_pass()
        self.now[0] = at + len(names) + self.index.history_ns + 10**9
        self.index.run_pass()
        return at + len(names)  # The floor after the removal.

    def left(self):
        """The index's rows, read-only; None before the index file and its tables exist (a read never creates them;
        the running index may be making them right now)."""
        try:
            db = sqlite3.connect(f"file:{self.index.path.as_posix()}?mode=ro", uri=True)
        except sqlite3.Error:
            return None
        try:
            return sorted(row[0] for row in db.execute("SELECT event_type FROM rows"))
        except sqlite3.Error:
            return None
        finally:
            db.close()


@pytest.fixture
def made(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    return Made(root)


def test_a_pass_that_removes_nothing_says_nothing(made):
    made.append([("fresh-1", made.now[0]), ("fresh-2", made.now[0] + 1)])
    for _ in range(3):
        made.index.run_pass()
        made.index._report_trimmed()
    made.index._report_trimmed(final=True)
    assert made.said.trimmed() == []
    assert made.left() == ["row.fresh-1", "row.fresh-2"]


def test_removing_passes_are_summed_into_one_row_and_the_rest_is_said_at_stop(made):
    made.append([("keep", KEEP_NS)])
    floor = made.age_out(["old-1", "old-2"])
    made.index._report_trimmed()  # The first removal is said at once (nothing said in the last REPORT_SECONDS).
    first = made.said.trimmed()
    assert [(row["older_than_history"], row["over_cap"], row["passes"]) for row in first] == [(2, 0, 1)]
    assert first[0]["floors_ns"]["main"] == floor
    for n in range(3):  # Three more removing passes inside the same minute: removed as before, not said yet.
        floor = made.age_out([f"later-{n}"])
        made.index._report_trimmed()
    assert len(made.said.trimmed()) == 1
    assert made.left() == ["row.keep"], "retention removed the same rows, at the same passes, as before"
    made.index._report_trimmed(final=True)
    rest = made.said.trimmed()[1:]
    assert [(row["older_than_history"], row["over_cap"], row["passes"]) for row in rest] == [(3, 0, 3)]
    assert rest[0]["floors_ns"]["main"] == floor


def test_after_report_seconds_the_summed_row_is_said_without_waiting_for_stop(made, monkeypatch):
    made.age_out(["old-1"])
    made.index._report_trimmed()
    made.age_out(["old-2"])
    made.index._report_trimmed()
    assert len(made.said.trimmed()) == 1
    monkeypatch.setattr(li, "REPORT_SECONDS", 0.0)  # The minute has passed.
    made.index._report_trimmed()
    assert [row["older_than_history"] for row in made.said.trimmed()] == [1, 1]


def _until(condition, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)
    return condition()


def test_the_running_index_says_what_is_left_once_as_it_stops(made):
    index = made.index
    at = made.now[0]
    made.append([("old-1", at)])
    index.start()
    assert _until(lambda: made.left() == ["row.old-1"])
    made.now[0] = at + index.history_ns + 10**9
    index.wake()
    assert _until(lambda: made.said.trimmed() != [])  # The first removal is said at once.
    assert [row["older_than_history"] for row in made.said.trimmed()] == [1]
    at = made.now[0]
    made.append([("old-2", at)])
    index.wake()
    assert _until(lambda: made.left() == ["row.old-2"])
    made.now[0] = at + index.history_ns + 10**9
    index.wake()
    assert _until(lambda: index._trimmed["passes"] == 1)  # Removed inside the minute: not said yet.
    assert len(made.said.trimmed()) == 1
    assert index.stop(timeout=10)
    assert [row["older_than_history"] for row in made.said.trimmed()] == [1, 1]
