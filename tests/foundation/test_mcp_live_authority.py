"""A connected MCP reader must lose capsule/history access with its grant."""
import json
import time
from pathlib import Path

import pytest

from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.protocol_stdio import compose_mcp_stdio
from .test_historical_archive import _append
from .test_orchestrator_fabric import _fabric


@pytest.mark.parametrize("withdrawal", ["revoke", "expire"])
def test_connected_mcp_rechecks_capsule_history_and_event_authority(tmp_path, monkeypatch, withdrawal):
    fabric = _fabric(tmp_path)
    capsule = next(row for row in fabric.agent_graph.snapshot().capsules if row.capsule_id == "rocko")
    marker = "mcpgrantprivatecanary"
    event = _append(fabric.event_store, capsule.session, 7001, marker)
    expires = time.time_ns() + 60_000_000_000
    fabric.grant_visibility(grant_id="external-read", subject_capsule_id="rocko", grantee_kind="user",
        grantee_id="external-reader", scope_kind="capsule", scope_id="rocko",
        permissions=("read_content",), expires_at_ns=expires if withdrawal == "expire" else None,
        command_id="grant-external-read")
    monkeypatch.setenv("AR_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "protocol-logs"))
    monkeypatch.setenv("AR_SOURCE_ROOT", str(Path(__file__).resolve().parents[2]))
    monkeypatch.setenv("AR_MCP_CALLER_ID", "external-reader")
    composition = compose_mcp_stdio()
    server = composition.server
    counter = 0

    def rpc(method, params):
        nonlocal counter
        counter += 1
        return json.loads(server.handle_json(json.dumps({"jsonrpc": "2.0", "id": counter,
            "method": method, "params": params})))

    def call(name, arguments):
        return rpc("tools/call", {"name": "ar." + name, "arguments": arguments})

    rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                       "clientInfo": {"name": "scoped-reader", "version": "1"}})
    stream = session_stream_id(capsule.session)
    requests = {
        "capsule": ("agent_graph.get", {"capsule_id": "rocko"}),
        "recall": ("history.recall", {"stream_id": stream, "sequence": event.sequence}),
        "events": ("events.page", {"stream_id": stream, "after_sequence": event.sequence - 1, "limit": 1}),
    }
    # An already-connected external reader must recover exact recall and first-page search independently.
    fabric.historical_archive.database_path.write_bytes(b"damaged before MCP recall")
    for name, arguments in requests.values():
        assert call(name, arguments)["result"]["isError"] is False
    fabric.historical_archive.database_path.write_bytes(b"damaged before MCP search")
    query = {"query": marker, "limit": 5, "cursor": None, "event_types": []}
    assert call("history.search", query)["result"]["structuredContent"]["hits"]

    if withdrawal == "revoke":
        fabric.revoke_visibility(grant_id="external-read", command_id="revoke-external-read")
    else:
        monkeypatch.setattr(time, "time_ns", lambda: expires + 1)
    assert fabric.history_authority("external-reader").readable_capsule_ids == ()

    observed = {key: call(name, arguments) for key, (name, arguments) in requests.items()}
    search = call("history.search", query)
    listing = call("agent_graph.list", {})
    denied = {key: bool(value.get("error") or value.get("result", {}).get("isError"))
              for key, value in observed.items()}
    assert all(denied.values()), denied
    assert search["result"]["structuredContent"]["hits"] == []
    assert listing["result"]["structuredContent"]["capsules"] == []


def test_connected_mcp_discovery_follows_new_and_revoked_grant(tmp_path, monkeypatch):
    fabric = _fabric(tmp_path)
    monkeypatch.setenv("AR_STATE_ROOT", str(tmp_path / "state"))
    monkeypatch.setenv("AR_LOG_ROOT", str(tmp_path / "protocol-logs"))
    monkeypatch.setenv("AR_SOURCE_ROOT", str(Path(__file__).resolve().parents[2]))
    monkeypatch.setenv("AR_MCP_CALLER_ID", "new-reader")
    server = compose_mcp_stdio().server
    counter = 0

    def rpc(method, params):
        nonlocal counter
        counter += 1
        return json.loads(server.handle_json(json.dumps({"jsonrpc": "2.0", "id": counter,
            "method": method, "params": params})))

    def tools():
        return {row["name"] for row in rpc("tools/list", {})["result"]["tools"]}

    rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                       "clientInfo": {"name": "new-scoped-reader", "version": "1"}})
    scoped = {"ar.agent_graph.get", "ar.events.page"}
    assert tools().isdisjoint(scoped)
    fabric.grant_visibility(grant_id="new-reader-grant", subject_capsule_id="rocko", grantee_kind="user",
        grantee_id="new-reader", scope_kind="capsule", scope_id="rocko", permissions=("read_content",),
        expires_at_ns=None, command_id="grant-new-reader")
    assert scoped <= tools()
    request = {"name": "ar.agent_graph.get", "arguments": {"capsule_id": "rocko"}}
    assert rpc("tools/call", request)["result"]["isError"] is False
    fabric.revoke_visibility(grant_id="new-reader-grant", command_id="revoke-new-reader")
    assert tools().isdisjoint(scoped)
    denied = rpc("tools/call", request)
    assert denied.get("error") or denied.get("result", {}).get("isError")
