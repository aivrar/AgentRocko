"""Hosted and CLI watch limits learned per route from the route's own calls (model_call_record.watch_samples,
watch_limit; model_call_watch.learned_limits). They may only rise above the fixed numbers, never past the call's own
deadline: from RAISE_MIN_SAMPLES healthy calls, or probing one step after a stop of the same clock; a lower value is
only recorded (from MIN_SAMPLES); too few calls, an unknown route or no record: the fixed numbers exactly."""
import sqlite3
import time
from dataclasses import replace

import pytest

from agent_rocko import model_call_record as record
from agent_rocko.model_call_record import (
    MIN_SAMPLES, RAISE_MIN_SAMPLES, WATCH_SAMPLE_DAYS, CallRecord, watch_limit, watch_samples,
)
from agent_rocko.model_call_watch import HOSTED_LIMITS, CallWatch, HardEndGrace, WatchLimits, learned_limits, streaming
from agent_rocko.model_provider import ModelMessage, ModelProviderError, OpenAICompatibleModelAdapter

from .test_model_call_watch import DONE, FINISH, WORD, Log, _hosted, grok, say
from .test_model_provider import RunningServer, _request, _route
from .test_native_cli_provider import _request as _cli_request

KEY = {"route": "hosted.test", "route_key": "model-route:endpoint/test", "model": "qualified-model", "kind": "http_delta", "effort": "provider-default",
       "role": "interactive", "bucket": "under_16k"}
DAY_NS = 86_400 * 10 ** 9


def _row(**changes):
    row = {"recorded_at_ns": time.time_ns(), "route": KEY["route"], "route_key": KEY["route_key"],
           "transport": "http", "model": KEY["model"],
           "effort": KEY["effort"], "role": KEY["role"], "kind": KEY["kind"], "armed": False,
           "input_bucket": KEY["bucket"], "outcome": "completed", "censored": False, "seconds": 12.0,
           "first_event_s": 1.0, "first_text_s": 1.5, "first_text_after_event_s": 0.5, "first_event_missing": False,
           "longest_gap_s": 0.5}
    row.update(changes)
    return row


def _stop(clock_limit, reason="no_start", **changes):
    """A call the watch cut at `clock_limit` on one clock, as note() writes it."""
    return _row(outcome=f"stopped:{reason}", first_event_s=None if reason == "no_start" else 1.0,
                first_text_s=None, first_event_missing=reason == "no_start", stop_limit_s=clock_limit,
                seconds=clock_limit, **changes)


@pytest.fixture
def kept(tmp_path, monkeypatch):
    value = CallRecord(tmp_path / "model-call-record.sqlite3")
    monkeypatch.setattr(record, "_record", value)
    return value


def _fill(value, count, **changes):
    for _ in range(count):
        value._write(_row(**changes))


def _limits(base=HOSTED_LIMITS, *, deadline=120.0, request=None, **key):
    return learned_limits(base, deadline=deadline, route=key.get("route", KEY["route"]), model=KEY["model"],
                          kind="http_delta", effort=key.get("effort", KEY["effort"]), request=request or _request(),
                          route_key=key.get("route_key", KEY["route_key"]))


def _adapter(server, ref=KEY["route_key"], provider_id="hosted.test"):
    """A pooled endpoint: the pool names each adapter by its route_ref."""
    adapter = OpenAICompatibleModelAdapter(_route(server, provider_id=provider_id, privacy="remote_allowed"),
                                           api_key="k", timeout_seconds=5)
    adapter.route_ref = ref
    return adapter


# The rule.

def test_too_few_samples_keep_the_fixed_number():
    assert watch_limit([25.0] * (RAISE_MIN_SAMPLES - 1), fixed=30.0, ceiling=120.0) == (30.0, "fixed", None)
    assert watch_limit([], fixed=30.0, ceiling=120.0) == (30.0, "fixed", None)


def test_slow_healthy_history_raises_the_limit_up_to_the_ceiling_only():
    # Under 100 samples: max(largest x 1.25, median x 4), the stops' own rule.
    assert watch_limit([10.0] * RAISE_MIN_SAMPLES, fixed=30.0, ceiling=120.0) == (40.0, "learned", None)
    assert watch_limit([50.0] * RAISE_MIN_SAMPLES, fixed=30.0, ceiling=120.0) == (120.0, "learned", None)
    # A deadline at or under the fixed number leaves nothing to raise.
    assert watch_limit([50.0] * RAISE_MIN_SAMPLES, fixed=30.0, ceiling=20.0) == (30.0, "fixed", None)


def test_under_a_hundred_samples_the_slowest_healthy_call_is_covered():
    # The stops' rule: below 100 samples the largest x 1.25 counts, so one slow healthy call among eight sets it.
    assert watch_limit([1.0] * 7 + [40.0], fixed=30.0, ceiling=120.0) == (50.0, "learned", None)


def test_below_the_minimum_a_call_that_completed_past_the_fixed_number_is_covered():
    # It could only complete under probing: it is the evidence. The slowest such call x 1.25, capped.
    assert watch_limit([45.0], fixed=30.0, ceiling=120.0) == (56.2, "observed", None)
    assert watch_limit([1.0] * 6 + [40.0], fixed=30.0, ceiling=120.0) == (50.0, "observed", None)
    assert watch_limit([200.0], fixed=30.0, ceiling=120.0) == (120.0, "observed", None)
    assert watch_limit([20.0] * 3, fixed=30.0, ceiling=120.0) == (30.0, "fixed", None)  # None above: as before.


def test_a_lower_learned_value_is_only_the_shadow_and_needs_the_stop_bar():
    assert watch_limit([1.0] * MIN_SAMPLES, fixed=30.0, ceiling=120.0) == (30.0, "fixed", 4.0)
    assert watch_limit([1.0] * RAISE_MIN_SAMPLES, fixed=30.0, ceiling=120.0) == (30.0, "fixed", None)


def test_probing_doubles_the_limit_that_cut_never_past_the_ceiling():
    assert watch_limit([], fixed=30.0, ceiling=120.0, probe_after=30.0) == (60.0, "probing", None)
    assert watch_limit([], fixed=30.0, ceiling=120.0, probe_after=60.0) == (120.0, "probing", None)
    assert watch_limit([], fixed=30.0, ceiling=120.0, probe_after=120.0) == (120.0, "probing", None)
    assert watch_limit([], fixed=30.0, ceiling=30.0, probe_after=30.0) == (30.0, "fixed", None)


# The reader.

def test_no_record_gives_nothing_and_the_fixed_limits_exactly(monkeypatch):
    monkeypatch.setattr(record, "_record", None)
    assert watch_samples(**KEY) is None
    limits, basis = _limits()
    assert limits == HOSTED_LIMITS and basis == {"first_event_basis": "fixed", "quiet_basis": "fixed", "samples": 0}


def test_failed_calls_teach_nothing(kept):
    _fill(kept, RAISE_MIN_SAMPLES - 1, first_event_s=20.0)
    _fill(kept, 10, outcome="failed:timeout", first_event_s=100.0, longest_gap_s=100.0)
    _fill(kept, 10, outcome="failed:http_status", first_event_s=None, first_event_missing=True)
    seen = watch_samples(**KEY)
    assert seen["first_event"] == [20.0] * (RAISE_MIN_SAMPLES - 1)  # Still one short.
    assert seen["probe"] == {"first_event": None, "quiet": None}  # A failure is no watch stop.
    limits, basis = _limits()
    assert limits == HOSTED_LIMITS and basis["samples"] == RAISE_MIN_SAMPLES - 1


def test_quiet_counts_the_wait_before_the_first_event(kept):
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=50.0, longest_gap_s=2.0)
    seen = watch_samples(**KEY)
    assert seen["first_event"] == seen["quiet"] == [50.0] * RAISE_MIN_SAMPLES
    limits, basis = _limits(deadline=600.0)
    assert (limits.first_event, limits.quiet, limits.thinking) == (200.0, 200.0, HOSTED_LIMITS.thinking)
    assert basis == {"first_event_basis": "learned", "quiet_basis": "learned", "samples": RAISE_MIN_SAMPLES,
                     "samples_needed": RAISE_MIN_SAMPLES, "ceiling": 600.0}


def test_old_samples_age_out(kept):
    old = time.time_ns() - (WATCH_SAMPLE_DAYS + 1) * DAY_NS
    _fill(kept, MIN_SAMPLES, first_event_s=50.0, recorded_at_ns=old)
    assert watch_samples(**KEY)["first_event"] == []
    _fill(kept, 2, first_event_s=50.0)
    assert len(watch_samples(**KEY)["first_event"]) == 2


@pytest.mark.parametrize("other", [{"route_key": "model-route:endpoint/other"}, {"effort": "high"}, {"input_bucket": "over_64k"}, {"role": "worker"},
                                   {"model": "other-model"}, {"route": "hosted.other"}, {"kind": "grok_text"}])
def test_separate_keys_do_not_mix(kept, other):
    _fill(kept, MIN_SAMPLES, first_event_s=50.0, **other)
    kept._write(_stop(30.0, **other))
    assert watch_samples(**KEY) == {"first_event": [], "quiet": [], "probe": {"first_event": None, "quiet": None}}


def test_a_long_prompt_is_its_own_key(kept):
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=50.0, input_bucket="over_64k")
    raised, _ = _limits(request=replace(_request(), messages=(ModelMessage("user", "x" * 200_000),)))
    short, _ = _limits()
    assert raised.first_event == 120.0 and short == HOSTED_LIMITS


def test_an_unreadable_record_keeps_the_fixed_limits(kept):
    kept._connect()
    kept._db.close()
    kept._db = None
    kept.path.write_bytes(b"not a database" * 100)
    assert watch_samples(**KEY) is None


# Probing: a route slower than its fixed limit is cut every time and never completes, so it never teaches.

def test_a_route_slower_than_its_limit_probes_completes_and_then_learns(kept):
    # First event normally 45 s; fixed 30 s; route timeout 120 s.
    assert _limits()[0].first_event == 30.0
    kept._write(_stop(30.0))  # Cut at 30.
    limits, basis = _limits()
    assert limits.first_event == 60.0 and limits.quiet == HOSTED_LIMITS.quiet
    assert (basis["first_event_basis"], basis["first_event_probe_step"], basis["first_event_probe_after"]) == (
        "probing", 1, 30.0)
    kept._write(_row(first_event_s=45.0, longest_gap_s=1.0))  # Allowed 60, it completes: probing ends.
    for completed in range(1, RAISE_MIN_SAMPLES):  # Every following call: at least 56 s, no other cut.
        limits, basis = _limits()
        assert limits.first_event >= 56.0 and basis["first_event_basis"] == "observed"
        assert basis["samples"] == completed
        kept._write(_row(first_event_s=45.0, longest_gap_s=1.0))
    limits, basis = _limits()  # From the minimum: max(45 x 1.25, 45 x 4) = 180, capped at the route's 120.
    assert limits.first_event == 120.0 and basis["first_event_basis"] == "learned"


def test_a_dead_route_steps_to_its_own_timeout_and_stays(kept):
    seen = []
    for _ in range(4):
        limit = _limits()[0].first_event
        seen.append(limit)
        kept._write(_stop(limit))
    assert seen == [30.0, 60.0, 120.0, 120.0]
    limits, basis = _limits()
    assert limits.first_event == 120.0 and basis["first_event_probe_step"] == 4


def test_other_failures_between_stops_neither_end_nor_count(kept):
    kept._write(_stop(30.0))
    kept._write(_row(outcome="failed:rate_limit", first_event_s=None))
    kept._write(_stop(60.0))
    _, basis = _limits()
    assert (basis["first_event_probe_step"], basis["first_event_probe_after"]) == (2, 60.0)


def test_a_stop_on_another_key_or_an_old_stop_does_not_probe(kept):
    kept._write(_stop(30.0, effort="high"))
    kept._write(_stop(30.0, recorded_at_ns=time.time_ns() - (WATCH_SAMPLE_DAYS + 1) * DAY_NS))
    assert _limits()[0] == HOSTED_LIMITS
    assert _limits(effort="high")[0].first_event == 60.0


def test_a_stop_without_its_limit_starts_nothing(kept):
    kept._write(_row(outcome="stopped:no_start", first_event_s=None, first_event_missing=True))  # A row from before.
    assert _limits()[0] == HOSTED_LIMITS


def test_the_quiet_clock_probes_on_its_own(kept):
    kept._write(_stop(120.0, reason="gone_quiet"))
    limits, basis = _limits(deadline=600.0)
    assert (limits.first_event, limits.quiet) == (30.0, 240.0)
    assert (basis["first_event_basis"], basis["quiet_basis"], basis["quiet_probe_step"]) == ("fixed", "probing", 1)
    assert _limits()[0] == HOSTED_LIMITS  # At the default 120 s timeout there is no room above 120 s.


def test_a_record_made_before_the_stop_limit_column_is_read_and_then_given_it(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA auto_vacuum=INCREMENTAL")
        for statement in record._SCHEMA + record._STEP_SCHEMA:
            db.execute(statement.replace(",\n        stop_limit_s REAL, route_key TEXT)", ")"))
        db.execute(f"PRAGMA user_version={record.SCHEMA_VERSION}")
    old = CallRecord(path)
    monkeypatch.setattr(record, "_record", old)
    assert watch_samples(**KEY) == {"first_event": [], "quiet": [], "probe": {"first_event": None, "quiet": None}}
    old._write(_stop(30.0))  # The writer adds the column; the version stays, so an older AR still writes.
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == record.SCHEMA_VERSION
        assert db.execute("SELECT stop_limit_s FROM call").fetchall() == [(30.0,)]
    assert watch_samples(**KEY)["probe"]["first_event"] == (1, 30.0)


# Progress judged by others keeps the fixed quiet window.

def test_a_raised_quiet_limit_never_lengthens_a_budget_or_a_hard_end():
    now = [100.0]
    watch = CallWatch(WatchLimits(30, 300, 200), clock=lambda: now[0])
    watch.progress_quiet = 120.0
    watch.writing()
    now[0] += 150.0
    assert not streaming(watch)
    grace = HardEndGrace()
    grace.attach_watch(watch)
    assert not grace.holds()


# The provider.

@pytest.fixture
def streamed_as_asked(monkeypatch):
    monkeypatch.setattr("agent_rocko.model_request_context.streams", lambda route: False)
    monkeypatch.setattr("agent_rocko.model_call_watch.HOSTED_LIMITS", WatchLimits(0.3, 0.3, 200))


def test_a_slow_start_survives_on_a_route_with_slow_healthy_history(kept, monkeypatch, streamed_as_asked):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=1.0, longest_gap_s=0.1)  # Learned: max(1.25, 1.0 x 4) = 4 s.
    with RunningServer(_hosted((WORD, DONE), delay=0.8)) as server:
        result = _adapter(server).execute(_request())
    assert result.content == "hi"
    watched, = [row for row in log.rows if row["event_type"] == "model_call.watched"]
    assert watched["details"]["watch_limits"] == {
        "first_event": 4.0, "quiet": 4.0, "first_event_basis": "learned", "quiet_basis": "learned",
        "samples": RAISE_MIN_SAMPLES, "samples_needed": RAISE_MIN_SAMPLES, "ceiling": 5.0}


def test_the_ceiling_is_the_calls_own_deadline(kept):
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=1.0, longest_gap_s=0.1)
    limits, basis = _limits(WatchLimits(0.3, 0.3, 200), deadline=2.0)
    assert (limits.first_event, limits.quiet, basis["ceiling"]) == (2.0, 2.0, 2.0)


def test_an_unknown_route_is_cut_at_the_fixed_limit_as_before(kept, monkeypatch, streamed_as_asked):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=1.0, longest_gap_s=0.1)  # Another route's history.
    started = time.monotonic()
    with RunningServer(_hosted((WORD, DONE), delay=2.0)) as server:
        with pytest.raises(ModelProviderError) as stopped:
            _adapter(server, "model-route:endpoint/unknown", "hosted.unknown").execute(_request())
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == "no_start"
    assert time.monotonic() - started < 1.5
    assert str(stopped.value) == "The model sent nothing in 0 seconds"  # The fixed limit's words, unchanged.
    watched, = [row for row in log.rows if row["event_type"] == "model_call.watched"]
    assert watched["details"]["watch_limits"] == {
        "first_event": 0.3, "quiet": 0.3, "first_event_basis": "fixed", "quiet_basis": "fixed", "samples": 0,
        "samples_needed": RAISE_MIN_SAMPLES, "ceiling": 5.0}


def test_a_learned_stop_says_it_was_learned(kept, streamed_as_asked):
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=0.15, longest_gap_s=0.1)  # Learned: 0.6 s.
    with RunningServer(_hosted((WORD, DONE), delay=2.0)) as server:
        with pytest.raises(ModelProviderError) as stopped:
            _adapter(server).execute(_request())
    assert stopped.value.watch_reason == "no_start"
    assert str(stopped.value).endswith(f"(this route's limit, learned from {RAISE_MIN_SAMPLES} of its calls)")


def test_a_real_route_slower_than_its_limit_is_cut_once_then_completes(kept, monkeypatch, streamed_as_asked):
    log = Log()
    monkeypatch.setattr("agent_rocko.model_call_watch._log", log)
    with RunningServer(_hosted((WORD, DONE), delay=0.45)) as server:
        adapter = _adapter(server)
        with pytest.raises(ModelProviderError) as stopped:
            adapter.execute(_request())
        assert kept.flush()
        assert adapter.execute(_request()).content == "hi"  # Allowed 0.6 s.
    # Retries and route cooling see the same stop as before: a timeout the watch ended at no_start.
    assert stopped.value.code == "timeout" and stopped.value.watch_reason == "no_start"
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        rows = db.execute("SELECT outcome, stop_limit_s FROM call ORDER BY id").fetchall()
    assert rows == [("stopped:no_start", 0.3), ("completed", None)]
    first, second = [row["details"]["watch_limits"] for row in log.rows if row["event_type"] == "model_call.watched"]
    assert first["first_event_basis"] == "fixed"
    assert (second["first_event"], second["first_event_basis"], second["first_event_probe_step"],
            second["first_event_probe_after"]) == (0.6, "probing", 1, 0.3)


def test_a_retry_sent_straight_after_a_stop_sees_it_before_it_is_written(kept, monkeypatch, streamed_as_asked):
    monkeypatch.setattr(kept, "_ensure_thread", lambda: None)  # The writer never runs: every row stays handed over.
    with RunningServer(_hosted((WORD, DONE), delay=0.45)) as server:
        adapter = _adapter(server)
        with pytest.raises(ModelProviderError) as stopped:
            adapter.execute(_request())
        assert adapter.execute(_request()).content == "hi"  # At once: the stop is seen, 0.6 s allowed.
        assert adapter.execute(_request()).content == "hi"  # The completed call covers the next (about 0.56 s).
    assert stopped.value.watch_reason == "no_start"
    assert [row["outcome"] for row in kept.pending()] == ["stopped:no_start", "completed", "completed"]
    assert not kept.path.exists()


def test_a_written_row_leaves_the_handed_over_rows(kept):
    kept.submit(_stop(30.0))
    assert kept.flush() and kept.pending() == []
    assert watch_samples(**KEY)["probe"]["first_event"] == (1, 30.0)  # Read once, from the file.


def test_a_cli_route_with_slow_healthy_history_lets_a_slow_start_through(tmp_path, monkeypatch, kept):
    body = say("text", "done") + FINISH
    value = grok(tmp_path, monkeypatch, body, limits=WatchLimits(0.3, 100, 200))
    assert value.execute(_cli_request(stream=True), on_stream_event=lambda _: None).content == "done"
    assert kept.flush()
    with sqlite3.connect(kept.path) as db:
        db.row_factory = sqlite3.Row
        seen = dict(db.execute("SELECT * FROM call ORDER BY id DESC LIMIT 1").fetchone())
    _fill(kept, RAISE_MIN_SAMPLES, **{name: seen[name] for name in (
        "route", "route_key", "transport", "model", "effort", "role", "kind", "input_bucket")}, first_event_s=1.0)
    slow = grok(tmp_path, monkeypatch, "time.sleep(0.8)\n" + body, limits=WatchLimits(0.3, 100, 200))
    assert slow.execute(_cli_request(stream=True), on_stream_event=lambda _: None).content == "done"


# Each configured route learns from its own calls.

def test_two_endpoints_of_one_provider_and_model_do_not_share(kept, streamed_as_asked):
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=1.0, longest_gap_s=0.1)  # The slow endpoint's history.
    kept._write(_stop(0.3))
    with RunningServer(_hosted((WORD, DONE), delay=2.0)) as server:
        with pytest.raises(ModelProviderError) as stopped:  # Same provider and model, another endpoint.
            _adapter(server, "model-route:endpoint/fast").execute(_request())
    assert stopped.value.watch_reason == "no_start" and str(stopped.value) == "The model sent nothing in 0 seconds"
    limits, basis = _limits(WatchLimits(0.3, 0.3, 200), deadline=5.0, route_key="model-route:endpoint/fast")
    # Its own stop only: one step from 0.3, no samples. The slow endpoint's calls and stop are not its own.
    assert (limits.first_event, basis["samples"], basis["first_event_probe_step"]) == (0.6, 0, 1)
    assert _limits(WatchLimits(0.3, 0.3, 200), deadline=5.0)[0].first_event == 4.0  # The slow one learned.


def test_rows_written_before_the_route_key_teach_nothing(kept):
    _fill(kept, MIN_SAMPLES, first_event_s=50.0, route_key=None)
    kept._write(_stop(30.0, route_key=None))
    assert _limits()[0] == HOSTED_LIMITS


def test_an_adapter_outside_the_pools_gets_its_own_key():
    def adapter(port):
        server = type("Server", (), {"server_address": ("127.0.0.1", port)})()
        return OpenAICompatibleModelAdapter(_route(server, provider_id="hosted.test", privacy="remote_allowed"),
                                            api_key="k")
    one, two = adapter(1001), adapter(1002)
    assert record.route_identity(one).startswith("unpooled:")
    assert record.route_identity(one) != record.route_identity(two)
    one.route_ref = "model-route:endpoint/a"
    assert record.route_identity(one) == "model-route:endpoint/a"


# The read on a call's path never waits on storage.

def test_a_write_holding_the_record_gives_the_fixed_numbers_within_the_bound(kept):
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=50.0)
    assert kept._commit_lock.acquire()  # As a write stalled on the disk holds it.
    try:
        started = time.monotonic()
        limits, basis = _limits()
        took = time.monotonic() - started
    finally:
        kept._commit_lock.release()
    assert limits == HOSTED_LIMITS and basis["reason"] == "record_busy" and basis["first_event_basis"] == "fixed"
    assert took < record.READ_WAIT_SECONDS + 0.2
    assert _limits()[0].first_event == 120.0  # Free again: the learned value.


def test_a_stop_not_yet_written_still_counts_while_the_record_is_busy(kept, monkeypatch):
    monkeypatch.setattr(kept, "_ensure_thread", lambda: None)
    kept.submit(_stop(30.0))
    with kept._commit_lock:
        limits, basis = _limits()
    assert limits.first_event == 60.0 and basis["reason"] == "record_busy"


def test_a_query_past_its_deadline_gives_the_fixed_numbers(kept, monkeypatch):
    _fill(kept, RAISE_MIN_SAMPLES, first_event_s=50.0)
    monkeypatch.setattr(record, "READ_DEADLINE_SECONDS", -1.0)  # Every query is already late,
    monkeypatch.setattr(record, "READ_CHECK_STEPS", 1)  # and it is seen at the first step.
    limits, basis = _limits()
    assert limits == HOSTED_LIMITS and basis["reason"] == "record_busy"
