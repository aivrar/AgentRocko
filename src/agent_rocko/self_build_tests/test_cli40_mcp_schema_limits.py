"""Check MCP schema maxima against the headless query boundaries."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_agent_graph import DurableAgentGraphAuthority
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.headless_harness_api import (
    MAX_HEADLESS_EVENT_PAGE, AgentRockoHeadlessApi, HeadlessCallerAuthority,
)
from agent_rocko.historical_archive import MAX_HISTORICAL_QUERY_RESULTS, HistoricalArchiveIndex
from agent_rocko.implementation_graph import MAX_IMPLEMENTATION_QUERY_RESULTS, ImplementationGraphIndex
from agent_rocko.mcp_server import _HEADLESS_TOOL_SPECS, MCP_PROTOCOL_VERSIONS, AgentRockoMcpServer


LIMITS = {
    "history.search": ("limit", MAX_HISTORICAL_QUERY_RESULTS),
    "implementation.search": ("limit", MAX_IMPLEMENTATION_QUERY_RESULTS),
    "implementation.describe": ("relation_limit", MAX_IMPLEMENTATION_QUERY_RESULTS),
    "events.page": ("limit", MAX_HEADLESS_EVENT_PAGE),
}


class McpSchemaLimitsTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        store = HarnessEventStore(root / "events.db")
        self.addCleanup(store._wal_holder.close)
        graph = DurableAgentGraphAuthority(
            store, session=SessionIdentity(1, "agent_rocko", "build", "instance", "session"),
            graph_id="graph",
        )
        self.server = AgentRockoMcpServer(AgentRockoHeadlessApi(
            authority=HeadlessCallerAuthority(
                caller_id="reader", allowed_methods=tuple(LIMITS), visible_capsule_ids=(),
                readable_operation_ids=(), controllable_operation_ids=(),
                readable_stream_ids=("session/session",), historical_query_allowed=True,
                implementation_query_allowed=True,
            ),
            agent_graph=graph, event_store=store,
            historical_archive=HistoricalArchiveIndex(store, root / "history.db"),
            implementation_graph=ImplementationGraphIndex(root, root / "implementation.db"),
        ))
        self.request("initialize", {
            "protocolVersion": MCP_PROTOCOL_VERSIONS[0], "capabilities": {},
            "clientInfo": {"name": "schema-test", "version": "1"},
        })

    def request(self, method, params):
        message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        response = json.loads(self.server.handle_json(json.dumps(message)))
        self.assertIn("result", response, response)
        return response["result"]

    def test_listed_limits(self):
        tools = {tool["name"]: tool["inputSchema"] for tool in self.request("tools/list", {})["tools"]}
        for method, (field, maximum) in LIMITS.items():
            with self.subTest(method=method):
                self.assertIn("ar." + method, tools)
                self.assertEqual(tools["ar." + method]["properties"][field]["maximum"], maximum)

    def test_history_search_boundary(self):
        for offset, expected_error in ((0, False), (1, True)):
            with self.subTest(offset=offset):
                result = self.request("tools/call", {
                    "name": "ar.history.search",
                    "arguments": {"query": "example", "limit": MAX_HISTORICAL_QUERY_RESULTS + offset,
                                  "cursor": None, "event_types": []},
                })
                self.assertIs(result["isError"], expected_error, result)


def test_static_schema_limits():
    for method, (field, maximum) in LIMITS.items():
        schema = _HEADLESS_TOOL_SPECS[method][1]
        assert schema["properties"][field]["maximum"] == maximum, method
