"""Source281 (A, shadow): every model call leaves a row; the learned stop is computed, never enforced, and never
slows a call. Real child processes and a real HTTP server carry the calls."""
import sqlite3
import time
from dataclasses import replace

import pytest

from agent_rocko import model_call_record as record
from agent_rocko.model_call_record import (
    FLOOR_SECONDS, MIN_SAMPLES, START_STOP_SECONDS, CallRecord, learned_stop, would_have_stopped,
)
from agent_rocko.model_call_watch import WatchLimits
from agent_rocko.model_provider import ModelProviderError, OpenAICompatibleModelAdapter

from .test_model_call_watch import DONE, FINISH, THOUGHT, WHOLE, WORD, _hosted, grok, say
from .test_model_provider import RunningServer, _request, _route
from .test_native_cli_provider import _request as _cli_request


@pytest.fixture(autouse=True)
def _calls_sent_as_asked(monkeypatch):
    """Source306: these tests pin the wire of a call sent as asked, as on a route that doesn't stream. Calls sent
    streaming on the wire are tested in test_hosted_calls_stream.py."""
    monkeypatch.setattr("agent_rocko.model_request_context.streams", lambda route: False)


@pytest.fixture
def kept(tmp_path, monkeypatch):
    value = CallRecord(tmp_path / "model-call-record.sqlite3")
    monkeypatch.setattr(record, "_record", value)
    return value


def rows(value):
    assert value.flush()
    with sqlite3.connect(value.path) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM call ORDER BY id")]


def test_a_real_grok_worker_call_leaves_one_row(tmp_path, monkeypatch, kept):
    body = say("thought") + "time.sleep(0.2)\n" + say("text", "done") + FINISH
    value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(30, 5, 200))
    assert value.execute(_cli_request(stream=False)).content == "done"
    row, = rows(kept)
    assert (row["transport"], row["kind"], row["role"], row["armed"], row["outcome"]) == (
        "grok", "grok_text", "worker", 1, "completed")
    assert row["effort"] == "medium" and row["input_bucket"] == "under_16k" and row["censored"] == 0  # Source314a
    assert row["first_text_s"] >= row["first_event_s"] >= 0 and row["first_event_missing"] == 0
    assert row["shadow_stop_s"] == START_STOP_SECONDS and row["shadow_basis"] == "start"
    assert row["would_have_stopped"] == 0


def test_a_real_thinking_stop_is_kept_as_a_censored_row(tmp_path, monkeypatch, kept):
    body = (say("thought") + "time.sleep(0.2)\n") * 5 + say("text", "done") + FINISH
    value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(30, 5, 0.4))
    with pytest.raises(ModelProviderError):
        value.execute(_cli_request(stream=False))
    row, = rows(kept)
    assert row["outcome"] == "stopped:thinking_too_long" and row["censored"] == 1 and row["first_text_s"] is None


def test_hosted_calls_say_whether_anything_watched_them(monkeypatch, kept):
    with RunningServer(_hosted((THOUGHT, WORD, DONE))) as server:
        OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(_request())
    with RunningServer(_hosted((WHOLE,), stream=False)) as server:
        OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(replace(_request(), stream=False))
    streamed, whole = rows(kept)
    assert (streamed["kind"], streamed["role"], streamed["effort"]) == ("http_delta", "interactive", "provider-default")
    assert streamed["first_text_s"] is not None
    # No watch: total seconds only, never read as a fast first text, and it never feeds a stop.
    assert (whole["kind"], whole["first_text_s"], whole["first_event_missing"]) == ("unwatched", None, 1)


def test_a_held_write_lock_never_slows_a_call(tmp_path, monkeypatch, kept):
    kept._connect()
    blocker = sqlite3.connect(kept.path, isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        body = say("text", "done") + FINISH
        value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(30, 5, 200))
        for _ in range(3):  # Real calls finish while every write of theirs is refused.
            assert value.execute(_cli_request(stream=False)).content == "done"
        handed = time.monotonic()
        for _ in range(20):
            record.note(watch=None, route="r", transport="grok", model="m", effort="e", kind="grok_text",
                        request=_cli_request(stream=False), started_at=time.time(), error=None)
        assert time.monotonic() - handed < 0.1  # Twenty hand-overs while the file is locked.
        assert kept.flush(10)
    finally:
        blocker.execute("ROLLBACK")
        blocker.close()
    assert kept.failed == 23 and kept.written == 0  # Each locked write failed after its short wait, and was counted.


def test_a_full_queue_drops_and_counts(tmp_path, monkeypatch):
    value = CallRecord(tmp_path / "full.sqlite3")
    value._thread = object()  # A writer that never drains.
    assert all(value.submit({}) for _ in range(record.QUEUE_ROWS))
    started = time.monotonic()
    assert value.submit({}) is False and value.dropped == 1
    assert time.monotonic() - started < 0.05  # A full queue drops at once; it never waits for room.


def test_a_learned_stop_only_ever_lowers_and_needs_enough_calls():
    assert learned_stop([(1.0, False)] * (MIN_SAMPLES - 1)) is None
    assert learned_stop([(1.0, False)] * MIN_SAMPLES) == FLOOR_SECONDS
    assert learned_stop([(500.0, False)] * 150) == START_STOP_SECONDS
    assert learned_stop([(20.0, False)] * 98 + [(40.0, False)]) == 80.0  # median × 4 beats largest × 1.25
    many = [(float(n % 100), False) for n in range(200)]
    assert learned_stop(many) == pytest.approx(99 * 1.25)
    # More than 2% of the samples were stopped: the stop is too tight to learn from.
    assert learned_stop([(10.0, False)] * 96 + [(0.4, True)] * 4) == START_STOP_SECONDS


def test_would_have_stopped_applies_the_watch_rule():
    base = {"armed": True, "first_text_s": 50.0, "seconds": 60.0}
    assert would_have_stopped(base, 40.0) and not would_have_stopped(base, 55.0)
    assert not would_have_stopped(dict(base, armed=False), 40.0)
    assert would_have_stopped(dict(base, first_text_s=None), 60.0)
    assert not would_have_stopped(dict(base, first_text_s=None, seconds=10.0), 30.0)  # It ended first.


def _row(**changes):
    return {"recorded_at_ns": 1, "route": "grok", "transport": "grok", "model": "m", "effort": "high",
            "role": "worker", "kind": "grok_text", "armed": True, "input_bucket": "under_16k", "outcome": "completed",
            "censored": False, "seconds": 12.0, "first_event_s": 1.0, "first_text_s": 10.0,
            "first_text_after_event_s": 9.0, "first_event_missing": False, "longest_gap_s": 2.0, **changes}


def test_the_stop_falls_back_from_the_key_to_the_route_and_model_and_kinds_never_mix(tmp_path):
    value = CallRecord(tmp_path / "chain.sqlite3")
    for _ in range(MIN_SAMPLES):
        value._write(_row(effort="low", first_text_s=5.0))
        value._write(_row(kind="claude_block", first_text_s=150.0))
        value._write(_row(kind="unwatched", first_text_s=None, first_event_s=None))
    value._write(_row(effort="high", role="interactive"))
    db = value._connect()
    assert value.shadow_stop(db, _row(effort="low")) == (FLOOR_SECONDS, "key")
    assert value.shadow_stop(db, _row(effort="medium")) == (FLOOR_SECONDS, "role")  # Same route, model, role, kind.
    assert value.shadow_stop(db, _row(effort="x", role="interactive")) == (FLOOR_SECONDS, "model")
    assert value.shadow_stop(db, _row(kind="claude_block"))[0] == START_STOP_SECONDS  # 150 × 1.25 capped at 200.
    assert value.shadow_stop(db, _row(kind="codex_agent_message")) == (START_STOP_SECONDS, "start")
    assert value.shadow_stop(db, _row(kind="unwatched")) == (START_STOP_SECONDS, "start")


def test_rows_stay_within_their_bounds(tmp_path, monkeypatch):
    monkeypatch.setattr(record, "MAX_ROWS_PER_KEY", 3)
    value = CallRecord(tmp_path / "bound.sqlite3")
    for n in range(10):  # One key alone: its newest 3 stay.
        value._write(_row(seconds=float(n)))
    db = value._connect()
    assert [s for (s,) in db.execute("SELECT seconds FROM call ORDER BY id")] == [7.0, 8.0, 9.0]
    monkeypatch.setattr(record, "MAX_ROWS_PER_KEY", 100)
    monkeypatch.setattr(record, "MAX_ROWS", 5)
    for n in range(10):  # Many keys: the newest 5 in all stay.
        value._write(_row(effort=f"e{n}", seconds=float(10 + n)))
    assert [s for (s,) in db.execute("SELECT seconds FROM call ORDER BY id")] == [15.0, 16.0, 17.0, 18.0, 19.0]
    assert db.execute("PRAGMA auto_vacuum").fetchone()[0] == 2  # Incremental from creation.
    assert value.stats()["bytes"] > 0


class _Log:
    def __init__(self):
        self.rows = []

    def emit(self, **row):
        self.rows.append(row)


def test_trouble_is_logged_first_and_then_every_hundredth(tmp_path, monkeypatch):
    log = _Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    (tmp_path / "blocked").mkdir()
    value = CallRecord(tmp_path / "blocked")  # A folder where the file should be: every write fails.
    for _ in range(150):
        value.submit(_row())
    assert value.flush(30) and value.failed == 150
    rows = [row for row in log.rows if row["event_type"] == "model_call.record_trouble"]
    assert [row["details"]["failed"] for row in rows] == [1, 101]
    assert rows[0]["details"]["last_error"] == "ValueError" and rows[0]["durable"] is False


def test_a_record_that_cannot_open_never_fails_a_call(tmp_path, monkeypatch):
    (tmp_path / "blocked").mkdir()
    monkeypatch.setattr(record, "_record", CallRecord(tmp_path / "blocked"))  # A folder where the file should be.
    with RunningServer(_hosted((THOUGHT, WORD, DONE))) as server:
        assert OpenAICompatibleModelAdapter(_route(server), api_key="k").execute(_request()).content == "hi"
    assert record._record.flush() and record._record.failed == 1


def test_censored_job_gap_uses_gap_duration_not_total_job_elapsed(tmp_path, monkeypatch):
    from types import SimpleNamespace

    value = CallRecord(tmp_path / "job_gaps.sqlite3")
    monkeypatch.setattr(record, "_record", value)
    for _ in range(49):
        record.note_job(
            route="codex",
            transport="cli",
            model="m",
            effort="high",
            outcome=SimpleNamespace(
                ok=True,
                stopped_by=None,
                code=None,
                watch={"seconds": 200.0, "longest_no_new_s": 100.0},
            ),
        )
    record.note_job(
        route="codex",
        transport="cli",
        model="m",
        effort="high",
        outcome=SimpleNamespace(
            ok=False,
            stopped_by="nothing_new",
            code="stopped",
            watch={"seconds": 2900.0, "longest_no_new_s": 400.0},
        ),
    )
    assert value.flush(10.0)
    assert record.learned_job_window(route="codex", model="m", floor=60.0, start=3600.0) == (500.0, "learned")
