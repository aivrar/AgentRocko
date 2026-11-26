"""SN6: an own-tools chat turn (Rocko on its CLI's own tools) shows each AR tool call on the chat's live activity, as
AR's own loop does, so the turn's footer counts them ("N tools"). The real chain is in test_chat_own_tools_5a."""
from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko import chat_tool_server, mediated_model_tools
from agent_rocko.chat_tool_server import ChatToolServer
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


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


@pytest.mark.parametrize("refused", [False, True], ids=["success", "refusal"])
def test_own_tools_server_returns_tool_answer_text(tmp_path, monkeypatch, refused):
    capability = "workspaces.manage" if refused else "workspaces.read"
    payload = ({"action": "experiment_file_write", "experiment_id": "p", "path": "a.md",
                "content": "x", "expected_sha256": None} if refused else
               {"action": "files", "experiment_id": "p"})
    calls = []
    services = _specialist_service(capability, calls)
    registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        services, principal_id="capsule/rocko", discovery_version=85), discovery_version=85)
    env = replace(_environment(tmp_path), binding=_chat_binding())
    runner, executor = _turn_runner(env, _ScriptedProvider(env.binding.route, []), registry)
    if refused:
        executor.task_approval_authority = SimpleNamespace(
            authorize=lambda invocation, *, previous=None: None,
            full_auto_refusal=lambda invocation: "Files in a project copy are written by a worker.")
    catalog = runner.catalog
    server = ChatToolServer(tmp_path / "s.sock", capsule_id="rocko", request_id="tool-answer",
                            executor=executor, routing_binding=runner.routing_binding, workload=runner.workload,
                            page=(catalog.definitions, catalog.binding_by_provider_name), catalog=catalog)
    name = next(binding.provider_name for binding in catalog.bindings if binding.tool_id == "application." + capability)
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": name, "arguments": {"payload": payload}}}).encode()

    response, = server._handle(request)
    reply = response["result"]
    text = reply["content"][0]["text"]
    assert reply["isError"] is refused, text
    answer = json.loads(text)
    assert answer["receipt"]["terminal_event_hash"]
    if refused:
        assert answer["status"] == "failed" and answer["result"] is None
        assert "written by a worker" in answer["failure"] and calls == []
    else:
        assert answer["status"] == "succeeded" and answer["result"]["result"] == {"payload": payload}
        assert [call["payload"] for call in calls] == [payload]
        monkeypatch.setattr(mediated_model_tools, "MAX_MEDIATED_MODEL_TOOL_RESULT_BYTES", 100)
        response, = server._handle(request)
        reply = response["result"]
        assert reply["isError"] is True
        assert reply["content"][0]["text"] == (
            "The call ran, but its result is larger than a tool answer may be. Ask for less.")
        assert [call["payload"] for call in calls] == [payload, payload]
