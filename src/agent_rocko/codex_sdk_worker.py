"""One subscription-authenticated SDK operation in the selected release's Python."""
# ruff: noqa: E402 -- record entry before loading the rest of the worker.
import os
import sys
import time


_status = None
_dump_armed = False
_status_path = os.environ.pop("AR_WORKER_STATUS", None) if __name__ == "__main__" else None
if _status_path:
    try:
        _status = os.fdopen(os.open(_status_path, os.O_WRONLY | os.O_APPEND), "wb", buffering=0)
        origin = os.environ.pop("AR_WORKER_EXEC_NS", str(time.monotonic_ns()))
        _status.write(f"worker origin {origin}\n".encode("ascii"))
        if "--warm-version" not in sys.argv:
            import faulthandler
            faulthandler.dump_traceback_later(12, file=_status)
            _dump_armed = True
    except (OSError, ValueError, RuntimeError):
        pass


def _worker_stage(stage):
    if _status is not None:
        try:
            _status.write(f"worker {stage} @{time.monotonic_ns()}\n".encode("ascii"))
        except (OSError, ValueError):
            pass


_worker_stage("started")

import argparse
import inspect
import json
from pathlib import Path


BASE_CONFIG = (
    'forced_login_method="chatgpt"', 'cli_auth_credentials_store="file"',
    "check_for_update_on_startup=false", "features.multi_agent=false", "agents.enabled=false",
    "features.multi_agent_v2=false", "features.hooks=false",
)
# The SDK overlays CodexConfig.env on os.environ. Scrub the worker before constructing the client.
ENVIRONMENT = frozenset((
    "PATH", "HOME", "CODEX_HOME", "TMP", "TMPDIR", "TEMP", "LANG", "LC_ALL",
    "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
    "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "AR_MCP_CALLER_ID", "BROWSER", "TERM", "NO_COLOR", "PYTHONDONTWRITEBYTECODE", "USER", "LOGNAME", "SHELL",
))


def subscription_environment(environment):
    if not Path(environment.get("CODEX_HOME", "")).is_absolute():
        raise ValueError("Codex needs its private account folder")
    return {key: value for key, value in environment.items() if key.upper() in ENVIRONMENT}


def emit(kind, **value):
    print(json.dumps({"type": kind, **value}, separators=(",", ":")), flush=True)


def _trace_prompt_write(client):
    # The SDK flushes the turn/start frame, then waits for its reply inside thread.turn().
    # Observe this single client's flush when available. The returned turn handle also
    # confirms delivery on SDK versions which do not expose the frame writer.
    write = getattr(client, "_write_message", None)
    if not callable(write):
        return

    def traced(*args, **kwargs):
        result = write(*args, **kwargs)
        frame = args[0] if args else kwargs.get("payload")
        if isinstance(frame, dict) and frame.get("method") == "turn/start":
            _worker_stage("prompt_sent")
        return result

    try:
        client._write_message = traced
    except (AttributeError, TypeError):
        pass


def stream_turn(events, *, mediated=False):
    """Project app-server notifications into the existing Codex job and reply protocol."""
    usage = None
    completed = False
    items = {"agentMessage": "agent_message", "commandExecution": "command_execution",
             "fileChange": "file_change", "mcpToolCall": "mcp_tool_call", "webSearch": "web_search",
             "reasoning": "reasoning", "plan": "todo_list"}
    for index, event in enumerate(events):
        if index == 0:
            if _dump_armed:
                faulthandler.cancel_dump_traceback_later()
            _worker_stage("first_event")
        method, payload = event.method, event.payload
        if method in ("item/started", "item/completed"):
            item = payload.item.model_dump(mode="json", by_alias=True)
            if item["type"] in ("collabAgentToolCall", "subAgentActivity"):
                emit("turn.failed", error={"code": "cli_tool_boundary", "message": "Codex reported unexpected subagent activity."})
                return 1
            if mediated and item["type"] not in ("userMessage", "agentMessage", "reasoning"):
                emit("turn.failed", error={"message": "Codex reported native activity in an AR-mediated turn."})
                return 1
            kind = items.get(item["type"])
            if kind is None:
                continue
            if kind == "agent_message" and item.get("phase") == "commentary":
                kind = "reasoning"
            row = {key: item[key] for key in ("id", "text", "command", "changes", "query", "tool",
                   "server", "status", "arguments", "error", "result") if key in item}
            for source, target in (("exitCode", "exit_code"), ("aggregatedOutput", "aggregated_output")):
                if source in item:
                    row[target] = item[source]
            emit(method.replace("/", "."), item={**row, "type": kind})
        elif method == "thread/tokenUsage/updated":
            total = payload.token_usage.total
            usage = {"input_tokens": total.input_tokens, "output_tokens": total.output_tokens,
                     "cached_input_tokens": total.cached_input_tokens}
        elif method == "turn/completed":
            if payload.turn.status.value != "completed":
                failure = payload.turn.error
                detail = failure.model_dump(mode="json", by_alias=True) if failure else {}
                info = detail.get("codexErrorInfo")
                codes = {"contextWindowExceeded": "context_length_exceeded",
                         "usageLimitExceeded": "rate_limit_exceeded", "unauthorized": "authentication_error",
                         "modelAccessDenied": "model_access_denied", "modelPermissionDenied": "model_permission_denied",
                         "serverOverloaded": "overloaded_error", "internalServerError": "internal_server_error"}
                error = {"message": "Codex did not complete this turn."}
                if isinstance(info, str) and info in codes:
                    error["code"] = codes[info]
                emit("turn.failed", error=error)
                return 1
            emit("turn.completed", usage=usage)
            completed = True
    return 0 if completed else 1


def call_overrides(sandbox, internet, server, mediated, effort, tier):
    overrides = ['model_provider="ar_codex_http"',
                 'model_providers={ar_codex_http={name="OpenAI",wire_api="responses",'
                 'requires_openai_auth=true,supports_websockets=false}}',
                 'features.apps=false', 'mcp_servers=' + server,
                 'web_search=' + json.dumps("live" if internet else "disabled")]
    if sandbox == "workspace-write":
        overrides.append("sandbox_workspace_write.network_access=" + ("true" if internet else "false"))
    if mediated:
        overrides.append("tools.update_plan.enabled=false")
        # Host-executed proposal mode has no native MCP execution path. These
        # feature switches are not a blanket built-in tool allowlist.
        overrides.extend("features." + name + "=false" for name in
                         ("shell_tool", "view_image", "plugins", "goals", "code_mode.enabled"))
    if effort:
        overrides.append("model_reasoning_effort=" + json.dumps(effort))
    if tier:
        overrides.append("service_tier=" + json.dumps(tier))
    return overrides


def thread_options(sdk, args):
    return dict(cwd=args.cd, model=args.model, approval_mode=sdk.ApprovalMode.deny_all,
                sandbox=sdk.Sandbox.workspace_write if args.sandbox == "workspace-write" else sdk.Sandbox.read_only,
                ephemeral=True)


# Overrides the app-server parses but does not echo in config/read. openai-codex 0.172.0
# rejects a malformed tools.update_plan, yet reports tools as {"web_search": null}.
UNECHOED_OVERRIDES = (("tools", "update_plan"),)


def verify_overrides(actual, overrides):
    import tomllib
    def same(value, expected):
        if isinstance(value, bool) or isinstance(expected, bool):
            return type(value) is type(expected) and value == expected
        # The app-server reports TOML integer durations (e.g. MCP timeouts) as floats.
        if type(expected) is int and type(value) is float:
            return value == expected
        return value == expected and type(value) is type(expected)

    def includes(value, expected):
        if isinstance(expected, dict):
            return isinstance(value, dict) and all(k in value and includes(value[k], v) for k, v in expected.items())
        return same(value, expected)

    expected = tomllib.loads("\n".join(overrides))
    for parent, key in UNECHOED_OVERRIDES:
        table = expected.get(parent)
        if isinstance(table, dict):
            table.pop(key, None)
            if not table:
                del expected[parent]
    if (not includes(actual, expected) or "mcp_servers" in expected
            and set(actual.get("mcp_servers", {})) != set(expected["mcp_servers"])):
        raise ValueError("The bundled Codex runtime did not return AR's config overrides")


def probe_threads(sdk):
    from pydantic import RootModel
    # Use the public lifecycle against the bundled app-server. Never start a model turn.
    for sandbox, internet, server, mediated in (
        ("read-only", False, "{}", False), ("read-only", False, "{}", True),
        ("workspace-write", True, '{ar={command="ar-probe",args=[],enabled=false,'
         'startup_timeout_sec=20,tool_timeout_sec=60,default_tools_approval_mode="approve"}}', False),
    ):
        args = argparse.Namespace(cd=os.getcwd(), model=None, sandbox=sandbox)
        overrides = call_overrides(sandbox, internet, server, mediated, "medium", "fast")
        with sdk.Codex(sdk.CodexConfig(cwd=args.cd, config_overrides=(*overrides, *BASE_CONFIG))) as client:
            client.account()
            config = client._client.request("config/read", {"includeLayers": False},
                                            response_model=RootModel[dict]).root["config"]
            verify_overrides(config, (*overrides, *BASE_CONFIG))
            client.thread_start(**thread_options(sdk, args))


def probe(sdk):
    from importlib import metadata
    from codex_cli_bin import bundled_codex_path
    from contextlib import redirect_stdout
    from io import StringIO
    from openai_codex.models import (Notification, ItemCompletedNotification, ItemStartedNotification,
                                    ThreadTokenUsageUpdatedNotification, TurnCompletedNotification)
    item = {"type": "agentMessage", "id": "sample", "text": "answer"}
    ids = {"threadId": "probe", "turnId": "turn"}
    usage = dict(totalTokens=3, inputTokens=2, cachedInputTokens=1, outputTokens=1, reasoningOutputTokens=0)
    samples = (
        ("item/started", ItemStartedNotification, dict(ids, item=item, startedAtMs=1)),
        ("item/completed", ItemCompletedNotification, dict(ids, item=item, completedAtMs=2)),
        ("thread/tokenUsage/updated", ThreadTokenUsageUpdatedNotification, dict(ids, tokenUsage=dict(total=usage, last=usage))),
        ("turn/completed", TurnCompletedNotification, dict(threadId="probe", turn=dict(id="turn", items=[], status="completed"))),
    )
    output = StringIO()
    with redirect_stdout(output):
        code = stream_turn(Notification(method, cls.model_validate(data)) for method, cls, data in samples)
    rows = [json.loads(line) for line in output.getvalue().splitlines()]
    if (code or [row["type"] for row in rows] != ["item.started", "item.completed", "turn.completed"]
            or rows[1]["item"]["text"] != "answer"
            or rows[-1]["usage"] != dict(input_tokens=2, output_tokens=1, cached_input_tokens=1)):
        raise ValueError("SDK notifications cannot be projected into AR steps and usage")
    for attr in ("verification_url", "user_code"):
        if not hasattr(sdk.DeviceCodeLoginHandle, attr) and attr not in inspect.signature(sdk.DeviceCodeLoginHandle).parameters:
            raise ValueError("SDK device-code response changed")
    inspect.signature(sdk.Thread.turn).bind(None, "probe", output_schema=None)
    inspect.signature(sdk.Codex.thread_start).bind(None, **thread_options(sdk, argparse.Namespace(
        cd=os.getcwd(), model=None, sandbox="read-only")))
    for method in (sdk.Codex.login_chatgpt_device_code, sdk.DeviceCodeLoginHandle.wait,
                   sdk.Codex.account, sdk.TurnHandle.stream):
        inspect.signature(method).bind(None)
    binary = bundled_codex_path().resolve(strict=True)
    distribution = metadata.distribution("openai-codex-cli-bin")
    if not any(distribution.locate_file(path).resolve() == binary for path in distribution.files or ()):
        raise ValueError("SDK runtime is outside its verified wheel")
    # Initialize the verified bundled runtime with AR's account and update policy.
    probe_threads(sdk)
    print(json.dumps({"sdk_version": metadata.version("openai-codex"),
                      "cli_version": metadata.version("openai-codex-cli-bin"),
                      "cli_path": str(binary)}))


def _import_openai_codex():
    import openai_codex
    return openai_codex


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--warm-version")
    parser.add_argument("--login", action="store_true")
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--mediated", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--cd", default=os.getcwd())
    parser.add_argument("--sandbox", choices=("workspace-write", "read-only"), default="read-only")
    parser.add_argument("--output-schema", type=Path)
    parser.add_argument("--config", action="append", default=[])
    parser.add_argument("stdin_marker", nargs="?", choices=["-"])
    args = parser.parse_args()
    catalog_guard = os.environ.get("AR_CATALOG_GUARD")
    environment = subscription_environment(os.environ)
    os.environ.clear()
    os.environ.update(environment)
    if _status_path and not args.login and not args.probe and not args.warm_version:
        data = sys.stdin.buffer.read()
        _worker_stage(f"request_read {len(data)}")
        prompt = data.decode("utf-8")
    sdk = _import_openai_codex()
    _worker_stage("sdk_imported")
    if args.warm_version:
        _worker_stage("vendor_started")
        os.execv(args.warm_version, [args.warm_version, "--version"])
    if args.probe:
        probe(sdk)
        return 0
    # exec's --ignore-user-config has no SDK equivalent. Loading arbitrary
    # account settings could start other servers or change the model endpoint.
    if os.path.lexists(Path(environment["CODEX_HOME"]) / "config.toml"):
        emit("turn.failed", error={"message": "Codex SDK needs an AR login folder without a custom config.toml."})
        return 1
    config = sdk.CodexConfig(cwd=args.cd, config_overrides=(*args.config, *BASE_CONFIG))
    _worker_stage("sdk_started")
    with sdk.Codex(config) as client:
        _worker_stage("vendor_started")
        if not args.login and not args.mediated:
            from pydantic import RootModel
            try:
                actual = client._client.request("config/read", {"includeLayers": False},
                                                response_model=RootModel[dict]).root["config"]
                verify_overrides(actual, (*args.config, *BASE_CONFIG))
            except Exception:
                emit("turn.failed", error={"code": "cli_config_refused", "message": "Codex refused AR's tool configuration."})
                return 1
        if args.login:
            handle = client.login_chatgpt_device_code()
            print(handle.verification_url, handle.user_code, flush=True)
            if not handle.wait().success:
                return 1
        account = client.account().account
        if account is None or account.model_dump(mode="json", by_alias=True).get("type") != "chatgpt":
            emit("turn.failed", error={"code": "authentication_error",
                                       "message": "Sign in with ChatGPT in Agent Rocko."})
            return 1
        if args.login:
            return 0
        schema = None if args.output_schema is None else json.loads(args.output_schema.read_text("utf-8"))
        thread = client.thread_start(**thread_options(sdk, args))
        emit("thread.started")
        if not _status_path:
            prompt = sys.stdin.buffer.read().decode("utf-8")
        if catalog_guard == "/run/ar-job/tools-bridge.py":
            import runpy
            if not runpy.run_path(catalog_guard)["catalog_permits"]("prompt"):
                emit("turn.failed", error={"code": "response_before_list"})
                return 1
        if _status is not None:
            _trace_prompt_write(client._client)
        turn = thread.turn(prompt, output_schema=schema)
        _worker_stage("prompt_sent")
        return stream_turn(turn.stream(), mediated=args.mediated)


def run_main():
    try:
        return main()
    except Exception as exc:
        if "--probe" in sys.argv:
            # The install probe never signs in, so its failure carries no account data.
            # The updater keeps this bounded line for diagnosis.
            print(f"{type(exc).__name__}: {exc}"[:1000], file=sys.stderr, flush=True)
        # Provider exceptions may include account details. The parent owns user-visible diagnostics.
        emit("turn.failed", error={"message": "Codex SDK operation failed."})
        return 1


if __name__ == "__main__":
    sys.exit(run_main())
