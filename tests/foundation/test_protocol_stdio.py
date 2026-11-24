from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from agent_rocko.mcp_server import MCP_PROTOCOL_VERSIONS
from agent_rocko.protocol_stdio import (
    JsonLineWriter,
    ProtocolStdioError,
    compose_mcp_stdio,
    serve_json_lines,
)


def test_json_line_transport_orders_responses_and_suppresses_notifications():
    source = io.BytesIO(b'{"id":1}\n{"notify":true}\n{"id":2}\n')
    target = io.BytesIO()
    writer = JsonLineWriter(target, max_message_bytes=256)

    def handle(payload: bytes) -> bytes | None:
        value = json.loads(payload)
        if value.get("notify"):
            return None
        return json.dumps({"id": value["id"]}, separators=(",", ":")).encode()

    assert serve_json_lines(handle, source, writer, max_request_bytes=256) == 3
    assert target.getvalue() == b'{"id":1}\n{"id":2}\n'


def test_json_line_transport_fails_closed_on_blank_or_oversized_records():
    writer = JsonLineWriter(io.BytesIO(), max_message_bytes=16)
    with pytest.raises(ProtocolStdioError, match="blank"):
        serve_json_lines(lambda value: value, io.BytesIO(b"\n"), writer, max_request_bytes=8)
    with pytest.raises(ProtocolStdioError, match="exceeds"):
        serve_json_lines(
            lambda value: value,
            io.BytesIO(b"123456789\n"),
            writer,
            max_request_bytes=8,
        )


def test_json_line_writer_rejects_multiline_or_oversized_output():
    writer = JsonLineWriter(io.BytesIO(), max_message_bytes=8)
    with pytest.raises(ProtocolStdioError, match="one JSON line"):
        writer.write(b"{}\n{}")
    with pytest.raises(ProtocolStdioError, match="response exceeds"):
        writer.write(b"123456789")


def test_mcp_stdio_composes_read_only_canonical_fabric(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    repository = Path(__file__).resolve().parents[2]
    caller_cwd = tmp_path / "unrelated-caller-directory"
    caller_cwd.mkdir()
    monkeypatch.chdir(caller_cwd)
    monkeypatch.delenv("AR_SOURCE_ROOT", raising=False)
    monkeypatch.setenv("AR_INSTALLED_SOURCE", str(repository))
    monkeypatch.setenv("AR_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "logs"))
    composition = compose_mcp_stdio()

    assert composition.fabric.source_root == repository.resolve()

    initialized = json.loads(
        composition.server.handle_json(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": MCP_PROTOCOL_VERSIONS[0],
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                }
            )
        )
    )
    assert initialized["result"]["serverInfo"]["name"] == "agent-rocko"
    tools = json.loads(
        composition.server.handle_json(
            b'{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}'
        )
    )["result"]["tools"]
    names = {item["name"] for item in tools}
    assert "ar.agent_graph.list" in names
    assert "ar.implementation.status" in names
    assert not any(name.startswith("ar.operation.") for name in names)


def test_installed_protocol_console_scripts_are_declared():
    project = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert 'agent-rocko-mcp = "agent_rocko.protocol_stdio:mcp_stdio_main"' in project
    assert 'agent-rocko-acp = "agent_rocko.protocol_stdio:acp_stdio_main"' in project
