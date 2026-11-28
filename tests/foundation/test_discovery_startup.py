"""Account startup over the actual CONNECT and bidirectional MCP protocols, with an offline upstream."""
import json
import os
import stat
import socket
import threading
import time
import asyncio
import tomllib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import chat_native_turn, claude_sdk_worker, job_tool_bridge
from agent_rocko.bridge_stderr import BridgeStderr, stderr_summary
from agent_rocko.chat_tool_server import ChatToolServer
from agent_rocko.cli_job_proxy import JobProxy
from agent_rocko.cli_job_runner import OFF_HOSTS_SEED, LOGIN_HOSTS
from agent_rocko.cli_job_sandbox import JobSandbox, TOOLS_BRIDGE, ToolDiscoveryRefused
from agent_rocko.job_tool_server import _Connection


def tool_server():
    tool = SimpleNamespace(name="tool_schema", description="Discover a tool", parameters={})
    return ChatToolServer(Path("unused"), capsule_id="rocko", request_id="one", executor=SimpleNamespace(),
                          routing_binding=None, workload=None, catalog=None,
                          page=([tool], {tool.name: SimpleNamespace(tool_id="tool.schema")}))


@contextmanager
def agent_pipe(server):
    host, bridge = socket.socketpair()
    agent, stdio = socket.socketpair()
    lock = threading.Lock()
    agent.settimeout(3)
    with host, bridge, agent, stdio, ThreadPoolExecutor(3) as pool, stdio.makefile("rb") as stdin, \
            stdio.makefile("wb") as stdout, agent.makefile("rb") as replies:
        workers = [pool.submit(server._serve, _Connection(host)),
                   pool.submit(job_tool_bridge._to_server, bridge, stdin, lock),
                   pool.submit(job_tool_bridge._to_cli, bridge, stdout, lock)]
        def send(method, *, notification=False):
            message = {"jsonrpc": "2.0", "method": method}
            if not notification:
                message["id"] = 1
            agent.sendall(json.dumps(message).encode() + b"\n")
            if not notification:
                return json.loads(replies.readline())["result"]
        try:
            yield send
        finally:
            agent.shutdown(socket.SHUT_WR)
            for worker in workers:
                worker.result(4)


def preflight(proxy, host, *, refused=False):
    client, inlet = socket.socketpair()
    upstream, vendor = socket.socketpair()
    with client, inlet, upstream, vendor, ThreadPoolExecutor(1) as pool:
        def connect(requested, port):
            assert requested == host and port == 443 and proxy._host_allowed(host)
            return upstream.dup(), "fixture", None
        proxy._connect = connect
        serving = pool.submit(proxy._serve, inlet)
        try:
            client.settimeout(3)
            client.sendall(f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode())
            reply = client.recv(128)
            if refused:
                assert b"403" in reply
            else:
                assert b"200 Connection established" in reply
                vendor.sendall(b"ready")
                assert client.recv(5) == b"ready"
        except BaseException:
            proxy.catalog_ready.set()  # Wake the old gate after the client's timeout.
            raise
        finally:
            client.shutdown(socket.SHUT_RDWR)
            vendor.shutdown(socket.SHUT_RDWR)
            serving.result(4)


@pytest.mark.parametrize("agent,model", [("claude-sdk", "api.anthropic.com"), ("codex", "chatgpt.com"),
                                         ("grok", "api.x.ai")], ids=["claude", "codex", "grok"])
@pytest.mark.parametrize("order", ["model_first", "sign_in_first", "list_first"])
def test_startup_order(agent, model, order):
    server = tool_server()
    proxy = JobProxy(Path("unused"), mode="allowlist", allowed_hosts=OFF_HOSTS_SEED[agent],
                     model_hosts=OFF_HOSTS_SEED[agent], login_hosts=LOGIN_HOSTS[agent], extra_blocked=frozenset())
    proxy.catalog_ready = server.catalog_ready
    if order != "list_first":
        preflight(proxy, model if order == "model_first" else min(LOGIN_HOSTS[agent]))
    with agent_pipe(server) as rpc:
        rpc("initialize")
        rpc("notifications/initialized", notification=True)
        assert rpc("tools/list")["tools"][0]["name"] == "tool_schema"
        assert server.catalog_ready.wait(2)
    preflight(proxy, model)
    assert server.discovery_stage == "list_delivered"


def test_mcp_discovery_stages():
    server = tool_server()
    with agent_pipe(server) as rpc:
        rpc("ping")
        assert server.discovery_stage == "socket_reached"
        rpc("initialize")
        assert server.discovery_stage == "initialize_received"
        rpc("notifications/initialized", notification=True)
        rpc("ping")  # The server has consumed the notification.
        assert server.discovery_stage == "initialized"
        rpc("tools/list")
        assert server.catalog_ready.wait(2)
        assert server.discovery_stage == "list_delivered"


def test_preflights_share_one_grace_period():
    proxy = JobProxy(Path("unused"), extra_blocked=frozenset(), model_hosts={"api.anthropic.com"},
                     login_hosts=LOGIN_HOSTS["claude-sdk"])
    proxy.catalog_ready = threading.Event()
    for host in ("platform.claude.com", "api.anthropic.com", "api.anthropic.com"):
        preflight(proxy, host)
    evidence = proxy.discovery_evidence()
    assert evidence["before_list"] == {"sign-in": 1, "model": 2}
    assert evidence["held"] == {"model": 1} and evidence["released"] == {"grace_expired": 1}
    assert 0 < evidence["max_hold_ms"]["model"] < 3000 and evidence["still_held"] == 0


@pytest.mark.parametrize("provider,init,answer", [
    ("claude-sdk", {"type": "job", "event": "other"}, {"type": "job", "event": "model"}),
    ("codex", {"type": "thread.started"}, {"type": "item.completed", "item": {"type": "agent_message"}}),
    ("grok", {"type": "init"}, {"type": "text", "data": "answer"}),
])
def test_only_inference_before_delivery_is_discarded(provider, init, answer):
    from agent_rocko.cli_job_runner import _answered_before_list
    server = tool_server()
    server.guard_inference = True
    with agent_pipe(server) as rpc:
        rpc("initialize")
        began = time.monotonic_ns()
        assert not _answered_before_list(provider, init, server)
        rpc("tools/list")
        assert server.catalog_ready.wait(2)
        assert not server._worker_permit(f"stream {began}".encode())
        assert _answered_before_list(provider, answer, server)
        assert not server._worker_permit(f"tool {time.monotonic_ns()}".encode())


def test_discovery_evidence_on_fallback(monkeypatch):
    server = tool_server()
    proxy = JobProxy(Path("unused"), extra_blocked=frozenset(), model_hosts={"private-name.invalid"})
    proxy.catalog_ready = server.catalog_ready
    # Let the stand-in list normally while its concurrent connection waits.
    waiting = threading.Event()
    wait = server.catalog_ready.wait
    def entered(timeout=None):
        waiting.set()
        return wait(timeout)
    monkeypatch.setattr(server.catalog_ready, "wait", entered)
    listed_tool = server._listed_tool
    def listing(tool):
        assert server.discovery_stage == "list_requested"
        return listed_tool(tool)
    monkeypatch.setattr(server, "_listed_tool", listing)
    with ThreadPoolExecutor(1) as pool, agent_pipe(server) as rpc:
        request = pool.submit(preflight, proxy, "private-name.invalid")
        assert waiting.wait(2)
        assert proxy.discovery_evidence()["still_held"] == 1
        rpc("tools/list")
        request.result(3)
    evidence = proxy.discovery_evidence()
    assert evidence["before_list"] == evidence["held"] == {"model": 1}
    assert evidence["released"] == {"list_delivered": 1}
    assert evidence["still_held"] == 0 and set(evidence["max_hold_ms"]) == {"model"}
    rows = []
    fabric = SimpleNamespace(operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)))
    error = ToolDiscoveryRefused("response_before_list", 10, 0, server.discovery_stage, evidence)
    chat_native_turn._fallback(fabric, "rocko", "one", "server_refused", discovery=error, defer_notice=True)
    assert rows[0]["details"]["proxy_discovery"] == evidence
    assert "private-name" not in json.dumps(rows)


def test_rejected_and_public_other_connections_leave_model_grace_intact():
    proxy = JobProxy(Path("unused"), mode="allowlist", extra_blocked=frozenset(), model_hosts={"model.invalid"},
                     allowed_hosts={"model.invalid"})
    proxy.catalog_ready = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        for target in ("telemetry.invalid:443", "model.invalid:42"):
            client, inlet = socket.socketpair()
            with client, inlet:
                pending = pool.submit(proxy._serve, inlet)
                client.sendall(f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
                assert b"403" in client.recv(128)
                pending.result(2)
    assert proxy.discovery_evidence()["held"] == {}
    proxy.mode = "public"
    preflight(proxy, "other.invalid")
    preflight(proxy, "model.invalid")
    assert proxy.discovery_evidence()["held"] == {"model": 1}


@pytest.mark.parametrize("provider", ["codex", "grok"])
def test_standalone_hooks_cover_prompt_and_action(tmp_path, monkeypatch, provider):
    server = tool_server()
    (tmp_path / "etc").mkdir()
    box = JobSandbox(provider, tmp_path, tmp_path, bridge_python="/usr/bin/python3", job_tools=True)
    box.guard_catalog(sdk_worker=False)
    policy = tomllib.loads((tmp_path / "etc/catalog-hooks.toml").read_text())
    assert f"/etc/{provider}/requirements.toml" in box.bwrap_prefix()
    def permit(action):
        # Run the bridge's command hook with the same private frame handler as a socket worker.
        return server._worker_permit(f"{action} {time.monotonic_ns()}".encode())
    monkeypatch.setattr(job_tool_bridge, "catalog_permits", permit)
    def run(event):
        command = policy["hooks"][event][0]["hooks"][0]["command"].split()
        assert command[:3] == ["/usr/bin/python3", "-I", TOOLS_BRIDGE]
        return job_tool_bridge.main(command[2:])
    assert run("SessionStart") == 0 and server.worker_hooks_ready.is_set()
    assert run("PreToolUse") == 2
    with agent_pipe(server) as rpc:
        rpc("tools/list")
        assert server.catalog_ready.wait(2)
        assert run("UserPromptSubmit") == run("PreToolUse") == 2
    server = tool_server()
    with agent_pipe(server) as rpc:
        rpc("tools/list")
        assert server.catalog_ready.wait(2)
        assert run("UserPromptSubmit") == run("PreToolUse") == 0


def test_missing_standalone_hooks_get_no_model_bytes():
    proxy = JobProxy(Path("unused"), extra_blocked=frozenset(), model_hosts={"model.invalid"})
    proxy.worker_hooks_ready = threading.Event()
    preflight(proxy, "model.invalid", refused=True)
    assert proxy.worker_hooks_missing.is_set() and proxy.bytes_up == 0


@pytest.mark.parametrize("order", ["early_stream", "early_tool", "buffered_result", "delivered_first"])
def test_worker_callback_precedes_native_action(monkeypatch, order):
    server = tool_server()
    effects, rows = [], []
    class Stream:
        event = {"type": "message_start"}
    class Result(SimpleNamespace):
        pass
    # Both real protocol handlers over loopback TCP on Windows, whose Python lacks AF_UNIX.
    with socket.socket() as listener, agent_pipe(server) as rpc, ThreadPoolExecutor(1) as pool:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        def serve_one():
            connection, _ = listener.accept()
            server._serve(_Connection(connection))
        monkeypatch.setattr(job_tool_bridge, "socket", SimpleNamespace(socket=socket.socket, AF_UNIX=socket.AF_INET,
                            SOCK_STREAM=socket.SOCK_STREAM, SHUT_WR=socket.SHUT_WR))
        def permit(action, **kwargs):
            pending = pool.submit(serve_one)
            result = job_tool_bridge.catalog_permits(action, path=listener.getsockname(), **kwargs)
            pending.result(2)
            return result
        async def query(*, prompt, options):
            hook = options.hooks["PreToolUse"][0].hooks[0]
            async def bash():
                decision = await hook({"tool_name": "Bash"}, "one", {})
                if decision.get("hookSpecificOutput", {}).get("permissionDecision") != "deny":
                    effects.append("executed")
            if order == "early_tool":
                await bash()
            if order != "early_stream":
                rpc("tools/list")
                assert server.catalog_ready.wait(2)
            if order != "buffered_result":
                yield Stream()
                await bash()
            yield Result(result="reply", is_error=False, subtype="success", terminal_reason="end_turn", num_turns=1, usage={})
        sdk = SimpleNamespace(query=query, HookMatcher=SimpleNamespace, ClaudeAgentOptions=SimpleNamespace,
                              StreamEvent=Stream, AssistantMessage=(), SystemMessage=(), ResultMessage=Result)
        monkeypatch.setattr(claude_sdk_worker, "job_line", lambda **fields: rows.append(fields))
        asyncio.run(claude_sdk_worker.run_job("reply", model="opus", effort="high", max_output_tokens=100,
            timeout_seconds=5, proxy_port=3128, internet=False, job_tools="/usr/bin/python3", sdk=sdk, catalog_permits=permit))
        if order == "early_stream":
            rpc("tools/list")
            assert server.catalog_ready.wait(2)
        assert effects == (["executed"] if order == "delivered_first" else [])
        assert any(r["event"] == "response_before_list" for r in rows) == (order != "delivered_first")


def test_bridge_stages_and_private_error_tail(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir()
    status = run / "bridge.status"
    status.touch()
    box = JobSandbox("claude-sdk", tmp_path, tmp_path)
    assert box.bridge_evidence()["bridge_state"] == "bridge not started"
    with status.open("ab", buffering=0) as stages:
        monkeypatch.setattr(job_tool_bridge, "_status", stages)
        monkeypatch.setattr(job_tool_bridge, "_seen", set())
        server = tool_server()
        with agent_pipe(server) as rpc:
            rpc("initialize")
            rpc("tools/list")
            assert server.catalog_ready.wait(2)
    with status.open("ab") as stages:
        stages.write(b"exit 17\n")
    raw = (b'signed in as person@example.org using token ab12\n'
           b'  File "C:\\Users\\private\\tools-bridge.py", line 17, in start\n'
           b'  File "/home/ar-job/person@example.org.py", line 9\n'
           b'priv@domain.Error: arbitrary string\n'
           b'module.CustomError: [Errno 2] /home/private/short-key\n')
    box._bridge_stderr = SimpleNamespace(summary=lambda: stderr_summary(raw))
    facts = box.bridge_evidence()
    assert facts["bridge_stages"] == ["initialize_received", "initialize_answered", "list_requested", "list_delivered"]
    assert facts["bridge_exit_code"] == 17 and facts["bridge_state"] == "exited"
    assert facts["bridge_stderr_tail"] == {
        "tail_bytes": len(raw), "exception_types": ["module.CustomError"],
        "frames": [{"file": "tools-bridge.py", "line": 17}], "errno_symbols": ["ENOENT"],
        "classification": "no_such_file"}


@pytest.mark.parametrize(("error", "category", "symbols"), [
    (b"ModuleNotFoundError: private@org", "import_error", []),
    (b"PermissionError: [Errno 13]", "permission_denied", ["EACCES"]),
    (b"ConnectionRefusedError: ECONNREFUSED", "connection_refused", ["ECONNREFUSED"]),
    (b"TimeoutError: timed out", "timeout", []), (b"SyntaxError: invalid syntax", "syntax_error", []),
    (b"short_token [account@example.org]", "other", [])])
def test_stderr_emits_only_structured_tail(error, category, symbols):
    # The first visible line begins halfway through a secret ending in Error.
    raw = b"private" * 150 + b"Error: credential\n" + error
    summary = stderr_summary(raw)
    assert summary == {"tail_bytes": 600, "classification": category, "errno_symbols": symbols,
                       "exception_types": [] if category == "other" else [error.split(b":")[0].decode()],
                       "frames": []}


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="the sandbox uses Linux FIFOs")
def test_bridge_stderr_fifo_drains_a_large_writer(tmp_path):
    path = tmp_path / "bridge.stderr"
    capture = BridgeStderr(path)
    try:
        assert stat.S_ISFIFO(path.stat().st_mode)
        with path.open("wb") as pipe:
            pipe.write(b"private token\n" * 20000 + b"SyntaxError: account@example.org\n")
        assert capture.summary() == {"tail_bytes": 600, "exception_types": ["SyntaxError"],
                                     "frames": [], "classification": "syntax_error", "errno_symbols": []}
    finally:
        capture.close()
