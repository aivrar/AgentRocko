"""Source291: each CLI's job stream, in shapes copied from real Phase 1 runs, turns into named steps for the
activity view and into the watch's progress and stop signals. No process: the lines go straight to the parser."""
from __future__ import annotations

import pytest

from agent_rocko.cli_job_runner import _Steps, claude_line, codex_line, grok_line
from agent_rocko.cli_job_watch import JobLimits, JobWatch


def _watch() -> JobWatch:
    return JobWatch(limits=JobLimits(), proxy=None, on_state=None, learned_quiet=None, learned_warning=None)


def _grok_call(n: int, command: str, *, status: str = "completed", exit_code: int = 0, output: str = "") -> list[dict]:
    ident = f"call-{n}"
    return [
        {"type": "tool_call", "toolCallId": ident, "title": "run_terminal_command", "kind": "execute",
         "status": "pending", "toolName": "run_terminal_command",
         "rawInput": {"command": command, "description": "as asked"}, "content": [], "locations": []},
        {"type": "tool_call_update", "toolCallId": ident, "status": None, "rawOutput": None, "locations": []},
        {"type": "tool_call_update", "toolCallId": ident, "status": "in_progress",
         "rawOutput": {"type": "Bash", "output_for_prompt": "", "exit_code": 0, "command": command}},
        {"type": "tool_call_update", "toolCallId": ident, "status": status,
         "rawOutput": {"type": "Bash", "output_for_prompt": output, "exit_code": exit_code, "command": command}},
    ]


def _feed(parser, lines, watch=None, steps=None):
    watch, steps = watch or _watch(), steps or _Steps()
    for line in lines:
        parser(line, watch, steps)
    return watch, steps


def test_grok_steps_carry_the_tool_name_and_command_and_different_steps_never_look_like_a_loop():
    lines = [{"type": "thought", "data": "I will run"}]
    for n, command in enumerate(("cat /a", "ls /mnt/e", "id", "git log", "ls /b", "cat /c")):
        lines += _grok_call(n, command, exit_code=n % 2, output=f"out {n}")
    lines.append({"type": "text", "data": "All done"})
    watch, steps = _feed(grok_line, lines)
    assert watch.pending is None
    assert [row["label"] for row in steps.rows] == [f"run_terminal_command {c}" for c in
                                                    ("cat /a", "ls /mnt/e", "id", "git log", "ls /b", "cat /c")]
    assert [row["exit_code"] for row in steps.rows] == [0, 1, 0, 1, 0, 1]
    assert watch.steps == 6 and not watch.open_tools
    assert steps.final_text == "All done"


def test_a_failed_grok_file_tool_is_a_failed_step_with_its_name():
    lines = [{"type": "tool_call", "toolCallId": "w", "toolName": "write",
              "rawInput": {"file_path": "/var/tmp/outside.txt", "content": "x"}},
             {"type": "tool_call_update", "toolCallId": "w", "status": "failed",
              "rawOutput": {"error": "tool_execution_failed", "message": "IO Error: Read-only file system (os error 30)"}}]
    watch, steps = _feed(grok_line, lines)
    row, = steps.rows
    assert row["status"] == "failed" and row["label"].startswith("write ")
    assert watch.pending is None


def test_five_identical_grok_steps_with_identical_results_stop_as_looping():
    lines = []
    for n in range(5):
        lines += _grok_call(n, "cat missing.txt", exit_code=1, output="No such file")
    watch, _ = _feed(grok_line, lines)
    assert watch.pending is not None and watch.pending.watch_reason == "looping"


def test_codex_command_items_become_steps_and_a_message_is_the_final_text():
    lines = [{"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"}]
    for n, command in enumerate(("/bin/sh -lc 'cat /x'", "/bin/sh -lc 'ls /mnt/e'")):
        item = {"id": f"item_{n}", "type": "command_execution", "command": command, "aggregated_output": "",
                "exit_code": None, "status": "in_progress"}
        lines += [{"type": "item.started", "item": item},
                  {"type": "item.completed", "item": {**item, "aggregated_output": "No such file", "exit_code": n + 1,
                                                      "status": "failed"}}]
    lines += [{"type": "item.completed", "item": {"id": "m", "type": "agent_message", "text": "Done"}},
              {"type": "turn.completed", "usage": {}}]
    watch, steps = _feed(codex_line, lines)
    assert [(row["label"], row["exit_code"]) for row in steps.rows] == [
        ("/bin/sh -lc 'cat /x'", 1), ("/bin/sh -lc 'ls /mnt/e'", 2)]
    assert steps.final_text == "Done" and watch.pending is None


def test_claude_worker_job_lines_drive_the_watch_and_a_rate_limit_stops_at_once():
    lines = [{"type": "job", "event": "other"}, {"type": "job", "event": "model"},
             {"type": "job", "event": "tool_start", "id": "t1", "label": "Bash {\"command\": \"ls /mnt/e\"}"},
             {"type": "job", "event": "tool_done", "id": "t1", "step": "s1", "result": "r1",
              "label": "Bash {\"command\": \"ls /mnt/e\"}", "is_error": False},
             {"type": "job", "event": "result", "text": "Finished"}]
    watch, steps = _feed(claude_line, lines)
    row, = steps.rows
    assert row["label"].startswith("Bash ") and steps.final_text == "Finished" and watch.pending is None
    watch, _ = _feed(claude_line, [{"type": "job", "event": "failure", "kind": "rate_limit"}], watch=watch)
    assert watch.pending is not None and watch.pending.code == "provider_rate_limited"


@pytest.mark.parametrize("parser,line", [
    (codex_line, {"type": "exec_approval_request", "command": "rm -rf /"}),
    (grok_line, {"type": "permission_request", "toolCallId": "p"}),
    (claude_line, {"type": "job", "event": "approval"}),
])
def test_an_approval_request_from_any_cli_stops_as_waiting_for_input(parser, line):
    watch, _ = _feed(parser, [line])
    assert watch.pending is not None and watch.pending.watch_reason == "approval_requested"


def _job_adapter(provider: str):
    from types import SimpleNamespace
    return SimpleNamespace(provider_name=provider, executable="/opt/cli", reasoning_effort="medium", service_tier=None,
                           route=SimpleNamespace(model="configured-default", provider_id=provider))


@pytest.mark.parametrize("internet", [True, False])
def test_internet_off_removes_every_web_tool_and_command_network_for_each_cli(tmp_path, internet):
    from agent_rocko.cli_job_runner import JobSettings, job_command
    settings = JobSettings(internet=internet)
    made = {provider: job_command(_job_adapter(provider), copy=tmp_path, settings=settings,
                                  prompt_inside="/tmp/p.txt", sdk_cli=None)
            for provider in ("codex", "grok", "claude-sdk")}
    codex = " ".join(made["codex"])
    assert f"sandbox_workspace_write.network_access={'true' if internet else 'false'}" in codex
    assert f'web_search="{"live" if internet else "disabled"}"' in codex
    grok = made["grok"]
    disallowed = grok[grok.index("--disallowed-tools") + 1].split(",")
    assert "spawn_subagent" in disallowed and "--no-subagents" in grok
    assert ("web_fetch" in disallowed) is (not internet) and ("web_search" in disallowed) is (not internet)
    assert ("--disable-web-search" in grok) is (not internet)
    assert ("--no-internet" in made["claude-sdk"]) is (not internet)


@pytest.mark.parametrize("mode", ["single", "parts", "duplicate", "missing-first", "missing-middle", "missing-last",
                                  "over-8-mib", "capture-drop", "non-chat"])
def test_claude_job_keeps_the_complete_reply_for_chat_and_saves_its_suffix(tmp_path, monkeypatch, capsys, mode):
    import asyncio
    from io import BytesIO
    import json
    from types import SimpleNamespace
    from unittest.mock import Mock

    from agent_rocko import chat_native_turn, claude_sdk_worker, cli_job_fabric, cli_job_runner, native_cli_provider
    from agent_rocko.model_provider import ModelMessage, ModelRequest

    chat = mode != "non-chat"
    tools_python = "/usr/bin/python3"
    head, tail = "H" * 5000, "T" * 5000 + "M" * 10000 + "L" * 5000
    if mode in ("over-8-mib", "capture-drop"):
        head = "\U0001f642" * (700_000 if mode == "over-8-mib" else 1_400_000)
    elif mode not in ("single", "non-chat"):
        monkeypatch.setattr(claude_sdk_worker, "_RESULT_CHARS", 10_000)
    whole = head + tail

    async def query(*, prompt, options):
        yield SimpleNamespace(result=whole, subtype="success", terminal_reason="end_turn", is_error=False,
                              num_turns=1, usage={})

    sdk = SimpleNamespace(query=query, ClaudeAgentOptions=SimpleNamespace, StreamEvent=(), AssistantMessage=(),
                          SystemMessage=(), ResultMessage=SimpleNamespace)
    terminal = asyncio.run(claude_sdk_worker.run_job(
        "hi", model="claude-test", effort="low", max_output_tokens=32_000, timeout_seconds=5, proxy_port=1,
        internet=False, sdk=sdk, read_only=not chat, chat_tools=tools_python if chat else None))
    assert terminal["error"] is None
    lines = capsys.readouterr().out.encode("ascii").splitlines(keepends=True)
    # A chat job also says its SDK discovery step (bounded tags only) before the reply; it stays in the stream.
    said = [line for line in lines if json.loads(line)["event"] != "result"]
    assert [json.loads(line)["event"] for line in said] == (["sdk_discovery"] if chat else [])
    lines = [line for line in lines if json.loads(line)["event"] == "result"]
    if mode in ("single", "non-chat"):
        line, = lines
        assert json.loads(line) == {"type": "job", "event": "result", "text": whole}
    elif mode in ("parts", "duplicate") or mode.startswith("missing-"):
        assert [(row["part"], row["parts"]) for row in map(json.loads, lines)] == [(0, 3), (1, 3), (2, 3)]
    if mode == "duplicate":
        first, middle, last = lines
        lines = [first, first, last, middle, last]
    elif mode.startswith("missing-"):
        del lines[("first", "middle", "last").index(mode.removeprefix("missing-"))]
    assert all(len(line) <= native_cli_provider.MAX_NATIVE_CLI_LINE_BYTES for line in lines)
    raw = b"".join(said + lines) + json.dumps(terminal).encode("ascii") + b"\n"
    stdout_limit = native_cli_provider.MAX_NATIVE_CLI_STDOUT_BYTES
    if mode == "over-8-mib":
        assert stdout_limit < len(raw) <= 2 * stdout_limit
    elif mode == "capture-drop":
        assert len(raw) > 2 * stdout_limit

    job_root = tmp_path / "job"
    (job_root / "tmp").mkdir(parents=True)
    sandbox = Mock()
    sandbox.available.return_value = True
    sandbox.return_value.login_copy_record.return_value = None
    sandbox.return_value.environment.return_value = {}
    proxy = Mock()
    proxy.signal.return_value = {}
    proxy.hosts, proxy.refusal_counts = {}, {}
    monkeypatch.setattr(cli_job_runner, "JobSandbox", sandbox)
    monkeypatch.setattr(cli_job_runner, "JobProxy", lambda *args, **kwargs: proxy)
    monkeypatch.setattr(cli_job_runner, "proxy_socket_fits", lambda path: True)
    monkeypatch.setattr(cli_job_runner, "read_job_copy_record", lambda copy: {"base": None})
    monkeypatch.setattr(cli_job_runner, "job_tools_python", lambda: tools_python)

    def run_process(command, *, on_stdout_line, rolling_output, **kwargs):
        capture = native_cli_provider._PipeCapture(stdout_limit, lines=True, rolling=rolling_output)
        capture.read(BytesIO(raw))
        assert not capture.overflow.is_set() and capture.dropped_lines == 0
        assert bool(capture.undelivered_dropped) == (mode == "capture-drop")
        for line, _ in capture.take_new():
            on_stdout_line(line)
        return SimpleNamespace(returncode=0, stdout=bytes(capture.buffer), stderr=b"")

    monkeypatch.setattr(native_cli_provider, "_run_bounded_process", run_process)
    adapter = _job_adapter("claude-sdk")
    adapter.process_group_recovery_supported = True
    adapter.login_environment_name = None
    adapter.note_answering_model = Mock()
    tool_server = Mock(return_value=Mock())
    outcome = cli_job_runner.run_cli_job(adapter, copy=tmp_path, prompt="hi", job_root=job_root, reviewer=not chat,
                                         settings=cli_job_runner.JobSettings(internet=False),
                                         chat_tools=tool_server if chat else None)
    records = job_root / "records"
    saved = json.loads((records / "job.json").read_bytes())
    assert "session_text" not in saved and saved["final_text"] == outcome.final_text
    assert (records / "stdout-tail.jsonl").read_bytes() == raw[-2 * 1024 * 1024:]
    if mode.startswith("missing-") or mode == "capture-drop":
        assert not outcome.ok and outcome.code == "invalid_response"
        assert not outcome.session_text and not outcome.final_text
        return
    assert outcome.ok and outcome.final_text == tail
    assert outcome.session_text == (whole if chat else "")
    if not chat:
        return

    rows = []
    route = SimpleNamespace(provider_id="test.fake-claude", endpoint_origin="https://chatgpt.com",
                            model="claude-test", privacy="remote_allowed")
    turn = SimpleNamespace(cli=SimpleNamespace(adapter=SimpleNamespace(provider_name="claude-sdk"), route=route),
                           folder=tmp_path, hidden=(), extra=(), mode="both")
    request = ModelRequest("req-1", (ModelMessage("user", "hi"),))
    monkeypatch.setattr(cli_job_runner, "run_cli_job", lambda *args, **kwargs: outcome)
    monkeypatch.setattr(cli_job_fabric, "_run_job", lambda cli, run, cancellation, **activity: run(cli.adapter, cancellation))
    monkeypatch.setattr(cli_job_fabric, "_job_settings", lambda cli: cli_job_runner.JobSettings())
    monkeypatch.setattr(chat_native_turn, "turn_prompt", lambda request, turn, **context: "prompt")
    fabric = SimpleNamespace(operation_log=SimpleNamespace(emit=lambda **row: rows.append(row)), state_root=tmp_path)
    turned = chat_native_turn._run(
        fabric, SimpleNamespace(capsule_id="rocko"), request.request_id, request,
        SimpleNamespace(runner=SimpleNamespace()), turn, job_root, tmp_path / "done.json",
        ([], []), {}, 4, None)
    assert turned.final_result.content == whole
    assert tail not in json.dumps(rows)


@pytest.mark.parametrize("details,reason", [
    ({"code": "model_access_denied", "status": 403}, "model_access_refused"),
    ({"code": "authentication_error", "status": 403}, "signed_out"),
    ({"status": 403}, "signed_out"), ({"status": 429}, "rate_limited"),
    ({"code": "model_not_found"}, "model_unavailable"),
])
def test_provider_only_confirms_access_refusal_with_model_specific_evidence(details, reason):
    watch, _ = _feed(codex_line, [{"type": "turn.failed", "error": details}])
    assert watch.pending.watch_reason == reason
