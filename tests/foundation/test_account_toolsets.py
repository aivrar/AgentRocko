"""Account tool dispatch with real JSON-RPC handlers and unsigned stand-in processes."""
import json
import io
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
import subprocess
import sys
import tomllib
from types import SimpleNamespace

import pytest

from agent_rocko import chat_native_turn as chat, cli_job_fabric as fabric, cli_job_runner as jobs
from agent_rocko import claude_sdk_worker, job_tool_bridge, native_cli_provider
from agent_rocko.job_tool_server import _Connection
from agent_rocko.chat_tool_server import ChatToolServer
from agent_rocko.cli_job_sandbox import JobSandbox, TOOLS_BRIDGE
from agent_rocko.cli_job_watch import JobStopped, JobWatch
from agent_rocko.harness_settings import cli_toolset, defaults, normalize_settings
from .test_chat_own_tools_5a import _composition, _request, _NoGrant, _promote, WRITE


AGENTS = ("codex", "claude-sdk", "grok")


LIST = b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n'


def deliver_list(server, request, output):
    # Real server and bridge on a local socket pair (also works on Windows).
    host, bridge = socket.socketpair()
    with host, bridge, ThreadPoolExecutor(2) as pool:
        serving = pool.submit(server._serve, _Connection(host))
        forwarding = pool.submit(job_tool_bridge._to_cli, bridge, output, threading.Lock())
        try:
            bridge.sendall(request.rstrip() + b"\n")
            assert server.catalog_ready.wait(3), "the CLI pipe never received the catalog"
        finally:
            bridge.shutdown(socket.SHUT_WR)
            serving.result(3)
            forwarding.result(3)


@contextmanager
def tunnel(proxy, host):
    client, proxy_socket = socket.socketpair()
    with client, proxy_socket, ThreadPoolExecutor(1) as pool:
        serving = pool.submit(proxy._serve, proxy_socket)
        try:
            client.sendall(f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode())
            client.settimeout(2)
            yield client
        except BaseException:
            proxy.catalog_ready.set()  # Release other fixture threads after a failed assertion.
            raise
        finally:
            client.shutdown(socket.SHUT_RDWR)
            serving.result(22)


@pytest.mark.parametrize("order", ["login_first", "list_first"])
def test_primary_claude_pending_discovery_completes_in_one_session(tmp_path, monkeypatch, stand_in, order):
    import asyncio
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    from agent_rocko.model_provider import ModelRoute

    composition, _, _ = _composition(tmp_path / "authority")
    view = tmp_path / "project"
    view.mkdir()
    monkeypatch.setattr(chat, "_view", lambda *args: (view, (), "the project"))
    gateway = GatewayCliRoutes(tmp_path, installed=lambda _: True)
    route = ModelRoute("anthropic.claude-sdk", "https://claude.ai", "opus", "remote_allowed")
    adapter = SimpleNamespace(provider_name="claude-sdk", route=route, harness_profile="worker",
        reasoning_effort="high", effort_sent="high", timeout_seconds=180, context_tokens=32768,
        login_environment_name=None, environment={}, executable=sys.executable, process_group_recovery_supported=True)
    adapter.bind_mediated = lambda: SimpleNamespace(**vars(adapter))
    gateway.bind_primary(adapter)
    composition.runner.provider = adapter
    rows, sessions, activity = [], [], []
    host = SimpleNamespace(state_root=tmp_path, operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)),
                           account_tool_startup=SimpleNamespace(first_use=lambda _: (True, order == "login_first")),
                           model_route_execution_resolver=SimpleNamespace(cli_routes=gateway))
    monkeypatch.setattr(ChatToolServer, "start", lambda server: sessions.append(server))

    def launch(command, *, on_stdout_line, **kwargs):
        assert "--chat-tools" in command and command[command.index("--effort") + 1] == "high"
        status = kwargs["sandbox"].job_root / "run/bridge.status"
        status.write_bytes(b"worker origin 1000000000\nworker sdk_imported @1500000000\n")
        class Init: pass
        class Stream:
            event = {"type": "message_start"}
        async def query(*, prompt, options):
            init = Init()
            init.subtype, init.data = "init", {"mcp_servers": [{"name": "ar", "status": "pending"}]}
            yield init
            proxy = kwargs["watch"].proxy
            upstream, vendor = socket.socketpair()
            # Replace only the public upstream. CONNECT parsing, both gates, and MCP delivery run normally.
            def connect(host, port):
                assert port == 443 and proxy._host_allowed(host)
                return upstream.dup(), "fixture", None
            monkeypatch.setattr(proxy, "_connect", connect)
            def login():
                with tunnel(proxy, "platform.claude.com") as client:
                    assert b"200 Connection established" in client.recv(128)
            output = io.BytesIO()
            with upstream, vendor, tunnel(proxy, "api.anthropic.com") as model:
                vendor.shutdown(socket.SHUT_WR)
                if order == "login_first":
                    login()
                model.settimeout(.1)
                with pytest.raises(TimeoutError):
                    model.recv(128)
                deliver_list(sessions[-1], LIST, output)
                kwargs["watch"].check()
                model.settimeout(2)
                assert b"200 Connection established" in model.recv(128)
                if order == "list_first":
                    login()
            tools = json.loads(output.getvalue())
            assert any(tool["name"] == "tool_schema" for tool in tools["result"]["tools"])
            yield Stream()
            yield SimpleNamespace(result="answered", subtype="success", terminal_reason="end_turn",
                                  is_error=False, num_turns=1, usage={})
        sdk = SimpleNamespace(query=query, ClaudeAgentOptions=SimpleNamespace, HookMatcher=SimpleNamespace, StreamEvent=Stream,
                              AssistantMessage=(), SystemMessage=Init, ResultMessage=SimpleNamespace)
        monkeypatch.setattr(claude_sdk_worker, "job_line",
            lambda **fields: on_stdout_line(json.dumps({"type": "job", **fields}).encode()))
        asyncio.run(claude_sdk_worker.run_job("hi", model="opus", effort="high", max_output_tokens=32000,
            timeout_seconds=30, proxy_port=3128, internet=False, sdk=sdk, chat_tools="/usr/bin/python3",
            catalog_permits=lambda action, at_ns: sessions[-1]._worker_permit(f"{action} {at_ns}".encode())))
        return native_cli_provider._CapturedProcess(0, b"", b"", (), 1, 2, 1, 2)

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", launch)
    request = _request()
    with gateway.master_turn(adapter, "rocko"):
        outcome = chat.own_tools_turn(host, SimpleNamespace(capsule_id="rocko"), request.request_id, request,
                                      composition, on_stream_event=activity.append)
    assert outcome is not None and outcome.final_result.content.splitlines()[0] == "answered", rows
    assert [row["event_type"] for row in rows] == ["orchestrator.chat.own_tools_turn"]
    assert len(sessions) == 1 and sessions[0].catalog_ready.is_set()
    assert rows[0]["details"]["discovery_stage"] == "list_delivered"
    assert rows[0]["details"]["worker_stage_ms"] == {"sdk_imported": 500}
    assert "worker_stall_stack" not in rows[0]["details"]
    startup = [ev.activity["label"] for ev in activity if ev.activity["activity_id"] == "account-tool-startup"]
    assert startup == (["Starting Claude's tools (first use after start)...", "Claude's tools are ready."]
                       if order == "login_first" else [])
    assert rows[0]["details"]["proxy_discovery"]["held"] == {"model": 1}

# This process can only exchange JSON on its pipes. The parent directly drives the same MCP handler
# that owns the Unix socket on Linux. Each provider has a distinct command and event protocol.
FAKE = """
import json, sys
provider, answer = sys.argv[1:]
print(json.dumps({"jsonrpc":"2.0","id":1,"method":"tools/list"}), flush=True)
tools = json.loads(input())["result"]["tools"]
assert "tool_schema" in [t["name"] for t in tools]
print(json.dumps({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{
    "name":"tool_schema","arguments":{"tool_id":"tool.schema"}}}), flush=True)
assert not json.loads(input())["result"]["isError"]
if provider == "codex":
    row = {"type":"item.completed","item":{"id":"r","type":"agent_message","text":answer}}
elif provider == "grok":
    row = {"type":"text","data":answer}
else:
    row = {"type":"job","event":"result","text":answer}
print(json.dumps(row))
"""


@pytest.fixture
def stand_in(monkeypatch, installed_cli_programs):
    if sys.platform == "win32":
        # The fake process uses pipes. Done records normally use a Linux no-follow file descriptor.
        monkeypatch.setattr("agent_rocko.chat_tool_server.write_done", lambda *args: None)
        # This stand-in drives the bridge over pipes; only the installed Linux launcher opens the stderr FIFO.
        monkeypatch.setattr("agent_rocko.cli_job_sandbox.BridgeStderr",
                            lambda path: SimpleNamespace(close=lambda: None, summary=lambda: {}))
    # Select the SDK entry point used by published Codex routes. Its thread flags are checked by
    # test_account_sdk_release against the SDK interface.
    runtime = SimpleNamespace(execution=lambda: nullcontext((Path(sys.executable), Path(sys.executable))),
                              note_served=lambda exe: None)
    monkeypatch.setattr("agent_rocko.codex_sdk_provider.selected_sdk",
                        lambda adapter: runtime if adapter.provider_name == "codex" else None)
    servers = []
    launched = []
    monkeypatch.setattr(JobSandbox, "available", staticmethod(lambda: True))
    monkeypatch.setattr(jobs, "job_tools_python", lambda: "/usr/bin/python3")
    monkeypatch.setattr(jobs, "proxy_socket_fits", lambda root: True)
    monkeypatch.setattr(jobs.JobProxy, "start", lambda self: None)
    monkeypatch.setattr(ChatToolServer, "start", lambda self: servers.append(self))
    monkeypatch.setattr(jobs, "read_job_copy_record", lambda folder: {"base": "base"})
    monkeypatch.setattr(jobs, "job_diff", lambda *a, **kw: {"base": "base", "patch_bytes": 0})
    monkeypatch.setattr(jobs, "learned_job_window", lambda *a: (None, "start"))

    def launch(command, *, sandbox, on_stdout_line, **kwargs):
        provider = sandbox.provider
        readonly = sandbox.read_only_copy
        traced = sandbox.trace_bridge
        expected_args = (["/run/ar-job/bridge-launch"] if traced else []) + ["-I", TOOLS_BRIDGE]
        expected_command = "/bin/sh" if traced else "/usr/bin/python3"
        assert sandbox.job_tools and sandbox.login_file is None
        if provider == "codex":
            table = tomllib.loads(next(v for v in command if v.startswith("mcp_servers=")))
            assert table["mcp_servers"]["ar"]["args"] == expected_args
            assert table["mcp_servers"]["ar"]["command"] == expected_command
            from agent_rocko.codex_sdk_worker import BASE_CONFIG
            assert "features.multi_agent=false" in BASE_CONFIG and any(v.endswith("codex_sdk_worker.py") for v in command)
            assert ("features.shell_tool=false" in command) == readonly
        elif provider == "grok":
            table = tomllib.loads((sandbox.job_root / "etc/grok/config.toml").read_text())
            assert table["mcp_servers"]["ar"]["args"] == expected_args
            assert table["mcp_servers"]["ar"]["command"] == expected_command
            assert "--no-subagents" in command and "--no-memory" in command
            denied = command[command.index("--disallowed-tools") + 1].split(",")
            assert ("bash" in denied) == readonly and "read_file" not in denied and "Bash" not in denied
        else:
            bridge = command[-1]
            opts = claude_sdk_worker.job_options(SimpleNamespace(ClaudeAgentOptions=dict),
                model="test", effort="low", max_output_tokens=50, timeout_seconds=20, proxy_port=3128,
                internet=False, cli_path=None, read_only=readonly,
                **{"chat_tools" if "--chat-tools" in command else "job_tools": bridge})
            assert opts["mcp_servers"]["ar"]["args"] == expected_args
            assert opts["mcp_servers"]["ar"]["command"] == expected_command
            assert "mcp__ar" in opts["allowed_tools"] and ("Bash" in opts["allowed_tools"]) != readonly
            assert set(("Task", "Agent")) <= set(opts["disallowed_tools"])
            assert "no-session-persistence" in opts["extra_args"] and opts["env"]["DISABLE_COMPACT"] == "1"
        launched.append((provider, readonly, kwargs["watch"].master_discovery))
        server = servers[-1]
        assert kwargs["watch"].proxy.catalog_ready is server.catalog_ready
        assert kwargs["watch"].proxy.mode == "allowlist"
        answer = "finished"
        if (sandbox.job_root / "tmp" / "ar-candidate.patch").exists():
            answer = json.dumps({"verdict": "approved", "summary": "Read the copy.",
                                 "blocking_findings": [], "suggested_tasks": []})
        with subprocess.Popen([sys.executable, "-I", "-c", FAKE, provider, answer], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=sandbox.copy) as proc:
            for _ in range(2):
                request = proc.stdout.readline()
                assert request
                if json.loads(request)["method"] == "tools/list":
                    deliver_list(server, request, proc.stdin)
                    assert server._worker_permit(f"prompt {time.monotonic_ns()}".encode())
                else:
                    reply = server._handle(request)[0]
                    proc.stdin.write(json.dumps(reply).encode() + b"\n")
                    proc.stdin.flush()
            out, err = proc.communicate(timeout=10)
            assert proc.returncode == 0, err.decode()
            on_stdout_line(out)
        return native_cli_provider._CapturedProcess(0, out, err, (), 1, 2, 1, 2)

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", launch)
    return launched


@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("role", ["chat", "sub_orchestrator", "worker", "reviewer", "author"])
def test_scoped_tool_server_and_native_process(tmp_path, monkeypatch, stand_in, agent, role):
    from .test_start_change import CORE_SYSTEM_PROMPT, _chat_binding
    from agent_rocko.harness_routing import default_harness_routing_policy
    phases = {"worker": fabric.EDIT_PHASE, "reviewer": "operation.repository-tool.reviewer",
              "author": fabric.SELF_BUILD_AUTHOR_PHASE}
    capsule_id = {"chat": "rocko", "sub_orchestrator": "sub"}.get(role, role)
    binding = default_harness_routing_policy().bind(phases.get(role, "chat"), _chat_binding().route,
                                                   core_system_prompt=CORE_SYSTEM_PROMPT)
    composition, _, _ = _composition(tmp_path / "authority", binding=binding, principal_id="capsule/"+capsule_id,
                                     effects=frozenset() if role == "reviewer" else None)
    request = _request()
    folder = tmp_path / "project"
    folder.mkdir()
    adapter = SimpleNamespace(provider_name=agent, executable=sys.executable,
        login_environment_name=None, environment={}, reasoning_effort="low", route=composition.runner.provider.route,
        process_group_recovery_supported=True)
    statuses = []
    owner = SimpleNamespace(root=tmp_path, note_tool_status=lambda *args: statuses.append(args))
    cli = SimpleNamespace(adapter=adapter, row={"id": agent}, owner=owner,
        route=adapter.route, run_job=lambda job, cancellation=None: job(adapter, cancellation))
    capsule = SimpleNamespace(capsule_id=capsule_id)
    if role in ("chat", "sub_orchestrator"):
        monkeypatch.setattr(chat, "chat_cli", lambda *args: cli)
        monkeypatch.setattr(chat, "_view", lambda *args: (folder, (), "the project"))
        host = SimpleNamespace(state_root=tmp_path, operation_log=SimpleNamespace(emit=lambda **kw: None))
        result = chat.own_tools_turn(host, capsule, request.request_id, request, composition)
        assert result is not None and result.final_result.content.startswith("finished"), statuses
    else:
        # Exercise the actual worker capture, reviewer judgment and author seal dispatch. Only the
        # project store, Linux marker lock and host seal are replaced at their boundaries.
        monkeypatch.setattr(fabric, "cli_route_executor", lambda executor: executor)
        if sys.platform == "win32":
            monkeypatch.setattr(fabric, "_record_at_start", lambda *args: {"runs": []})
            monkeypatch.setattr(fabric, "_begin_run", lambda area, state, run: state["runs"].append(run))
            monkeypatch.setattr(fabric, "_end_run", lambda *args: None)
        monkeypatch.setattr(fabric, "_cache_root", lambda cli: tmp_path / "cache")
        monkeypatch.setattr(fabric, "_copy_parts_of", lambda outcome: {})
        monkeypatch.setattr(fabric, "_project_source", lambda *args: (folder, "git"))
        monkeypatch.setattr(fabric, "_project_lay", lambda *args: None)
        monkeypatch.setattr(jobs, "make_job_copy", lambda project, dest, **kwargs: (dest.mkdir() or dest))
        monkeypatch.setattr(fabric, "_save_copy_start", lambda *args: None)
        monkeypatch.setattr(fabric, "_candidate", lambda *args: (b"", []))
        task = {"state": "active", "options": {"experiment_id": "project", "editable_paths": ["app.py"]}}
        host = SimpleNamespace(workspace_experiments=None, implementation_graph=None,
            self_build=SimpleNamespace(assembler=object()),
            task_workspace_authority=SimpleNamespace(assignment_context=lambda *args: task))
        kwargs = dict(executor=cli, capsule_id=capsule.capsule_id, request=request, prompt="Read the assignment")
        if role == "reviewer":
            def run(make):
                return fabric.run_reviewer(host, **kwargs, workload_id="review", worker_experiment_id="project",
                    plan_sha256="a"*64, evidence_sha256=["b"*64], worker_ids=["edit"], test_files={}, server_factory=make)
        elif role == "worker":
            captured = []
            monkeypatch.setattr(fabric, "capture", lambda *args, **kwargs: (
                captured.append(kwargs) or {"included": [], "outside": []}))
            def run(make):
                return fabric.run_worker(host, **kwargs, spec={"workload_id": "edit"}, workspace_task=task,
                    workflow_context={"original_request": {"origin": "fixture"}}, server_factory=make)
        else:
            monkeypatch.setattr("agent_rocko.self_build_workspace.self_build_index_problem", lambda graph: None)
            monkeypatch.setattr(fabric, "make_self_build_copy", lambda assembler, dest, **kw: (
                dest.mkdir() or {"tree_sha256": "a"*64}))
            monkeypatch.setattr(fabric, "_nothing_written", lambda *args: False)
            monkeypatch.setattr(fabric, "_seal_author", lambda *args, **kwargs: "sealed-fixture")
            context = SimpleNamespace(workload=SimpleNamespace(request=SimpleNamespace(workload_id="author")))
            def run(make):
                return fabric.run_self_build_author(host, **kwargs, spec={"workload_id": "author"},
                    job_context=(context, composition.runner.routing_binding), server_factory=make)
        mode = fabric.toolset_for(cli, role)
        result, effective = fabric.run_step_with_toolset(cli, composition, capsule.capsule_id, request, mode, run, None, None)
        assert effective == "both", statuses
        if role == "reviewer":
            assert json.loads(result.content)["verdict"] == "approved"
        elif role == "worker":
            assert len(captured) == 1 and "finished" in result.content
        else:
            assert json.loads(result.content)["candidate_id"] == "sealed-fixture"
    # The master chat waits on its startup stages (master discovery); Grok runs no startup hooks (Grok 1.0.97).
    assert stand_in == [(agent, role in ("chat", "sub_orchestrator", "reviewer"), role == "chat" and agent != "grok")]


@pytest.mark.parametrize("agent", AGENTS)
def test_visible_sandbox_and_bridge_fallback(tmp_path, monkeypatch, agent):
    composition, _, _ = _composition(tmp_path / "run")
    statuses = []
    cli = SimpleNamespace(adapter=SimpleNamespace(provider_name=agent, process_group_recovery_supported=True),
        row={"id": agent}, owner=SimpleNamespace(root=tmp_path, note_tool_status=lambda *args: statuses.append(args)))
    monkeypatch.setattr(chat, "chat_cli", lambda *args: cli)
    monkeypatch.setattr(fabric, "cli_route_executor", lambda route: route)
    host = SimpleNamespace(operation_log=SimpleNamespace(emit=lambda **kwargs: None))
    request, capsule = _request(), SimpleNamespace(capsule_id="rocko")
    chat.note_missing_catalog(host, capsule, request.request_id, cli)
    assert statuses[-1][0:2] == (agent, "none") and "catalog" in statuses[-1][2]
    for has_box, reason in [(False, "sandbox"), (True, "bridge")]:
        monkeypatch.setattr(JobSandbox, "available", staticmethod(lambda: has_box))
        monkeypatch.setattr(jobs, "job_tools_python", lambda: None)
        assert chat.own_tools_turn(host, capsule, request.request_id, request, composition) is None
        assert statuses[-1][0:2] == (agent, "ar") and reason in statuses[-1][2]
        assert fabric.own_tools_step(host, cli, capsule_id="w", role="worker", spec={}) == ("ar", cli)
        assert statuses[-1][0:2] == (agent, "ar") and reason in statuses[-1][2].lower()


def test_unpublished_account_still_honors_ar_tools_off(tmp_path):
    from agent_rocko.harness_settings import HarnessSettingsStore, defaults
    host = SimpleNamespace(state_root=tmp_path)
    cli = SimpleNamespace(provider_name="codex")
    HarnessSettingsStore(tmp_path).save({**defaults(), "cli_tools": {"codex": "own"}}, expected_revision=0,
                                        command_id="own", actor_id="operator")
    assert fabric.own_tools_step(host, cli, capsule_id="worker", role="worker", spec={}) == ("none", cli)
    assert fabric.unpublished_account_tools(host, cli, "chat", "rocko") == "none"


def test_legacy_and_shared_settings():
    for agent in AGENTS:
        for role in ("chat", "worker", "reviewer", "author"):
            assert cli_toolset({}, agent, role) == "both"
        old = {"rocko_cli_own_tools": False, "cli_worker_tools": "own", "cli_reviewer_tools": "ar",
               "cli_worker_tools_routes": {"login": "ar"}, "cli_self_build_job": False}
        assert [cli_toolset(old, agent, role) for role in ("chat", "worker", "reviewer", "author")] == [
            "ar", "both" if agent == "claude-sdk" else "own", "ar", "ar"]
        assert cli_toolset({"rocko_cli_own_tools": True}, agent, "chat") == ("both" if agent == "claude-sdk" else "ar")
        assert cli_toolset({"cli_reviewer_tools": "own"}, agent, "reviewer") == "own"
        assert cli_toolset(old, agent, "worker", "login") == "ar"
    saved = normalize_settings({**defaults(), "cli_tools": {"all": "none", "grok": "own"}})
    assert cli_toolset(saved, "claude-sdk", "worker") == "none" and cli_toolset(saved, "grok", "chat") == "own"
    assert cli_toolset({"cli_job_tools_codex": False}, "codex", "worker") == "own"


def test_another_agent_stops_the_watch(monkeypatch):
    watch = JobWatch(provider="codex")
    monkeypatch.setattr(watch, "_agent_program", lambda pid: "codex" if pid != 2 else "codex_sdk_worker.py")
    watch._check_agents([1, 2])
    assert watch.pending is None
    watch._check_agents([1, 2, 3])
    with pytest.raises(JobStopped, match="second agent"):
        watch.named_stop()

def test_unattended_step_refuses_a_card_without_waiting(tmp_path):
    composition, calls, _ = _composition(tmp_path / "authority", authority=_NoGrant())
    make = fabric.step_tool_server(composition, "worker", _request())
    server = make(tmp_path / "socket", tmp_path, 1)
    reply, _ = server.call(_promote(server), WRITE)
    assert reply["isError"] and server.counts["needs_card"] == 1
    assert calls == [] and composition.control.pending() == ()


def test_ungranted_tool_is_absent_from_discovery_and_schema():
    from .test_chat_own_tools_5a import _services, _chat_binding, START_CHANGE_DISCOVERY
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    catalog = application_service_tool_catalog(_services([]), principal_id="capsule/rocko",
        recursive_coordination=False, discovery_version=START_CHANGE_DISCOVERY)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, include_model_discovery=True,
        discovery_version=START_CHANGE_DISCOVERY, granted_effects=frozenset())
    visible = {row["tool_id"] for row in registry.manifest(_chat_binding())["tools"]}
    assert "application.workspaces.manage" not in visible and "application.workspaces.read" in visible
    assert "application.workspaces.manage" not in registry._entries


def test_bridge_deadline_stops_before_an_unchecked_connection():
    import threading
    ready = threading.Event()
    watch = JobWatch(proxy=SimpleNamespace(catalog_ready=ready))
    watch.catalog_deadline = watch.clock() - 1
    with pytest.raises(JobStopped, match="load AR's tool catalog"):
        watch.check()

@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("check", ["cli_finished", "list_undelivered", "response_before_list"])
def test_cli_that_ignores_the_server_falls_back_on_its_own_route(tmp_path, monkeypatch, agent, stand_in, check):
    composition, _, _ = _composition(tmp_path / "authority")
    rows = []
    folder = tmp_path / "view"
    folder.mkdir()
    adapter = SimpleNamespace(provider_name=agent, executable=sys.executable, reasoning_effort="low",
        process_group_recovery_supported=True, environment={}, login_environment_name=None, route=composition.runner.provider.route)
    owner = SimpleNamespace(root=tmp_path, note_tool_status=lambda *args: rows.append(args))
    cli = SimpleNamespace(owner=owner, row={"id": agent}, adapter=adapter, route=adapter.route,
                          run_job=lambda job, cancellation=None: job(adapter, cancellation))
    monkeypatch.setattr(chat, "chat_cli", lambda *args: cli)
    monkeypatch.setattr(chat, "_view", lambda *args: (folder, (), "the project"))
    servers = []
    monkeypatch.setattr(ChatToolServer, "start", lambda server: servers.append(server))
    def ignores_server(*args, sandbox, **kwargs):
        if check == "response_before_list":
            began = time.monotonic_ns()
            event = {"codex": {"type": "item.completed", "item": {"type": "agent_message", "text": "too soon"}},
                     "claude-sdk": {"type": "job", "event": "result", "text": "too soon"},
                     "grok": {"type": "text", "data": "too soon"}}[agent]
            if agent == "grok":
                # Grok runs no startup hooks, so no worker permit guards it: the list's delivery is its admission,
                # and an answer before it is the stop.
                assert not servers[-1].guard_inference and not servers[-1].catalog_ready.is_set()
            else:
                deliver_list(servers[-1], LIST, io.BytesIO())
                assert not servers[-1]._worker_permit(f"stream {began}".encode())
            kwargs["on_stdout_line"](json.dumps(event).encode())  # Guarded agents: drained only after delivery.
        if check == "list_undelivered":
            class ClosedPipe(io.BytesIO):
                def flush(self):
                    raise BrokenPipeError()
            host, bridge = socket.socketpair()
            server = servers[-1]
            with host, bridge, ThreadPoolExecutor(1) as pool:
                serving = pool.submit(server._serve, _Connection(host))
                bridge.sendall(LIST)
                with pytest.raises(BrokenPipeError):
                    job_tool_bridge._to_cli(bridge, ClosedPipe(), threading.Lock())
                bridge.shutdown(socket.SHUT_RDWR)
                serving.result(3)
            assert not server.catalog_ready.is_set()
            kwargs["watch"].check()
        proc = subprocess.run([sys.executable, "-I", "-c", "pass"], cwd=sandbox.copy, capture_output=True, timeout=10)
        return native_cli_provider._CapturedProcess(proc.returncode, proc.stdout, proc.stderr, (), 1, 2, 1, 2)
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", ignores_server)
    captured = []
    graph = composition.executor.operation_graph
    host = SimpleNamespace(state_root=tmp_path, operation_log=SimpleNamespace(emit=lambda **kw: captured.append(kw)),
        event_store=graph.event_store, _retained_capsule=lambda _: SimpleNamespace(session=graph.session))
    request = _request()
    assert chat.own_tools_turn(host, SimpleNamespace(capsule_id="rocko"), request.request_id, request, composition) is None
    assert rows[-1][:2] == (agent, "ar") and "tool list" in rows[-1][2]
    details = next(row["details"] for row in captured if row["event_type"] == chat.FALLBACK_ROW)
    assert details["reason"] == "server_refused" and details["check"] == check
    assert details["proxy_discovery"]["held"] == {}
    if check == "list_undelivered":
        assert details["discovery_stage"] == check
    reply = chat.present_reply(host, "rocko", SimpleNamespace(request_id=request.request_id,
                                                              as_dict=lambda: {"result": {"content": "Answer"}}))
    name = {"codex": "Codex", "claude-sdk": "Claude", "grok": "Grok"}[agent]
    assert reply["tool_fallback"] == (f"Used Agent Rocko's own tools for this reply because {name}'s tool session "
                                      f"could not start: {details['cause']}. Discarded 1 native attempt.")
    # A new composition for an approved card/retry consults the durable route before dispatch.
    assert chat.own_tools_turn(host, SimpleNamespace(capsule_id="rocko"), request.request_id, request, composition) is None
    assert len(servers) == 1
    assert reply["result"]["content"] == "Answer"
    from agent_rocko.gateway_cli_routes import GatewayCliRoutes
    cli.owner = GatewayCliRoutes(tmp_path, installed=lambda transport: True)
    cli.row["id"] = "claude" if agent == "claude-sdk" else agent
    result, mode = fabric.run_step_with_toolset(cli, composition, "worker", request, "both",
        lambda make: fabric.run_read_only_step(host, cli, SimpleNamespace(capsule_id="worker"), request, make, None),
        None, None)
    assert result is None and mode == "ar"
    status = next(row for row in cli.owner.route_statuses() if row["route_ref"].endswith("/"+cli.row["id"]))
    assert status["cli_tools"]["mode"] == "ar" and "tool list" in status["cli_tools"]["reason"]


def test_fallback_continues_when_notice_write_fails(tmp_path, monkeypatch):
    import sqlite3
    comp, _, _ = _composition(tmp_path / "authority")
    graph = comp.executor.operation_graph
    rows = []
    host = SimpleNamespace(event_store=graph.event_store,
        operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)),
        _retained_capsule=lambda _: SimpleNamespace(session=graph.session))
    def fail(**kwargs):
        raise sqlite3.OperationalError("unpublished SQLite details")
    monkeypatch.setattr(graph.event_store, "append_command", fail)
    notice = chat._fallback(host, "rocko", "write-failure", "no_view", provider="claude-sdk")
    assert "Used Agent Rocko's own tools" in notice
    assert [row["event_type"] for row in rows] == [chat.FALLBACK_ROW, "orchestrator.chat.fallback_notice_failed"]
    assert "unpublished SQLite details" not in str(rows)


def test_old_operation_stops_before_dispatch():
    from agent_rocko.orchestrator_fabric import OrchestratorFabric
    host = SimpleNamespace(resource_broker=object(), harness=SimpleNamespace(runtime=SimpleNamespace(
        routing_policy=SimpleNamespace(version="2.161.0"))), _operation_authority=lambda name: None,
        _operation_plan=lambda name: {"schema_version": 2})
    with pytest.raises(ValueError, match="saved under an earlier tool policy"):
        OrchestratorFabric.run_operation(host, operation_id="old", run_id="resumed", max_workers=1)


def test_rpc_call_retransmission_joins_and_restart_uses_new_receipt(tmp_path, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from .test_chat_own_tools_5a import _server
    composition, _, _ = _composition(tmp_path / "authority")
    server = _server(composition, tmp_path)
    params = {"name": "tool_schema", "arguments": {"tool_id": "tool.schema"}}
    def wire(id_, arguments):
        return json.dumps({"jsonrpc": "2.0", "id": id_, "method": "tools/call", "params": arguments}).encode()
    entered, release = threading.Event(), threading.Event()
    first_call = server._call
    receipts = []
    def held(*args, rpc_id):
        receipts.append(rpc_id)
        entered.set()
        assert release.wait(10)
        return first_call(*args, rpc_id=rpc_id)
    monkeypatch.setattr(server, "_call", held)
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(server._handle, wire(8, params))
        assert entered.wait(10)
        retry = pool.submit(server._handle, wire(8, params))
        release.set()
        assert first.result() == retry.result() == server._handle(wire(8, params))
    assert len(receipts) == server.counts["calls"] == 1
    other = {**params, "arguments": {"tool_id": "tool.catalog.page"}}
    assert "error" in server._handle(wire(8, other))[0]
    restarted = _server(composition, tmp_path)
    assert "result" in restarted._handle(wire(8, other))[0]
    assert restarted.counts["calls"] == 1 and not restarted.counts["replayed"]


def test_job_watch_uses_installed_paths_not_project_script_names(tmp_path, monkeypatch):
    proc = tmp_path / "44"
    proc.mkdir()
    installed = tmp_path / "installed" / "grok.js"
    watch = JobWatch(proc_root=str(tmp_path), agent_programs=((str(installed), "grok"),))
    monkeypatch.setattr("os.readlink", lambda path: str(tmp_path / "bin" / "node") if str(path).endswith("exe") else str(tmp_path))
    for script in (tmp_path / "grok.js", tmp_path / "codex_test.py", installed):
        (proc / "cmdline").write_bytes(b"node\0"+str(script).encode()+b"\0")
        assert watch._agent_program(44) == ("grok" if script == installed else None)


@pytest.mark.skipif(sys.platform != "linux", reason="requires the real Linux job sandbox")
def test_real_sandbox_catalog_view_and_start_fallback(monkeypatch, installed_cli_programs):
    """Run under AR's Linux service account with bwrap; no vendor executable, login or public network."""
    assert installed_cli_programs.is_dir() and not installed_cli_programs.is_relative_to("/mnt")
    assert JobSandbox.available(), "Install the supported Linux job sandbox before running its boundary test"
    tmp_path = installed_cli_programs / "case"
    state = tmp_path / "state"
    copy = state / "copy"
    copy.mkdir(parents=True)
    (copy / "visible").write_text("assigned")
    (state / "private").write_text("hidden")
    monkeypatch.setenv("AR_STATE_ROOT", str(state))
    binary = tmp_path / "program" / "bin" / "stand-in"
    binary.parent.mkdir(parents=True)
    # Speak the real client's stdio protocol from within bwrap, including tools/list.
    python = jobs.job_tools_python()
    assert python, "The Linux sandbox needs a system python3 under /usr"
    binary.write_text(f"#!{python}\n" + """
import errno, json, pathlib, subprocess, sys
p = pathlib.Path
assert p("visible").read_text() == "assigned"
try:
    p("forbidden").write_text("bad")
except OSError as exc:
    assert exc.errno in (errno.EROFS, errno.EACCES)
else:
    raise AssertionError("review copy was writable")
assert not p(STATE).is_file() and not p(PACKAGE).is_file()
assert not any(p("/usr/local/lib").glob("python*/*-packages/agent_rocko/__init__.py"))
with subprocess.Popen([sys.executable,"-I","/run/ar-job/tools-bridge.py"], stdin=subprocess.PIPE,
                      stdout=subprocess.PIPE, text=True) as bridge:
    bridge.stdin.write(json.dumps({"jsonrpc":"2.0","id":1,"method":"tools/list"})+"\\n")
    bridge.stdin.flush()
    assert "tool_schema" in {tool["name"] for tool in json.loads(bridge.stdout.readline())["result"]["tools"]}
    subprocess.run([sys.executable, "-I", "/run/ar-job/tools-bridge.py", "--prompt"], check=True)
    bridge.stdin.close()
    assert bridge.wait(timeout=10) == 0
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"boundary verified"}}))
""".replace("STATE", repr(str(state / "private"))).replace("PACKAGE", repr(str(Path(jobs.__file__).with_name("__init__.py")))))
    binary.chmod(0o755)
    composition, _, _ = _composition(tmp_path / "authority")
    adapter = SimpleNamespace(provider_name="codex", executable=str(binary), login_environment_name=None,
        process_group_recovery_supported=True, environment={}, route=composition.runner.provider.route)
    statuses = []
    cli = SimpleNamespace(adapter=adapter, row={"id":"codex"}, owner=SimpleNamespace(root=state,
        note_tool_status=lambda *args: statuses.append(args)), run_job=lambda fn, cancellation=None: fn(adapter, cancellation))
    def run(folder):
        def launch(make):
            return fabric._run_job(cli, lambda actual, cancel: jobs.run_cli_job(actual, copy=copy, prompt="Check the view",
                job_root=tmp_path/folder, settings=jobs.JobSettings(internet=False), view_only=True, chat_tools=make), None)
        return fabric.run_step_with_toolset(cli, composition, "reviewer", _request(), "both", launch, None, None)
    # An agent installed in /usr/bin has /usr as its program root. Rebinding it
    # after the masks would expose the installed package again.
    system_box = JobSandbox(provider="codex", copy=copy, job_root=tmp_path/"layout", program_paths=(Path("/usr"),))
    prefix = system_box.bwrap_prefix()
    assert sum(prefix[i:i+3] == ["--ro-bind", "/usr", "/usr"] for i in range(len(prefix))) == 1
    outcome, mode = run("j1")
    assert mode == "both" and outcome.ok and outcome.final_text == "boundary verified", statuses
    assert not (copy/"forbidden").exists()
    # A private project view and an executable installation have separate mount rules.
    with monkeypatch.context() as mounted:
        protected = jobs._protected_paths
        mounted.setattr(jobs, "_protected_paths", lambda login: (*protected(login), state))
        assert run("project")[1] == "both"
        mounted.setattr(jobs, "_protected_paths", lambda login: (*protected(login), binary.parent.parent))
        assert run("program") == (None, "ar")
        assert "program folder overlaps a protected place" in statuses[-1][2]
    with monkeypatch.context() as broken:
        arguments = JobSandbox.gate_arguments
        def unreachable(box):
            values = list(arguments(box))
            values[values.index("--tool-socket") + 1] = "/run/ar-job/missing.sock"
            return values
        broken.setattr(JobSandbox, "gate_arguments", unreachable)
        assert run("no-socket") == (None, "ar")
        assert "socket is unreachable" in statuses[-1][2]
    # A real bwrap process refuses this switch before starting the stand-in.
    prefix = JobSandbox.bwrap_prefix
    monkeypatch.setattr(JobSandbox, "bwrap_prefix", lambda self, **kwargs:
                        [prefix(self, **kwargs)[0], "--ar-invalid"])
    assert run("j2") == (None, "ar")
    assert statuses[-1][1] == "ar" and statuses[-1][2]

@pytest.mark.parametrize("problem", ["cli_start_failed", "cli_permission_denied"])
def test_prelaunch_failure_falls_back_without_executing_a_tool(tmp_path, monkeypatch, stand_in, problem):
    from agent_rocko.model_provider import ModelProviderError
    comp, calls, _ = _composition(tmp_path / "authority")
    statuses = []
    cli = SimpleNamespace(adapter=SimpleNamespace(provider_name="codex", executable=sys.executable,
        login_environment_name=None, process_group_recovery_supported=True, environment={},
        route=comp.runner.provider.route), row={"id":"codex"}, owner=SimpleNamespace(root=tmp_path,
        note_tool_status=lambda *args: statuses.append(args)))
    cli.run_job = lambda fn, cancellation=None: fn(cli.adapter, cancellation)
    def fail(*a, **kw):
        raise ModelProviderError(problem, "Test launch refused")
    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", fail)
    host = SimpleNamespace(state_root=tmp_path)
    result = fabric.run_step_with_toolset(cli, comp, "worker", _request(), "both",
        lambda make: fabric.run_read_only_step(host, cli, SimpleNamespace(capsule_id="worker"), _request(), make, None),
        None, None)
    assert result == (None,"ar") and not calls and problem in statuses[-1][2]

@pytest.mark.parametrize("setting,grant,allowed", [(True, True, True), (False, True, False), (True, False, False)])
def test_public_web_needs_both_the_permission_and_the_internet_setting(monkeypatch, setting, grant, allowed):
    cli = SimpleNamespace(adapter=SimpleNamespace(provider_name="grok"))
    monkeypatch.setattr(fabric, "_settings", lambda _: {"cli_job_internet": setting})
    assert fabric._job_settings(cli, public_web=grant).internet is allowed


def test_legacy_markerless_run_and_prelaunch_cleanup(tmp_path):
    area = tmp_path / "jobs" / "experiment" / "step"
    area.mkdir(parents=True)
    old = {"run": 1, "ended": False, "provider": "codex", "job_root": str(area / "old")}
    fabric._write_state(area, {"runs": [old]})
    state = fabric._read_state(area)
    assert fabric._recover_interrupted(area, state, own_start=True) == 1
    assert state["runs"][0]["ended"] and state["runs"][0]["ok"] is False
    pending = {"run": 2}
    state["runs"].append(pending)
    fabric._drop_run(area, state, pending, None)
    saved, = fabric._read_state(area)["runs"]
    assert saved["run"] == 1 and saved["ended"]
