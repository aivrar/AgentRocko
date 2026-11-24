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
