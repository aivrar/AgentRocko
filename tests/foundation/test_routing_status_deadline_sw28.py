"""sw28: the page's routing check (GET orchestrators?action=routing) ends at its request's deadline instead of
holding its UI slot for a whole cold history walk. The walk keeps what it verified, the next ask (or the background
pass) continues from there, an unfinished walk never answers a status, and a changed event is still refused.
Real harness store and real UI admission + application-service HTTP path; history pages are slowed (the stand-in for
a cold USB disk)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.context_history_window import HistoryCheckUnfinished
from agent_rocko.first_party_ui import (
    FIRST_PARTY_UI_INITIAL_SCOPES, FIRST_PARTY_UI_TIMEOUT_HEADER, FirstPartyUiHttpAdapter,
    FirstPartyUiSessionAuthority,
)
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings

from .test_first_party_ui import ORIGIN, _open_session, _request, _service_headers
from .test_orchestration_workflow import _Scenario
from .test_routing_rebind_off_chat_path import _stale_master
from .test_workflow_policy_preflight import _sessions

EVENTS, PAGE_DELAY, DEADLINE_MS = 6_000, 0.25, 1_000  # 24 pages of 256: about 6 s cold, 1 s allowed per ask.
UNFINISHED = "orchestrators.read.routing_check_unfinished"
HELD = 5.0  # How long test (c) holds the scan lock.


def _long_history(runtime, session):
    stream = session_stream_id(session)
    for batch in range(EVENTS // 25):  # The store takes at most 32 events per command.
        runtime.store.append_command(
            command_id=f"sw28-history-{batch}", command={"batch": batch}, stream_id=stream, stream_kind="session",
            session=session, operation_id=None, correlation_id="sw28-history",
            events=tuple(HarnessEventSpec("fixture.recorded", {"n": batch * 25 + index, "pad": "x" * 200})
                         for index in range(25)))
    windows = runtime.context_checkpoint_store.history_windows
    windows.prefixes.clear()
    windows.saved.clear()
    return stream


def _slow_pages(monkeypatch, runtime, stream):
    """Every page of more than one event of this session's history takes PAGE_DELAY (other streams, such as the
    agent graph's, are not slowed); returns the after_sequence of each such page read."""
    events = runtime.context_checkpoint_store.history_windows.events
    original, seen = events.read_stream_page, []

    def slow(stream_id, *args, **kwargs):
        page = original(stream_id, *args, **kwargs)
        if stream_id == stream and kwargs.get("limit", 1000) > 1:
            seen.append(kwargs.get("after_sequence", 0))
            time.sleep(PAGE_DELAY)
        return page

    monkeypatch.setattr(events, "read_stream_page", slow)
    return seen


def _ui(fabric):
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    adapter = FirstPartyUiHttpAdapter(registry, FirstPartyUiSessionAuthority(FIRST_PARTY_UI_INITIAL_SCOPES), ORIGIN)
    _response, issued, token = _open_session(adapter)
    count = iter(range(1, 1_000))

    def ask(query="action=routing&capsule_id=rocko", timeout_ms=DEADLINE_MS):
        headers = _service_headers(token, issued["csrf_token"], f"sw28-{next(count)}")
        headers[FIRST_PARTY_UI_TIMEOUT_HEADER] = str(timeout_ms)
        response = adapter.handle(_request("GET", "/api/ui/v1/orchestrators", headers=headers, query=query))
        return response.status, json.loads(response.body)

    return ask


def _fresh(tmp_path):
    scenario = _Scenario(tmp_path, mode="approved")
    runtime = scenario.fabric.harness.runtime
    session = _sessions(scenario)["rocko"]
    runtime._ensure_session(session)
    return scenario.fabric, runtime, session


def _verified(body):
    return int(body["error"]["message"].split("(", 1)[1].split(" of ", 1)[0])


def test_a_eight_slow_checks_give_their_slots_back_by_their_deadline_and_a_ninth_request_is_admitted(
        tmp_path, monkeypatch):
    fabric, runtime, session = _fresh(tmp_path)
    _slow_pages(monkeypatch, runtime, _long_history(runtime, session))
    ask = _ui(fabric)
    answers, started = [None] * 8, time.monotonic()

    def one(index):
        answers[index] = (ask(), time.monotonic() - started)

    threads = [threading.Thread(target=one, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    time.sleep(0.3)  # All 8 admitted and walking.
    ninth = None
    while time.monotonic() - started < 20 and ninth is None:  # Before sw28 each walk holds its slot about 6 s.
        status, body = ask("action=routing&capsule_id=rocko", timeout_ms=200)
        if status != 429:
            ninth = time.monotonic() - started
        else:
            time.sleep(0.1)
    for thread in threads:
        thread.join(30)
    report = sorted((round(elapsed, 2), status) for (status, _body), elapsed in answers)
    assert ninth is not None and ninth < DEADLINE_MS / 1000 + 2.0, (ninth, report)
    for (status, body), elapsed in answers:
        assert status == 503 and body["error"]["code"] == UNFINISHED, body
        assert "Still checking this agent's history (" in body["error"]["message"]
        assert elapsed < DEADLINE_MS / 1000 + 2.0, report
    rows = fabric.operation_log.tail(limit=20, event_type="orchestrator.routing.status_unfinished")
    details = max((row["details"] for row in rows), key=lambda found: found["seconds"])  # Not the ninth's.
    assert details["capsule_id"] == "rocko" and details["stage"] == "history"
    assert details["events_verified"] + details["events_left"] >= EVENTS and details["seconds"] >= 0.5


def test_b_asking_again_continues_the_walk_and_only_a_finished_walk_answers(tmp_path, monkeypatch):
    fabric, runtime, session = _fresh(tmp_path)
    pages = _slow_pages(monkeypatch, runtime, _long_history(runtime, session))
    ask = _ui(fabric)
    progress, final = [], None
    for _ in range(12):
        status, body = ask()
        if status == 200:
            final = body
            break
        assert status == 503 and body["error"]["code"] == UNFINISHED, body  # Never a status before the head.
        progress.append(_verified(body))
    assert final is not None and final["ok"] and final["result"]["status"] == "current", final
    assert len(progress) >= 2 and progress == sorted(set(progress))  # Each ask went further than the last.
    walked = [after for after in pages if after]
    assert len(walked) == len(set(walked))  # No page of the history was walked twice.


def test_b_a_stopped_walk_raises_and_never_returns_events(tmp_path):
    fabric, runtime, session = _fresh(tmp_path)
    stream = _long_history(runtime, session)
    windows = runtime.context_checkpoint_store.history_windows
    with pytest.raises(HistoryCheckUnfinished) as stopped:
        windows.read_policy_snapshot(stream, should_yield=lambda: True)
    assert stopped.value.stage == "history" and stopped.value.verified == 256  # One page, then the stop.
    assert windows.prefixes[(stream, 1)].last_sequence == 256  # Kept, as a finished walk keeps it.


def test_c_the_background_routing_check_continues_from_what_the_page_verified(tmp_path, monkeypatch):
    fabric, runtime, session = _fresh(tmp_path)
    pages = _slow_pages(monkeypatch, runtime, _long_history(runtime, session))
    status, body = _ui(fabric)()
    assert status == 503
    kept = _verified(body)
    del pages[:]
    assert runtime.session_routing_policy_status(session)["status"] == "current"  # The pass's own call.
    assert pages and min(pages) >= kept  # It started where the page stopped, not at 0.


def test_c_the_background_pass_counts_a_stopped_walk_as_yielded_not_failed(tmp_path, monkeypatch):
    fabric, runtime, session = _stale_master(tmp_path)
    _slow_pages(monkeypatch, runtime, _long_history(runtime, session))
    monkeypatch.delenv("AR_HARNESS_MANUAL_ROUTING_UPDATES", raising=False)
    monkeypatch.setattr(fabric, "_wait_while_work_runs", lambda: 0)
    monkeypatch.setattr(fabric, "_routing_waited_on", lambda capsule_id: True)  # A chat is waiting on it.
    result = fabric._idle_routing_rebind_pass()
    assert result["examined"] >= 1 and result["yielded"] >= 1 and result["failed"] == 0, result


def test_d_a_changed_event_beyond_the_kept_point_is_still_refused(tmp_path, monkeypatch):
    fabric, runtime, session = _fresh(tmp_path)
    stream = _long_history(runtime, session)
    _slow_pages(monkeypatch, runtime, stream)
    ask = _ui(fabric)
    status, body = ask()
    assert status == 503
    changed = _verified(body) + 500
    with sqlite3.connect(runtime.store.database_path) as connection:
        connection.execute("UPDATE harness_events SET payload_json=? WHERE stream_id=? AND sequence=?",
                           (json.dumps({"n": -1, "pad": "changed"}).encode(), stream, changed))
    for _ in range(12):
        status, body = ask()
        if not (status == 503 and body["error"]["code"] == UNFINISHED):
            break
    assert status not in (200, 503), body  # Refused: never answered as verified, never left unfinished forever.


def test_e_a_request_with_no_deadline_walks_to_the_end_as_before(tmp_path, monkeypatch):
    fabric, runtime, session = _fresh(tmp_path)
    _slow_pages(monkeypatch, runtime, _long_history(runtime, session))
    assert fabric.capsule_routing_policy_status(capsule_id="rocko")["status"] == "current"
    assert not fabric.operation_log.tail(limit=5, event_type="orchestrator.routing.status_unfinished")


def test_b_the_routing_records_read_after_a_finished_walk_runs_to_its_end(tmp_path):
    # Codex finding 1: that read keeps nothing (bodies are never cached), so a stop there would start again at zero
    # every ask. It never stops early; only the hash-chain walk does.
    fabric, runtime, session = _fresh(tmp_path)
    stream = _long_history(runtime, session)
    windows = runtime.context_checkpoint_store.history_windows
    windows.read_policy_snapshot(stream)  # The walk is finished and kept; only the typed read is left.
    events, _head = windows.read_policy_snapshot(stream, every=("fixture.recorded",), should_yield=lambda: True)
    assert sum(event.event_type == "fixture.recorded" for event in events) == EVENTS


def test_b_with_no_history_revision_the_walk_keeps_nothing_so_it_never_stops_early(tmp_path, monkeypatch):
    # Codex finding 2: a stop that can keep nothing would repeat for ever.
    fabric, runtime, session = _fresh(tmp_path)
    stream = _long_history(runtime, session)
    windows = runtime.context_checkpoint_store.history_windows
    monkeypatch.setattr(windows.events, "context_history_revision", lambda: None)
    events, _head = windows.read_policy_snapshot(stream, should_yield=lambda: True)  # No HistoryCheckUnfinished.
    assert not windows.prefixes


def test_c_a_page_ask_does_not_wait_past_its_deadline_for_another_checks_scan_lock(tmp_path):
    # Codex finding 3: a check without a deadline holds this agent's scan lock; a page ask yields at its own deadline
    # with the plain words, and a caller without a deadline still waits for the lock as before.
    fabric, runtime, session = _stale_master(tmp_path)
    lock = runtime._routing_scan_lock(session)
    lock.acquire()  # A real held lock, as a pass or a chat turn holds it; let go after HELD seconds.
    holder = threading.Timer(HELD, lock.release)
    holder.start()
    started = time.monotonic()
    status, body = _ui(fabric)()
    elapsed = time.monotonic() - started
    waiting = threading.Thread(target=runtime.session_routing_policy_status, args=(session,))
    waiting.start()
    waiting.join(0.3)
    still_waiting = waiting.is_alive()
    holder.join(30)
    waiting.join(30)
    assert status == 503 and body["error"]["code"] == UNFINISHED, body
    assert "reading its unfinished work" in body["error"]["message"]
    assert elapsed < DEADLINE_MS / 1000 + 2.0 < HELD, elapsed  # Its own deadline, not the lock's release.
    assert still_waiting and not waiting.is_alive()  # No deadline: it waited for the lock, then finished.
