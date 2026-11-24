"""Source261: a routing check after a restart reads only operation streams that moved."""
import sqlite3
import threading

from agent_rocko.harness_event_store import session_stream_id
from .test_routing_rebind_off_chat_path import _operation, _stale_master


def _setup(tmp_path):
    fabric, runtime, session = _stale_master(tmp_path, finished=3)
    _operation(runtime, session, "still-open", "model.execution.started", correlation="open-1")
    return runtime, session


def _check(runtime, session):
    timing = {}
    status = runtime.session_routing_policy_status(session, timing=timing)
    return status, timing


def _restart(runtime):
    """What a restart does to this code: the in-memory memo and proof cache are gone, the database stays."""
    with runtime._routing_blocker_lock:
        runtime._routing_blocker_memo.clear()
    windows = runtime.context_checkpoint_store.history_windows
    with windows.lock:
        windows.prefixes.clear()
        windows.saved.clear()


def _session_reads(runtime, session):
    """Events the session stream's paged reads return, other than the one-event head probe."""
    store, stream, counted = runtime.store, session_stream_id(session), []
    page = store.read_stream_page
    def counting(stream_id, **kwargs):
        result = page(stream_id, **kwargs)
        if stream_id == stream and kwargs.get("limit") != 1:
            counted.append(len(result.events))
        return result
    store.read_stream_page = counting
    return counted


def test_after_a_restart_unchanged_streams_come_from_the_record_not_a_read(tmp_path):
    runtime, session = _setup(tmp_path)
    first, cold = _check(runtime, session)
    assert cold["operation_streams"] == 4 and cold["streams_read"] == 4 and cold["records_used"] == 0
    _restart(runtime)
    second, warm = _check(runtime, session)
    assert warm["streams_read"] == 0 and warm["events_read"] == 0 and warm["records_used"] == 4
    assert second["blockers"] == first["blockers"] and [row["correlation_id"] for row in second["blockers"]] == ["open-1"]
    assert second["status"] == first["status"] == "blocked"


def test_a_stream_that_moved_past_its_record_is_read_again(tmp_path):
    runtime, session = _setup(tmp_path)
    _check(runtime, session)
    _operation(runtime, session, "still-open", "model.execution.completed", correlation="open-1")
    _restart(runtime)
    status, timing = _check(runtime, session)
    assert timing["streams_read"] == 1 and timing["records_used"] == 3
    assert status["blockers"] == [] and status["rebind_allowed"]


def test_edited_history_ignores_every_record(tmp_path):
    runtime, session = _setup(tmp_path)
    _check(runtime, session)
    with sqlite3.connect(runtime.store.database_path) as connection:
        connection.execute("UPDATE harness_events SET occurred_at_ns=occurred_at_ns WHERE rowid=(SELECT MIN(rowid) FROM harness_events)")
    _restart(runtime)
    _status, timing = _check(runtime, session)
    assert timing["records_used"] == 0 and timing["streams_read"] == 4


def test_a_lost_table_means_the_full_scan_as_before(tmp_path):
    runtime, session = _setup(tmp_path)
    first, _ = _check(runtime, session)
    with sqlite3.connect(runtime.store.database_path) as connection:
        connection.execute("DROP TABLE harness_routing_scan")
    _restart(runtime)
    second, timing = _check(runtime, session)
    assert timing["records_used"] == 0 and timing["streams_read"] == 4 and second["blockers"] == first["blockers"]


def _lengthen(runtime, session):
    from agent_rocko.harness_event_store import HarnessEventSpec
    for batch in range(26):  # 32 events per command, the store's limit: 832 in all.
        runtime.store.append_command(
            command_id=f"long-{batch}", command={"event_type": "chat.notification.message"},
            stream_id=session_stream_id(session), stream_kind="session", session=session, operation_id=None,
            correlation_id=f"long-{batch}",
            events=tuple(HarnessEventSpec("chat.notification.message", {"content": "x"}) for _ in range(32)))


def _save(runtime, session):
    return runtime.context_checkpoint_store.history_windows.save_verified(session_stream_id(session))


def _prefix_rows(runtime):
    with sqlite3.connect(runtime.store.database_path) as connection:
        return connection.execute("SELECT COUNT(*) FROM harness_verified_prefix").fetchone()[0]


def test_a_short_session_is_verified_without_writing_a_record(tmp_path):
    runtime, session = _setup(tmp_path)
    _check(runtime, session)
    _check(runtime, session)
    assert not _save(runtime, session)
    assert _prefix_rows(runtime) == 0  # Re-verifying a few events is cheaper than a write.


def test_a_rejected_check_on_a_long_session_writes_nothing_and_the_idle_pass_saves_it(tmp_path, monkeypatch):
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    fabric, runtime, session = _stale_master(tmp_path, finished=3)
    _operation(runtime, session, "still-open", "model.execution.started", correlation="open-1")
    _lengthen(runtime, session)
    status, _ = _check(runtime, session)
    assert status["status"] == "blocked" and _prefix_rows(runtime) == 0  # A read verifies, never writes.
    result = fabric._idle_routing_rebind_pass()
    assert result["moved"] == 0 and result["prefixes_saved"] == 1 and _prefix_rows(runtime) == 1
    assert fabric._idle_routing_rebind_pass()["prefixes_saved"] == 0  # Nothing new to keep.


def test_a_saved_record_never_reaches_past_what_was_verified(tmp_path):
    # The anchor check at restart proves the saved event exists, not that what precedes it was verified; that rests on
    # save_verified writing only the prefix this process proved.
    from agent_rocko.harness_event_store import HarnessEventSpec
    runtime, session = _setup(tmp_path)
    _lengthen(runtime, session)
    _check(runtime, session)
    verified = runtime.store.read_stream_page(session_stream_id(session), limit=1).stream_sequence
    runtime.store.append_command(  # Appended after the read, never verified by this process.
        command_id="unverified", command={"event_type": "chat.notification.message"},
        stream_id=session_stream_id(session), stream_kind="session", session=session, operation_id=None,
        correlation_id="unverified",
        events=tuple(HarnessEventSpec("chat.notification.message", {"content": "y"}) for _ in range(32)))
    assert _save(runtime, session)
    with sqlite3.connect(runtime.store.database_path) as connection:
        [(saved,)] = connection.execute("SELECT last_sequence FROM harness_verified_prefix").fetchall()
    assert saved == verified < runtime.store.read_stream_page(session_stream_id(session), limit=1).stream_sequence


def test_a_checkpoint_commit_keeps_the_verified_prefix(tmp_path):
    import time
    from agent_rocko.context_checkpoint import build_verified_context_checkpoint
    runtime, session = _setup(tmp_path)
    _lengthen(runtime, session)
    store, stream = runtime.context_checkpoint_store, session_stream_id(session)
    store.history_windows.read(stream)  # A chat's history read: verified, nothing written.
    assert _prefix_rows(runtime) == 0
    checkpoint = build_verified_context_checkpoint(
        runtime.store.read_stream(stream), checkpoint_id="long-checkpoint", capsule_id="rocko", operation_id=None,
        parent_checkpoint_id=None, created_at_ns=time.time_ns(), trigger="recovery", summary="Continue.",
        max_projected_bytes=1600)
    store.commit(checkpoint, session=session, stream_kind="session", operation_id=None,
                 command_id="long-checkpoint-commit")
    assert _prefix_rows(runtime) == 1


def test_after_a_restart_a_long_session_verifies_only_its_tail(tmp_path):
    runtime, session = _setup(tmp_path)
    _lengthen(runtime, session)
    reads = _session_reads(runtime, session)
    first, _ = _check(runtime, session)
    assert sum(reads) > 800  # Cold: the whole prefix, in pages.
    assert _prefix_rows(runtime) == 0 and _save(runtime, session)
    _restart(runtime)
    reads.clear()
    second, _ = _check(runtime, session)
    assert sum(reads) == 0 and second["blockers"] == first["blockers"]  # Saved through the head: nothing re-read.
    with sqlite3.connect(runtime.store.database_path) as connection:
        connection.execute("UPDATE harness_events SET occurred_at_ns=occurred_at_ns WHERE rowid=(SELECT MIN(rowid) FROM harness_events)")
    _restart(runtime)
    reads.clear()
    _check(runtime, session)
    assert sum(reads) > 800  # Edited history: the saved prefix no longer counts.


def test_a_saved_prefix_whose_event_does_not_match_is_verified_in_full(tmp_path):
    runtime, session = _setup(tmp_path)
    _lengthen(runtime, session)
    reads = _session_reads(runtime, session)
    _check(runtime, session)
    cold = sum(reads)
    assert cold > 800 and _prefix_rows(runtime) == 0 and _save(runtime, session) and _prefix_rows(runtime) == 1
    other = runtime.store.read_stream(session_stream_id(session))[0].event_hash  # A real hash, at another sequence.
    with sqlite3.connect(runtime.store.database_path) as connection:
        assert connection.execute("UPDATE harness_verified_prefix SET head_hash=?", (other,)).rowcount == 1
    windows = runtime.context_checkpoint_store.history_windows
    _restart(runtime)
    reads.clear()
    _check(runtime, session)
    assert sum(reads) == cold and windows.rejected_records == 1  # A full re-read, not a trusted skip.


def test_two_checks_at_once_share_one_scan(tmp_path):
    runtime, session = _setup(tmp_path)
    inside, release = threading.Event(), threading.Event()
    read = runtime.store.read_stream
    def gated(stream_id, **kwargs):
        if stream_id != session_stream_id(session):
            inside.set()
            assert release.wait(30)
        return read(stream_id, **kwargs)
    runtime.store.read_stream = gated
    timings = []
    def check():
        timings.append(_check(runtime, session)[1])
    first = threading.Thread(target=check)
    first.start()
    assert inside.wait(30)
    second = threading.Thread(target=check)
    second.start()
    second.join(0.5)
    assert second.is_alive()  # Waiting on the scan already running, not reading the same streams.
    release.set()
    first.join(60)
    second.join(60)
    assert sorted(timing["streams_read"] for timing in timings) == [0, 4]
