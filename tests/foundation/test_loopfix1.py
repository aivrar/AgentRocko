"""loopfix1: Codex MCP calls in the field names of a real run (try 57: arguments, error, id, result, server, status,
tool, type). Calls of one tool with different arguments or answers are new steps, not a loop; the same call with the
same answer five times in a row still stops as looping. No argument or answer text reaches a row or the watch's note."""
from __future__ import annotations

import json

import pytest

from agent_rocko import log_detail
from agent_rocko.cli_job_runner import _Steps, codex_line
from agent_rocko.cli_job_watch import JobLimits, JobWatch


def _watch() -> JobWatch:
    return JobWatch(limits=JobLimits(), proxy=None, on_state=None, learned_quiet=None, learned_warning=None)


def _mcp(n, arguments, result, *, status="completed", error=None, tool="image_nodes", server="agent_rocko"):
    item = {"id": f"mcp-{n}", "type": "mcp_tool_call", "server": server, "tool": tool, "arguments": arguments}
    return [{"type": "item.started", "item": {**item, "result": None, "error": None, "status": "in_progress"}},
            {"type": "item.completed", "item": {**item, "result": result, "error": error, "status": status}}]


def _feed(lines):
    watch, steps = _watch(), _Steps()
    for line in lines:
        codex_line(line, watch, steps)
    return watch, steps


def _answer(text):
    return {"content": [{"type": "text", "text": text}], "structured_content": None}


def test_six_reads_of_one_tool_with_different_arguments_are_not_a_loop():
    lines = []
    for n in range(6):  # As try 57: six image_nodes reads, each its own question and answer.
        lines += _mcp(n, {"action": "read", "node": f"NODE-{n}"}, _answer(f"ANSWER-{n}"))
    watch, steps = _feed(lines)
    assert watch.pending is None and watch.steps == 6 and watch.new_steps == 6


def test_the_same_arguments_with_different_answers_are_not_a_loop():
    lines = []
    for n in range(6):  # Polling one thing that changes: new ground each time.
        lines += _mcp(n, {"action": "status"}, _answer(f"progress {n * 10}%"))
    watch, _steps = _feed(lines)
    assert watch.pending is None


def test_an_error_that_changes_is_not_a_loop():
    lines = []
    for n in range(6):
        lines += _mcp(n, {"action": "read"}, None, status="failed", error={"message": f"try {n}"})
    watch, _steps = _feed(lines)
    assert watch.pending is None


@pytest.mark.parametrize("field", ["server", "tool"])
def test_the_same_arguments_to_another_tool_or_server_are_not_a_loop(field):
    lines = []
    for n in range(6):
        lines += _mcp(n, {"action": "read"}, _answer("same"), **{field: f"{field}-{n}"})
    watch, _steps = _feed(lines)
    assert watch.pending is None


def test_five_identical_calls_with_identical_answers_still_stop_as_looping():
    lines = []
    for n in range(5):
        lines += _mcp(n, {"action": "read", "node": "NODE-1"}, _answer("ANSWER-1"))
    watch, _steps = _feed(lines)
    assert watch.pending is not None and watch.pending.watch_reason == "looping"
    assert watch.pending.code == "job_looping"


def test_five_identical_failed_calls_still_stop_as_looping():
    lines = []
    for n in range(5):
        lines += _mcp(n, {"action": "read"}, None, status="failed", error={"message": "no such node"})
    watch, _steps = _feed(lines)
    assert watch.pending is not None and watch.pending.watch_reason == "looping"


def test_no_argument_or_answer_reaches_a_row_or_the_note(monkeypatch):
    rows = []
    monkeypatch.setattr(log_detail, "FULL", True)
    monkeypatch.setattr(log_detail, "tool_row", lambda *args, **facts: rows.append((args, facts)))
    lines = []
    for n in range(5):
        lines += _mcp(n, {"prompt": "ARG-SECRET"}, _answer("ANSWER-SECRET"), error={"message": "ERROR-SECRET"})
    watch, steps = _feed(lines)
    assert watch.pending is not None  # The loop's note is written too.
    blob = json.dumps([steps.rows, rows, watch.note], default=str)
    assert not [word for word in ("ARG-SECRET", "ANSWER-SECRET", "ERROR-SECRET") if word in blob], blob
    assert [row["label"] for row in steps.rows] == ["image_nodes"] * 5
    assert [facts["tool"] for _args, facts in rows] == ["mcp_tool_call"] * 5
    assert [facts["mcp_tool"] for _args, facts in rows] == ["image_nodes"] * 5


def test_five_edits_of_one_file_in_a_row_are_not_a_loop_and_each_is_new_ground():
    lines = []
    for n in range(6):  # A file_change item says only the path and kind: nothing tells one edit from another.
        item = {"id": f"edit-{n}", "type": "file_change", "status": "completed",
                "changes": [{"path": "/work/app.py", "kind": "update"}]}
        lines += [{"type": "item.started", "item": item}, {"type": "item.completed", "item": item}]
    watch, _steps = _feed(lines)
    assert watch.pending is None and watch.new_steps == 6


def test_five_identical_commands_with_identical_output_still_stop_as_looping():
    lines = []
    for n in range(5):
        item = {"id": f"cmd-{n}", "type": "command_execution", "command": "ls /work",
                "aggregated_output": "app.py", "exit_code": 0, "status": "completed"}
        lines += [{"type": "item.started", "item": item}, {"type": "item.completed", "item": item}]
    watch, _steps = _feed(lines)
    assert watch.pending is not None and watch.pending.watch_reason == "looping"
