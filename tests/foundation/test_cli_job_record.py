"""Source291: a CLI job leaves one row per gap kind in the model call record, and the learned values come back:
a warning from the first job, a lower stop only after MIN_SAMPLES. Job kinds never mix with call kinds."""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from agent_rocko import model_call_record as record
from agent_rocko.model_call_record import FLOOR_SECONDS, MIN_SAMPLES, START_STOP_SECONDS, CallRecord


@pytest.fixture
def kept(tmp_path, monkeypatch):
    value = CallRecord(tmp_path / "model-call-record.sqlite3")
    monkeypatch.setattr(record, "_record", value)
    return value


def _job(model_gap: float, *, ok=True, stopped_by=None, code=None):
    return SimpleNamespace(ok=ok, stopped_by=stopped_by, code=code, watch={
        "seconds": 90.0, "longest_model_gap_s": model_gap, "longest_tool_run_s": 3.5, "longest_quiet_s": 0.0})


def _note(outcome, model="configured-default"):
    record.note_job(route="grok", transport="grok_cli", model=model, effort="", outcome=outcome)


def test_a_job_leaves_a_row_per_gap_it_had_and_a_quiet_stop_is_censored(kept):
    _note(_job(28.0))
    _note(_job(300.0, ok=False, stopped_by="no_progress", code="timeout"))
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        rows = db.execute("SELECT kind, outcome, censored, longest_gap_s, input_bucket FROM call ORDER BY id").fetchall()
    assert rows == [("job_model_gap", "completed", 0, 28.0, "job"), ("job_tool_gap", "completed", 0, 3.5, "job"),
                    ("job_model_gap", "stopped:no_progress", 1, 300.0, "job"),
                    ("job_tool_gap", "stopped:no_progress", 0, 3.5, "job")]


def test_the_warning_comes_from_the_first_job_and_the_stop_only_from_enough_jobs(kept):
    assert record.learned_job_gap(route="grok", model=None) == (None, None)
    _note(_job(40.0))
    assert kept.flush()
    stop, warning = record.learned_job_gap(route="grok", model=None)
    assert stop is None and warning == 50.0
    for _ in range(MIN_SAMPLES):
        _note(_job(40.0))
    assert kept.flush()
    stop, warning = record.learned_job_gap(route="grok", model=None)
    assert FLOOR_SECONDS <= stop < START_STOP_SECONDS and warning == 50.0
    # Another model on the same route learns nothing from these.
    assert record.learned_job_gap(route="grok", model="grok-other") == (None, None)


def test_a_tiny_gap_warns_no_earlier_than_the_floor_and_nothing_is_kept_without_a_record(kept, monkeypatch):
    _note(_job(2.0))
    assert kept.flush()
    assert record.learned_job_gap(route="grok", model=None)[1] == FLOOR_SECONDS
    monkeypatch.setattr(record, "_record", None)
    _note(_job(2.0))  # No record handed over: nothing written, nothing raised.
    assert record.learned_job_gap(route="grok", model=None) == (None, None)
