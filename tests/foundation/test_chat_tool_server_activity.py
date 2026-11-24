"""SN6: an own-tools chat turn (Rocko on its CLI's own tools) shows each AR tool call on the chat's live activity, as
AR's own loop does, so the turn's footer counts them ("N tools"). The real chain is in test_chat_own_tools_5a."""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from agent_rocko import chat_tool_server
from agent_rocko.chat_tool_server import ChatToolServer


def _server(events, clock):
    return ChatToolServer("s.sock", capsule_id="rocko", request_id="turn-sn6",
                          executor=SimpleNamespace(task_approval_authority=None), routing_binding=None,
                          workload=None, page=((), {}), catalog=None, clock=lambda: clock[0],
                          on_stream_event=events.append)


def test_each_call_is_one_tool_row_on_the_live_activity_from_start_to_its_end():
    events, clock = [], [10.0]
    server = _server(events, clock)
    server._activity("call-1", "running", "models.fleet", {"action": "status"})
    clock[0] = 10.25
    server._row("models.fleet", "succeeded", invocation_id="call-1")
    server._activity("call-2", "running", "models.fleet", {"action": "presets"})
    server._row("models.fleet", "failed", invocation_id="call-2", code="x")
    server._row("models.fleet", "stopped", invocation_id="call-3")
    server._row("models.fleet", "over_limit")  # Not run, no invocation: no row on the activity.
    server._end_rows()  # The turn's end: the rows handed over go out, in order.
    rows = [event.activity for event in events]
    assert [event.event_type for event in events] == ["activity.progress"] * 5
    assert [(row["activity_id"], row["kind"], row["status"], row["label"]) for row in rows] == [
        ("call-1", "tool", "running", "models.fleet"), ("call-1", "tool", "completed", "models.fleet"),
        ("call-2", "tool", "running", "models.fleet"), ("call-2", "tool", "failed", "models.fleet"),
        ("call-3", "tool", "cancelled", "models.fleet")]
    assert '"status"' in rows[0]["detail"] and rows[1]["elapsed_ms"] == 250.0
    assert len({row["activity_id"] for row in rows}) == 3, "the page counts one tool per call"


def test_a_page_that_went_away_never_changes_the_call():
    def gone(event):
        raise RuntimeError("closed")
    server = ChatToolServer("s.sock", capsule_id="rocko", request_id="turn-sn6",
                            executor=SimpleNamespace(task_approval_authority=None), routing_binding=None,
                            workload=None, page=((), {}), catalog=None, on_stream_event=gone)
    server._activity("call-1", "running", "models.fleet", {})
    server._row("models.fleet", "succeeded", invocation_id="call-1")
    without = ChatToolServer("s.sock", capsule_id="rocko", request_id="turn-sn6",
                             executor=SimpleNamespace(task_approval_authority=None), routing_binding=None,
                             workload=None, page=((), {}), catalog=None)
    without._row("models.fleet", "succeeded", invocation_id="call-1")
    server._end_rows()


def test_a_page_that_stops_reading_never_delays_the_call_and_extra_rows_are_dropped(monkeypatch):
    monkeypatch.setattr(chat_tool_server, "ACTIVITY_STOP_SECONDS", 0.5)
    release, sent = threading.Event(), []

    def stuck(event):  # A page connection that stops reading: the write blocks.
        release.wait(10)
        sent.append(event.activity["activity_id"])
    server = ChatToolServer("s.sock", capsule_id="rocko", request_id="turn-sn6",
                            executor=SimpleNamespace(task_approval_authority=None), routing_binding=None,
                            workload=None, page=((), {}), catalog=None, on_stream_event=stuck)
    began = time.monotonic()
    for index in range(chat_tool_server.ACTIVITY_QUEUE + 20):
        server._activity(f"call-{index}", "running", "models.fleet", {})
    assert time.monotonic() - began < 1.0, "handing rows over never waits for the page"
    began = time.monotonic()
    server._end_rows()  # The turn ends while the page still does not read: bounded, then no more rows.
    assert time.monotonic() - began < 2.0
    release.set()
    for _ in range(100):
        if server._sender is None:
            break
        time.sleep(0.02)
    assert server._sender is None, "nothing left running after the turn"
    assert sent and sent == [f"call-{index}" for index in range(len(sent))], "the rows sent keep their order"
    assert len(sent) <= chat_tool_server.ACTIVITY_QUEUE + 1, "rows past the hand-off's bound were dropped"
