"""ACP cancellation must cross the actual stdio dispatch boundary."""
import io
import json
import threading
import time
from types import SimpleNamespace

import pytest

from agent_rocko import protocol_stdio
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_provider import ModelExecutionCancelled
from .test_acp_server import _Executor, _initialize, _new, _server


class Blocking(_Executor):
    def __init__(self):
        super().__init__("worker.test", "worker-model", [], 18001)
        self.started = threading.Event()

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        self.requests.append(request)
        self.started.set()
        assert cancellation is not None
        deadline = time.monotonic() + 1
        while not cancellation.is_set():
            assert time.monotonic() < deadline, "stdio failed to deliver cancellation"
            time.sleep(.005)
        raise ModelExecutionCancelled()


def line(method, params, rpc_id=None):
    value = {"jsonrpc": "2.0", "method": method, "params": params}
    if rpc_id is not None:
        value["id"] = rpc_id
    return json.dumps(value).encode() + b"\n"


@pytest.mark.parametrize("mode", ["cancel", "immediate_cancel", "eof", "busy", "load", "malformed", "oversized"])
def test_stdio_reaches_active_prompt_and_cleans_up_on_disconnect(tmp_path, monkeypatch, mode):
    worker = Blocking()
    server, _, runtime, _, _ = _server(tmp_path, worker=worker)
    _initialize(server)
    session_id = _new(server, tmp_path / "workspace")["result"]["sessionId"]
    params = {"sessionId": session_id, "prompt": [{"type": "text", "text": "Wait"}]}
    content = line("session/prompt", params, "prompt")
    if mode in {"cancel", "immediate_cancel", "busy", "load"}:
        if mode == "busy":
            content += line("session/prompt", params, "second")
        elif mode == "load":
            content += line("session/load", {"sessionId": session_id, "cwd": str(tmp_path / "workspace"), "mcpServers": []}, "second")
        content += line("session/cancel", {"sessionId": session_id})
    elif mode == "malformed":
        content += b"\n"
    elif mode == "oversized":
        content += b"x" * (protocol_stdio.MAX_ACP_REQUEST_BYTES + 3)

    class Source(io.BytesIO):
        def readline(self, *args):
            if self.tell() and mode != "immediate_cancel":
                assert worker.started.wait(2), "fixture prompt did not start"
            return super().readline(*args)

    source, target = Source(content), io.BytesIO()
    cleaned = []
    def compose(writer):
        server.send_notification = writer.write
        return SimpleNamespace(server=server, stop_owned_processes=lambda: cleaned.append(True))
    monkeypatch.setattr(protocol_stdio, "compose_acp_stdio", compose)
    monkeypatch.setattr(protocol_stdio, "_binary_standard_stream", lambda name: source if name == "stdin" else target)
    status = protocol_stdio.acp_stdio_main([])
    assert status == (1 if mode in {"malformed", "oversized"} else 0)
    replies = {row["id"]: row for raw in target.getvalue().splitlines()
               if "id" in (row := json.loads(raw))}
    assert replies["prompt"]["result"] == {"stopReason": "cancelled"}
    if mode in {"busy", "load"}:
        assert "error" in replies["second"]
        assert len(worker.requests) == 1
    assert cleaned == [True] and not server._active
    events = runtime.store.read_stream(session_stream_id(server.registry.resolve(session_id).session))
    assert any(e.event_type == "model.execution.cancelled" for e in events)


def test_logging_failure_does_not_leave_uncancellable_prompt_registration(tmp_path, monkeypatch):
    server, _, _, worker, _ = _server(tmp_path)
    _initialize(server)
    session_id = _new(server, tmp_path / "workspace")["result"]["sessionId"]
    original = server._emit_log
    def log(event, *args, **kwargs):
        if event == "acp.prompt.started":
            raise OSError("controlled log failure")
        return original(event, *args, **kwargs)
    monkeypatch.setattr(server, "_emit_log", log)
    response = server.handle_json(line("session/prompt", {"sessionId": session_id,
        "prompt": [{"type": "text", "text": "Reply"}]}, "prompt"))
    assert "error" in json.loads(response)
    assert not worker.requests and not server._active


def test_transport_close_fences_a_prompt_still_resolving_its_session(tmp_path, monkeypatch):
    server, _, _, worker, _ = _server(tmp_path)
    _initialize(server)
    session_id = _new(server, tmp_path / "workspace")["result"]["sessionId"]
    entered, release = threading.Event(), threading.Event()
    original = server._resolve
    def resolve(params):
        entered.set()
        assert release.wait(2)
        return original(params)
    monkeypatch.setattr(server, "_resolve", resolve)
    responses = []
    thread = threading.Thread(target=lambda: responses.append(server.handle_json(line("session/prompt",
        {"sessionId": session_id, "prompt": [{"type": "text", "text": "Reply"}]}, "prompt"))))
    thread.start()
    try:
        assert entered.wait(2)
        server.close()
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive() and "error" in json.loads(responses[0])
    assert not worker.requests and not server._active


def test_output_failure_is_observed_while_input_stays_open(tmp_path):
    server, _, _, _, _ = _server(tmp_path)
    _initialize(server)
    session_id = _new(server, tmp_path / "workspace")["result"]["sessionId"]
    release = threading.Event()
    readers = []
    payload = line("session/prompt", {"sessionId": session_id,
        "prompt": [{"type": "text", "text": "Reply"}]}, "prompt")
    class Input:
        sent = False
        def readline(self, _limit):
            if not self.sent:
                self.sent = True
                readers.append(threading.current_thread())
                return payload
            assert release.wait(3), "transport waited for input after output failure"
            return b""
    class BrokenOutput(io.BytesIO):
        def write(self, _value):
            raise BrokenPipeError("client closed its output pipe")
    writer = protocol_stdio.JsonLineWriter(BrokenOutput(), max_message_bytes=protocol_stdio.MAX_ACP_RESPONSE_BYTES)
    server.send_notification = writer.write
    try:
        with pytest.raises(protocol_stdio.ProtocolStdioError, match="transport failed"):
            protocol_stdio.serve_acp_json_lines(server, Input(), writer, drain_timeout_seconds=1)
        assert not release.is_set() and not server._active
    finally:
        release.set()
        for reader in readers:
            reader.join(2)
            assert not reader.is_alive()


def test_invalid_record_does_not_drain_an_open_pipe():
    class Input:
        calls = 0
        def readline(self, _limit):
            self.calls += 1
            assert self.calls == 1, "known-invalid input must not be drained"
            return b"x" * 10
    with pytest.raises(protocol_stdio.ProtocolStdioError, match="byte bound"):
        protocol_stdio.serve_json_lines(lambda _: None, Input(),
            protocol_stdio.JsonLineWriter(io.BytesIO(), max_message_bytes=16), max_request_bytes=8)


@pytest.mark.parametrize("method", [[], {}])
def test_invalid_method_reaches_protocol_validator(tmp_path, method):
    server, _, _, _, _ = _server(tmp_path)
    source = io.BytesIO(line(method, {}, "invalid"))
    target = io.BytesIO()
    protocol_stdio.serve_acp_json_lines(server, source,
        protocol_stdio.JsonLineWriter(target, max_message_bytes=protocol_stdio.MAX_ACP_RESPONSE_BYTES))
    assert json.loads(target.getvalue())["error"]["code"] == -32600


def test_raw_pipe_framing_keeps_adjacent_crlf_records_and_partial_writes():
    source = protocol_stdio._PipeLines(io.BytesIO(b'{"id":1}\r\n{"id":2}\n'))
    assert source.readline(32) == b'{"id":1}\r\n'
    assert source.readline(32) == b'{"id":2}\n'
    assert source.readline(32) == b""
    class PartialOutput(io.BytesIO):
        def write(self, value):
            return super().write(value[:3])
    target = PartialOutput()
    protocol_stdio.JsonLineWriter(target, max_message_bytes=32).write(b'{"id":1}')
    assert target.getvalue() == b'{"id":1}\n'
