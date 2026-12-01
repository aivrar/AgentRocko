"""OW32: an always-listed `tool_invoke` trampoline for MCP clients that keep their startup tools/list.

Every test first asserts that tool_invoke is in tools/list, so each fails by assertion on code without it.
"""
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko import chat_tool_server as cts
from agent_rocko.job_tool_server import call_key
from agent_rocko.owner_turn_record import TurnRecord

TRAMPOLINE = "tool_invoke"


class _Record(TurnRecord):
    def __init__(self):
        super().__init__()
        self.noted = []

    def note(self, tool_id, arguments, result):
        self.noted.append((tool_id, dict(arguments)))
        super().note(tool_id, arguments, result)


class _Executor:
    task_approval_authority = None

    def __init__(self):
        self.ran = []

    def events_for_invocation(self, invocation_id):
        return []

    def execute(self, invocation, binding, cancellation=None, **kwargs):
        self.ran.append((invocation.tool_id, invocation.tool_version, dict(invocation.arguments)))
        result = {"ok": True, "echo": dict(invocation.arguments)}
        if invocation.tool_id == "tool.schema":
            result = {"ok": True, "tool": {"tool_id": invocation.arguments.get("tool_id")}}
        return SimpleNamespace(result=result, result_overflow=None, receipt=SimpleNamespace(replayed=False))


class _Runner:
    @staticmethod
    def _tool_message(call, **kwargs):
        return SimpleNamespace(content="ran " + call.name)


def _tool(name, tool_id):
    definition = SimpleNamespace(name=name, description=name, parameters={"type": "object", "properties": {}})
    binding = SimpleNamespace(tool_id=tool_id, tool_version="1", provider_name=name)
    return definition, binding


@contextmanager
def _server(max_calls=None):
    with tempfile.TemporaryDirectory() as folder:
        pairs = [_tool("tool_schema", "tool.schema"), _tool("tool_read", "example.read")]
        deferred = _tool("tool_deferred", "example.deferred")
        page = ([d for d, _ in pairs], {d.name: b for d, b in pairs})
        catalog = SimpleNamespace(definitions=[d for d, _ in pairs] + [deferred[0]],
                                  bindings=[b for _, b in pairs] + [deferred[1]])
        executor = _Executor()
        workload = SimpleNamespace(operation_id="op", workload_id="w", workload_attempt=1, lease_id="l", fencing_token=1)
        rows = []
        server = cts.ChatToolServer(Path(folder) / "s.sock", capsule_id="capsule", request_id="req", executor=executor,
                                    routing_binding=object(), workload=workload, page=page, catalog=catalog,
                                    max_calls=max_calls, done_path=Path(folder) / "done.json",
                                    record=lambda kind, row: rows.append(row))
        server.turn_record = _Record()
        server.rows, server.shared = rows, executor
        server.ids = iter(range(1, 1000))
        with mock.patch.object(cts, "mediated_tool_invocation_for_binding",
                               lambda **kw: SimpleNamespace(invocation_sha256="h", **{
                                   k: kw[k] for k in ("tool_id", "tool_version", "arguments", "invocation_id")})), \
                mock.patch.object(cts, "MediatedModelToolTurnRunner", _Runner):
            yield server


def _send(server, method, params=None):
    request = {"jsonrpc": "2.0", "id": next(server.ids), "method": method}
    if params is not None:
        request["params"] = params
    replies = server._handle(json.dumps(request).encode())
    return replies[0]


def _listed(server):
    names = [tool["name"] for tool in _send(server, "tools/list")["result"]["tools"]]
    assert TRAMPOLINE in names, names
    return names


def _invoke(server, arguments):
    return _send(server, "tools/call", {"name": TRAMPOLINE, "arguments": arguments})


def _promote(server):
    reply = _send(server, "tools/call", {"name": "tool_schema", "arguments": {"tool_id": "example.deferred"}})
    assert reply["result"]["isError"] is False
    assert "tool_deferred" in server._bindings


def test_listed_with_exact_schema_and_mentioned_in_instructions():
    with _server() as server:
        names = _listed(server)
        assert names[:2] == ["tool_schema", "tool_read"]
        tool = next(t for t in _send(server, "tools/list")["result"]["tools"] if t["name"] == TRAMPOLINE)
        assert tool["inputSchema"] == {
            "type": "object",
            "properties": {"tool_id": {"type": "string", "minLength": 1, "maxLength": 256},
                           "arguments": {"type": "object"}},
            "required": ["tool_id", "arguments"], "additionalProperties": False}
        initialized = _send(server, "initialize", {"protocolVersion": "2025-06-18"})
        assert TRAMPOLINE in initialized["result"]["instructions"]
        assert initialized["result"]["capabilities"]["tools"]["listChanged"] is True
        assert TRAMPOLINE not in server._bindings and TRAMPOLINE not in server._definitions


def test_unpromoted_catalog_tool_refused():
    with _server() as server:
        _listed(server)
        reply = _invoke(server, {"tool_id": "example.deferred", "arguments": {}})
        assert reply["error"]["code"] == -32602, reply
        reply = _invoke(server, {"tool_id": "tool_deferred", "arguments": {}})
        assert reply["error"]["code"] == -32602, reply
        assert server.shared.ran == [] and "tool_deferred" not in server._bindings


def test_promoted_tool_runs_like_a_direct_call():
    with _server() as server:
        _listed(server)
        _promote(server)
        direct = _send(server, "tools/call", {"name": "tool_deferred", "arguments": {"a": 1}})
        assert direct["result"]["isError"] is False
        before_done, before_notes = list(server.done), list(server.turn_record.noted)
        before_calls, before_ran = server.counts["calls"], len(server.shared.ran)
        arguments = {"tool_id": "example.deferred", "arguments": {"a": 1}}
        reply = _invoke(server, arguments)
        assert reply["result"]["isError"] is False, reply
        assert server.counts["calls"] == before_calls + 1
        assert server.shared.ran[before_ran:] == [("example.deferred", "1", {"a": 1})]
        assert server.shared.ran[before_ran] == server.shared.ran[before_ran - 1]
        fresh = server.done[len(before_done):]
        assert len(fresh) == 1 and fresh[0]["tool"] == "tool_deferred", fresh
        assert server.turn_record.noted[len(before_notes):] == [("example.deferred", {"a": 1})]
        assert server.ended.take(call_key(TRAMPOLINE, arguments)) is not None
        by_name = {"tool_id": "tool_deferred", "arguments": {"b": 2}}
        assert _invoke(server, by_name)["result"]["isError"] is False
        assert server.shared.ran[-1] == ("example.deferred", "1", {"b": 2})


def test_max_calls_and_guard_inference_apply():
    with _server(max_calls=1) as server:
        _listed(server)
        first = _invoke(server, {"tool_id": "example.read", "arguments": {}})
        assert first["result"]["isError"] is False
        over = _invoke(server, {"tool_id": "example.read", "arguments": {"x": 1}})
        assert over["result"]["isError"] is True
        assert over["result"]["content"][0]["text"] == cts.OVER_LIMIT.format(limit=1)
        assert len(server.shared.ran) == 1
    with _server() as server:
        _listed(server)
        server.guard_inference = True
        refused = _invoke(server, {"tool_id": "example.read", "arguments": {}})
        assert refused["error"]["code"] == -32000, refused
        assert server.shared.ran == []


def test_malformed_and_recursive_calls_rejected_without_running():
    bad = [
        {"tool_id": TRAMPOLINE, "arguments": {}},
        {"tool_id": TRAMPOLINE, "arguments": {"tool_id": "example.read", "arguments": {}}},
        {"tool_id": "example.read", "arguments": []},
        {"tool_id": "example.read", "arguments": "x"},
        {"tool_id": "example.read", "arguments": None},
        {"tool_id": "example.read"},
        {"arguments": {}},
        {"tool_id": "example.read", "arguments": {}, "extra": 1},
        {"tool_id": 5, "arguments": {}},
        {"tool_id": "", "arguments": {}},
        {"tool_id": "x" * 257, "arguments": {}},
        {"tool_id": "no.such.tool", "arguments": {}},
        {"tool_id": "tool.catalog_page", "arguments": {}},
        {"tool_id": "application.self_build.promote", "arguments": {}},
        [],
        "x",
    ]
    with _server() as server:
        _listed(server)
        for arguments in bad:
            reply = _invoke(server, arguments)
            assert reply["error"]["code"] == -32602, (arguments, reply)
        assert server.shared.ran == [] and server.counts["calls"] == 0
