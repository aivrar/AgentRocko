"""The account chat sees its running model, its live installation and its own empty notebook."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko import chat_native_turn
from agent_rocko.cli_job_fabric import _run_job
from agent_rocko.gateway_cli_routes import GatewayCliRoutes, PROVIDERS
from agent_rocko.inference_fleet_status import _model_route_statuses
from agent_rocko.model_provider import ModelRoute


def test_primary_call_occupies_one_shared_slot_and_only_its_own_route(tmp_path):
    route = ModelRoute(PROVIDERS["claude_agent_sdk"], "https://claude.ai/agent-sdk", "opus", "remote_allowed",
                       native_cli=True)
    adapter = SimpleNamespace(route=route, harness_profile="worker", effort_sent="high", context_tokens=32768,
                              timeout_seconds=180)
    adapter.bind_mediated = lambda: adapter
    owner = GatewayCliRoutes(tmp_path, installed=lambda transport: True, adapter_factory=lambda *_: adapter)
    fabric = SimpleNamespace(model_route_execution_resolver=SimpleNamespace(cli_routes=owner))
    cli = chat_native_turn.chat_cli(fabric, SimpleNamespace(capsule_id="rocko"), adapter)
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from agent_rocko.mediated_application_services import _available_routes_page

    before = _model_route_statuses(owner.route_statuses())["model-route:cli/claude"]
    from agent_rocko.harness_bootstrap import HarnessBootstrap
    from .test_chat_admission_wait import _lead

    _, _, _, runtime = _lead(tmp_path / "fixed", [])
    runtime.worker = adapter
    adapter.execute = lambda *args: pytest.fail("status must never execute a model")
    resolver = ProductionModelRouteExecutionResolver(HarnessBootstrap(runtime, tmp_path), None)
    resolver.cli_routes = owner

    def running(actual, cancel):
        assert actual is adapter
        rows = resolver.route_statuses()
        fleet = _model_route_statuses(rows)
        choices = _available_routes_page({"routes": rows}, capacity_snapshot=True)
        choice = next(row for row in choices["routes"] if row["route_ref"] == "model-route:worker")
        assert choice["active_calls"] == fleet["model-route:worker"]["active_calls"] == owner.active_calls()
        status = fleet["model-route:cli/claude"]
        assert status["active_invocation_count"] == 0 and status["active_calls"] == []
        assert status["shared_login_active_count"] == 1
        assert status["available_capacity"] == before["available_capacity"] - 1
        assert owner.active_calls() == [{"owner": "rocko", "purpose": "chat reply", "model": "opus",
                                        "route_ref": "model-route:worker"}]
        raise RuntimeError("end the fixture call")

    with pytest.raises(RuntimeError, match="end the fixture call"):
        runtime._begin_route_activity(route, executor=adapter, owner="rocko", purpose="chat reply")
        try:
            _run_job(cli, running, None, owner="rocko", purpose="chat reply")
        finally:
            runtime._end_route_activity(route)
    # A gateway selection remains a distinct route even when its model matches the fixed primary.
    runtime._begin_route_activity(route, executor=owner.executor("model-route:cli/claude"), owner="helper", purpose="review")
    try:
        assert resolver.harness.fixed_route_statuses()[0]["active_calls"] == []
    finally:
        runtime._end_route_activity(route)
    assert not owner.active_calls()
    assert _model_route_statuses(owner.route_statuses())["model-route:cli/claude"] == before


def test_native_prompt_supplies_identity_without_discovery(tmp_path, monkeypatch):
    from agent_rocko.model_provider import ModelMessage, ModelRequest

    monkeypatch.setenv("WSL_DISTRO_NAME", "linbox-Agent_Rocko")
    cli = SimpleNamespace(route=SimpleNamespace(model="opus"))
    view = chat_native_turn._Turn(cli, tmp_path, (tmp_path / "config",), "the installed source", ())
    prompt = chat_native_turn.turn_prompt(ModelRequest("birthday", (ModelMessage("user", "Who are you?"),)),
                                          view, capsule_id="rocko", page_bindings={
                                              "implementation_read": SimpleNamespace(tool_id="application.implementation.read")})
    assert "This turn requested model opus" in prompt
    assert "implementation_read with action self_model and view harness" in prompt
    assert "linbox-Agent_Rocko (WSL_DISTRO_NAME)" in prompt and "capsule_id is rocko" in prompt
    assert "Call listed tools directly" in prompt


def test_account_chat_empty_memory_and_required_read_envelope(tmp_path):
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from agent_rocko.application_services import build_application_service_registry
    from agent_rocko.observability import ObservabilityAuthority, build_observability_application_service_bindings
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from .test_orchestration_workflow import _Scenario
    from .test_chat_own_tools_5a import _composition, _server

    services = build_application_service_registry((
        *build_orchestrator_application_service_bindings(_Scenario(tmp_path / "app").fabric),
        *build_observability_application_service_bindings(ObservabilityAuthority(tmp_path / "obs.db"))))
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko",
                                              recursive_coordination=False, discovery_version=137)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, include_model_discovery=True,
                                             discovery_version=137)
    comp, _, _ = _composition(tmp_path / "runner", registry=registry)
    server = _server(comp, tmp_path)
    for tool in ("application.history.memory_search", "application.orchestrators.read", "application.resources.read"):
        server.call("tool_schema", {"tool_id": tool})
    listed = server._handle(b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}')[0]["result"]["tools"]
    from agent_rocko.chat_tool_server import TRAMPOLINE  # Listed too, for clients that do not refresh the list.
    by_id = {server._bindings[item["name"]].tool_id: item for item in listed if item["name"] != TRAMPOLINE}
    resources = by_id["application.resources.read"]
    assert resources["inputSchema"]["required"] == ["payload"]
    assert '"action":"host"' in resources["inputSchema"]["properties"]["payload"]["description"]
    host, _ = server.call(resources["name"], {"payload": {"action": "host"}})
    assert "linux_distro" in json.loads(host["content"][0]["text"])["result"]["result"]
    memory = by_id["application.history.memory_search"]
    assert "capsule_id" not in memory["inputSchema"]["required"]
    reply, _ = server.call(memory["name"], {})
    result = json.loads(reply["content"][0]["text"])
    assert result["status"] == "succeeded" and result["result"]["result"]["hits"] == []
    denied, _ = server.call(memory["name"], {"capsule_id": "unowned"})
    assert json.loads(denied["content"][0]["text"])["status"] == "failed"
    from agent_rocko.mediated_tool_builtin import mediated_tool_invocation_for_binding
    binding = server._bindings[memory["name"]]
    invocation = mediated_tool_invocation_for_binding(invocation_id="memory-without-capsule",
        operation_id=server.workload.operation_id, workload_id=server.workload.workload_id,
        workload_attempt=server.workload.workload_attempt, tool_id=binding.tool_id, tool_version=binding.tool_version,
        arguments={}, binding=server.routing_binding, lease_id=server.workload.lease_id,
        fencing_token=server.workload.fencing_token, created_at_ns=server._created_at("memory-without-capsule"))
    direct = server.executor.execute(invocation, server.routing_binding)
    assert tuple(direct.result["result"]["hits"]) == ()
    orchestrators = by_id["application.orchestrators.read"]
    assert "payload" in orchestrators["inputSchema"]["required"]
    assert "capsule_id rocko" in orchestrators["inputSchema"]["properties"]["payload"]["description"]
    failed, _ = server.call(orchestrators["name"], {"action": "capsule"})
    assert "missing required fields" in str(failed) and "payload" in str(failed)


def test_native_prompt_and_inspection_facts_are_sized_before_selecting_the_tool_page(tmp_path):
    from .test_chat_own_tools_5a import _composition, _request
    composition, *_ = _composition(tmp_path / "runner")
    runner = composition.runner
    request = _request()
    base = chat_native_turn.first_page(runner, request)[2]
    rendered = chat_native_turn.turn_prompt(request, chat_native_turn._Turn(
        SimpleNamespace(route=SimpleNamespace(model="opus")), tmp_path, (tmp_path / ("path" * 32),),
        "installed source", ()), capsule_id="rocko")
    actual = chat_native_turn.first_page(runner, request, native_prompt=rendered)[2]
    assert actual["estimated_prompt_tokens"] > base["estimated_prompt_tokens"]
