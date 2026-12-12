"""Source341a (baby step 6, last package): the log detail level. At "full", the default, AR's operation log gets a
row per tool use (cli_job.tool, harness.model_tools.tool) and per model turn (cli_job.turn, harness.model_tools.turn)
of a CLI job or a model's tool loop; at "normal" none. Rows carry typed facts only: never a step label, command, path,
tool input or result, model text, stderr or a file name the CLI made. A row never fails, blocks or changes the job.

The "real_child" tests run AR's real job runner (run_cli_job) with a stand-in CLI as a real child process in the real
job sandbox, once per parser's line shape: Codex's own lines; Grok's lines, read by Grok's real parser; and the real
Claude SDK worker on a stand-in claude_agent_sdk (its messages and raw stream events), read by Claude's real parser.
The model loop test runs AR's real tool loop with a scripted provider and one fixture tool. Stand-ins only: no
network, no login or key file of any kind is opened.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
import uuid
import warnings
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_runner, log_detail, model_call_watch
from agent_rocko import claude_sdk_worker as worker
from agent_rocko.cli_job_runner import JobSettings, _Steps, make_job_copy, run_cli_job
from agent_rocko.cli_job_watch import JobLimits, JobWatch
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_cli_job_live_checks import _claude_runtime
from .test_job_vouched_limit import SANDBOX

UI = Path(log_detail.__file__).resolve().parent / "ui"
ROW_TYPES = ("cli_job.tool", "cli_job.turn", "harness.model_tools.tool", "harness.model_tools.turn")
# Text that must never reach a row: commands, paths, tool input and output, titles, model text, file names.
NEVER = ("SECRET-PATH-AAA", "OUTPUT-BBB", "ARG-CCC", "FILE-DDD", "MODEL-TEXT-EEE", "THOUGHT-FFF", "TITLE-GGG",
         "RESULT-HHH", "FINAL-III", "probe")


@pytest.fixture
def log(tmp_path, monkeypatch):
    """AR's operation log, handed to the row writer as the app's start hands it over; full unless a test says."""
    main = OperationDebugLog(tmp_path / "log")
    monkeypatch.setattr(model_call_watch, "_log", main)
    monkeypatch.setattr(log_detail, "FULL", True)
    return main


def _rows(log, *types):
    text = log.path.read_text(encoding="utf-8") if log.path.exists() else ""
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    return [row for row in rows if row["event_type"] in (types or ROW_TYPES)]


def _clean(rows):
    """No forbidden text anywhere in the rows (their messages, details, correlation)."""
    blob = json.dumps(rows)
    return [word for word in NEVER if word in blob]


# --- The parsers' lines, as the job's owner thread hands them over ----------------------------------------------------

CODEX_LINES = [
    {"type": "thread.started"},
    {"type": "item.started", "item": {"id": "c1", "type": "command_execution", "command": "cat /SECRET-PATH-AAA/x"}},
    {"type": "item.completed", "item": {"id": "c1", "type": "command_execution", "command": "cat /SECRET-PATH-AAA/x",
                                        "aggregated_output": "OUTPUT-BBB", "exit_code": 2, "status": "completed"}},
    {"type": "item.started", "item": {"id": "c2", "type": "mcp_tool_call", "server": "srv",
                                      "tool": "look up/../" + "n" * 90, "arguments": {"q": "ARG-CCC"}}},
    {"type": "item.completed", "item": {"id": "c2", "type": "mcp_tool_call", "server": "srv",
                                        "tool": "look up/../" + "n" * 90, "arguments": {"q": "ARG-CCC"},
                                        "result": "OUTPUT-BBB", "status": "failed"}},
    {"type": "item.completed", "item": {"id": "c3", "type": "file_change", "status": "completed",
                                        "changes": [{"path": "/SECRET-PATH-AAA/FILE-DDD.py", "kind": "add"}]}},
    {"type": "item.completed", "item": {"id": "m", "type": "agent_message", "text": "MODEL-TEXT-EEE"}},
    {"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 20}},
]
GROK_LINES = [
    {"type": "thought", "data": "THOUGHT-FFF"},
    {"type": "usage", "usage": {"input_tokens": 50, "output_tokens": 5, "cache_read_input_tokens": 10}},
    {"type": "tool_call", "toolCallId": "g1", "toolName": "run_terminal_cmd", "title": "Run TITLE-GGG",
     "rawInput": {"command": "cat /SECRET-PATH-AAA/x"}},
    {"type": "tool_call_update", "toolCallId": "g1", "status": "completed",
     "rawOutput": {"exit_code": 0, "output_for_prompt": "OUTPUT-BBB"}},
    {"type": "tool_call", "toolCallId": "g2", "toolName": "read_file", "rawInput": {"path": "/SECRET-PATH-AAA"}},
    {"type": "tool_call_update", "toolCallId": "g2", "status": "failed", "rawOutput": {"output_for_prompt": "x"}},
    {"type": "usage", "usage": {"input_tokens": 70, "output_tokens": 9}},
    {"type": "text", "data": "MODEL-TEXT-EEE"},
    {"type": "end", "usage": {"input_tokens": 120, "output_tokens": 14}, "modelUsage": {}},
]
CLAUDE_LINES = [
    {"type": "job", "event": "model"},
    {"type": "job", "event": "tool_start", "id": "toolu_1", "name": "Bash", "label": "Bash {\"command\": \"cat /SECRET-PATH-AAA\"}"},
    {"type": "job", "event": "turn", "ms": 812.5, "model": "claude-stand-in", "stop_reason": "tool_use",
     "usage": {"input_tokens": 120, "cache_read_input_tokens": 30, "output_tokens": 17}},
    {"type": "job", "event": "tool_done", "id": "toolu_1", "name": "Bash", "step": "s", "result": "r",
     "label": "Bash {\"command\": \"cat /SECRET-PATH-AAA\"}", "is_error": True},
    {"type": "job", "event": "turn", "ms": 300.0, "model": "claude-stand-in", "stop_reason": "end_turn",
     "usage": {"input_tokens": 150, "output_tokens": 5}},
    {"type": "job", "event": "result", "text": "FINAL-III"},
]
SHAPES = {"codex": (cli_job_runner.codex_line, CODEX_LINES), "grok": (cli_job_runner.grok_line, GROK_LINES),
          "claude": (cli_job_runner.claude_line, CLAUDE_LINES)}


def _parse(shape):
    parse, lines = SHAPES[shape]
    watch, steps = JobWatch(), _Steps()
    steps.job = "job-341a"
    for line in lines:
        parse(json.loads(json.dumps(line)), watch, steps)
    return watch, steps


def _what_the_job_keeps(watch, steps):
    """Everything a parser's work leaves for the job: its steps (time stamps aside), final text, usage, watch."""
    summary = watch.summary()
    return ([{key: value for key, value in row.items() if key != "at"} for row in steps.rows], steps.final_text,
            steps.usage, steps.largest_prompt_tokens, steps.reported_model,
            {key: summary.get(key) for key in ("state", "events", "steps", "new_steps")})


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_rows_at_full_and_none_at_normal(log, monkeypatch, shape):
    _parse(shape)
    rows = _rows(log)
    expected_tools = {"codex": ["command_execution", "mcp_tool_call", "file_change"],
                      "grok": ["run_terminal_cmd", "read_file"], "claude": ["Bash"]}[shape]
    assert [row["details"]["tool"] for row in rows if row["event_type"] == "cli_job.tool"] == expected_tools
    turns = [row["details"] for row in rows if row["event_type"] == "cli_job.turn"]
    if shape == "codex":
        assert turns == [], "Codex gives one total for the whole job, no per-call facts: no turn row"
    elif shape == "grok":
        assert [(turn["turn"], turn["input_tokens"], turn["output_tokens"]) for turn in turns] == [(1, 50, 5), (2, 70, 9)]
        assert turns[0]["cache_read_input_tokens"] == 10
    else:
        assert [(turn["turn"], turn["model"], turn["finish_reason"], turn["stream_ms"], turn["output_tokens"])
                for turn in turns] == [(1, "claude-stand-in", "tool_use", 812.5, 17), (2, "claude-stand-in", "end_turn",
                                                                                     300.0, 5)]
    for row in rows:
        assert row["component"] == "harness.cli-job" and row["details"]["job_root"] == "job-341a"
        # STEP1-D (F4): a CLI's own tool that ended with an error says "returned_error" (the model's working data,
        # no failure of AR).
        assert row["level"] == "INFO" and row["outcome"] in ("completed", "returned_error")
    tools = [row for row in rows if row["event_type"] == "cli_job.tool"]
    assert [row["details"]["index"] for row in tools] == list(range(1, len(tools) + 1))
    monkeypatch.setattr(log_detail, "FULL", False)
    before = len(_rows(log, *ROW_TYPES))
    _parse(shape)
    assert len(_rows(log)) == before, "normal: none of these rows"


def test_each_tool_row_says_how_it_ended_and_how_long_it_took(log):
    _parse("codex")
    _parse("grok")
    _parse("claude")
    tools = [row for row in _rows(log, "cli_job.tool")]
    facts = [(row["details"]["tool"], row["outcome"], row["details"].get("exit_code"), row["details"].get("status"),
              row["details"].get("is_error")) for row in tools]
    assert facts == [
        # STEP1-D (F4): a CLI's own tool that ended with an error (a non-zero exit too) is "returned_error", its
        # exit code, status and is_error kept as they were; none of these is an AR tool (mcp__ar__...).
        ("command_execution", "returned_error", 2, "completed", None),
        ("mcp_tool_call", "returned_error", None, "failed", None),
        ("file_change", "completed", None, "completed", None),
        ("run_terminal_cmd", "completed", 0, "completed", None),
        ("read_file", "returned_error", None, "failed", None),
        ("Bash", "returned_error", None, None, True)]
    started = [row for row in tools if row["details"]["tool"] != "file_change"]  # file_change never said it started
    assert all(type(row["details"]["duration_ms"]) is float and row["details"]["duration_ms"] >= 0 for row in started)
    assert "duration_ms" not in tools[2]["details"]
    assert "mcp_tool" not in tools[1]["details"] and tools[1]["details"]["withheld"] == ["mcp_tool"]
    assert "lookup" not in json.dumps(tools), "an unsafe name reaches no row in any form, not even cleaned or cut"
    assert [row["details"]["tool_call_id"] for row in tools[3:]] == ["g1", "g2", "toolu_1"]


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_no_label_input_path_output_or_model_text_in_any_row(log, shape):
    watch, steps = _parse(shape)
    rows = _rows(log)
    assert rows and _clean(rows) == [], _clean(rows)
    assert "SECRET-PATH-AAA" in json.dumps(list(steps.rows)), "the job's own steps still hold their labels"


@pytest.mark.parametrize("shape", sorted(SHAPES))
@pytest.mark.parametrize("where", ["record_step", "log_detail"])
def test_a_raising_writer_leaves_the_parser_s_result_and_the_job_s_steps_identical(log, monkeypatch, shape, where):
    kept = _what_the_job_keeps(*_parse(shape))
    monkeypatch.setattr(log_detail, "FULL", False)
    normal = _what_the_job_keeps(*_parse(shape))

    def broken(*args, **kwargs):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(log_detail, "FULL", True)
    if where == "record_step":
        monkeypatch.setattr(model_call_watch, "record_step", broken)
        monkeypatch.setattr(model_call_watch, "_log", None)
    else:  # The row function itself raises: the parser's guard holds.
        monkeypatch.setattr(log_detail, "tool_row", broken)
        monkeypatch.setattr(log_detail, "turn_row", broken)
    assert _what_the_job_keeps(*_parse(shape)) == kept == normal


def test_the_row_functions_never_raise_and_drop_what_is_not_a_typed_fact(log, monkeypatch):
    log_detail.tool_row("cli_job.tool", tool=object(), outcome=["x"], component="c", duration_ms="12",
                        exit_code=True, is_error="yes", index="3", correlation={"job_id": 7, "run_id": "r"})
    row, = _rows(log)
    assert row["details"] == {"tool": "unknown", "name_withheld": True,
                              "withheld": ["correlation.job_id"]} and row["outcome"] == "observed"  # Source345a
    assert row["correlation"].get("run_id") == "r" and "job_id" not in row["correlation"]

    def broken(*args, **kwargs):
        raise RuntimeError("the log is gone")
    monkeypatch.setattr(model_call_watch, "record_step", broken)
    assert log_detail.tool_row("cli_job.tool", tool="t", outcome="completed", component="c") is None
    assert log_detail.turn_row("cli_job.turn", turn=1, component="c", usage={"input_tokens": 1}) is None


# --- The Claude worker's own lines ----------------------------------------------------------------------------------------

def _start(identity, tokens):
    return {"type": "message_start", "message": {"id": identity, "model": "claude-stand-in", "content": [],
                                                 "usage": {"input_tokens": tokens, "output_tokens": 1}}}


def _said(run):
    printed = io.StringIO()
    with redirect_stdout(printed):
        run()
    return [json.loads(line) for line in printed.getvalue().splitlines()]


def test_the_worker_says_one_turn_per_api_response_from_its_raw_stream_events():
    responses = {}
    events = [_start("msg_1", 120),
              {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "MODEL-TEXT-EEE"}},
              {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 17}},
              {"type": "message_stop"},
              {"type": "message_delta", "usage": {"output_tokens": 99}},  # After the stop: no response is open.
              {"type": "message_stop"}]
    lines = _said(lambda: [worker._turn_event(event, responses) for event in [*events, "not a dict"]])
    assert len(lines) == 1 and "MODEL-TEXT-EEE" not in json.dumps(lines)
    line, = lines
    assert (line["type"], line["event"], line["model"], line["stop_reason"]) == ("job", "turn", "claude-stand-in",
                                                                                 "tool_use")
    assert line["usage"] == {"input_tokens": 120, "output_tokens": 17} and "nested" not in line
    assert type(line["ms"]) is float and line["ms"] >= 0 and responses == {}
    # A response whose stop never came is said at the same parent's next start, and nothing is said twice.
    lines = _said(lambda: [worker._turn_event(_start("msg_2", 7), responses),
                           worker._turn_event(_start("msg_3", 8), responses),
                           worker._turn_event({"type": "message_stop"}, responses),
                           worker._turn_event({"type": "message_stop"}, responses)])
    assert [line["usage"]["input_tokens"] for line in lines] == [7, 8]


def test_s3_interleaved_responses_of_different_parents_keep_their_own_facts():
    responses = {}
    lines = _said(lambda: [
        worker._turn_event(_start("msg_own", 100), responses, None),
        worker._turn_event(_start("msg_nested", 5), responses, "toolu_parent"),
        worker._turn_event({"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                            "usage": {"output_tokens": 3}}, responses, "toolu_parent"),
        worker._turn_event({"type": "message_delta", "delta": {"stop_reason": "tool_use"},
                            "usage": {"output_tokens": 40}}, responses, None),
        worker._turn_event({"type": "message_stop"}, responses, "toolu_parent"),
        worker._turn_event({"type": "message_stop"}, responses, None)])
    assert [(line["usage"], line["stop_reason"], line.get("nested")) for line in lines] == [
        ({"input_tokens": 5, "output_tokens": 3}, "end_turn", True),
        ({"input_tokens": 100, "output_tokens": 40}, "tool_use", None)]
    assert responses == {}


class _Event:
    def __init__(self, event, parent=None):
        self.event, self.parent_tool_use_id = event, parent


def _stand_in_sdk(messages, error):
    class ClaudeAgentOptions:
        def __init__(self, **options):
            self.__dict__.update(options)

    class AssistantMessage:
        pass

    class ResultMessage:
        pass

    class SystemMessage:
        pass

    async def query(*, prompt, options):
        for message in messages:
            yield message
        raise error
    return SimpleNamespace(ClaudeAgentOptions=ClaudeAgentOptions, StreamEvent=_Event,
                           AssistantMessage=AssistantMessage, ResultMessage=ResultMessage,
                           SystemMessage=SystemMessage, query=query)


def test_s3_a_stream_left_by_an_exception_still_says_every_open_response():
    import asyncio
    # Single-agent run_job flushes its open response when the stream raises an exception.
    sdk = _stand_in_sdk([_Event(_start("msg_own", 11))], RuntimeError("the stream broke"))

    def run():
        with pytest.raises(RuntimeError, match="the stream broke"):
            asyncio.run(worker.run_job("p", model="m", effort="low", max_output_tokens=10, timeout_seconds=5,
                                       proxy_port=1, internet=False, sdk=sdk))
    lines = _said(run)
    turns = [line for line in lines if line.get("event") == "turn"]
    assert [(line["usage"]["input_tokens"], line.get("nested")) for line in turns] == [(11, None)], lines
    assert [line["event"] for line in lines if line.get("event") != "turn"] == ["model"], (
        "nothing else the worker prints changed")

    # Single-agent run_job still refuses a parent-tagged event, and flushes any prior open response.
    nested_sdk = _stand_in_sdk([_Event(_start("msg_own", 11)), _Event(_start("msg_nested", 12), "toolu_parent")],
                               RuntimeError("should refuse before this"))

    def run_nested():
        with pytest.raises(worker.SdkBoundaryError, match="nested agent"):
            asyncio.run(worker.run_job("p", model="m", effort="low", max_output_tokens=10, timeout_seconds=5,
                                       proxy_port=1, internet=False, sdk=nested_sdk))
    nested_lines = _said(run_nested)
    assert [(line["usage"]["input_tokens"], line.get("nested"))
            for line in nested_lines if line.get("event") == "turn"] == [(11, None)], nested_lines

    # _TurnsSaid flushes every interleaved open response (top-level and nested) on exception.
    responses = {}

    def flush_multi():
        async def _inner():
            async with worker._TurnsSaid(responses):
                worker._turn_event(_start("msg_own", 11), responses, None)
                worker._turn_event(_start("msg_nested", 12), responses, "toolu_parent")
                raise RuntimeError("the stream broke")

        with pytest.raises(RuntimeError, match="the stream broke"):
            asyncio.run(_inner())
    multi_lines = _said(flush_multi)
    multi_turns = [line for line in multi_lines if line.get("event") == "turn"]
    assert sorted((line["usage"]["input_tokens"], line.get("nested")) for line in multi_turns) == [
        (11, None), (12, True)], multi_lines


# --- S2: a turn line moves none of the watch's judgements -------------------------------------------------------------

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        self.now += 0.5
        return self.now


def _watch_state(lines):
    watch, steps = JobWatch(clock=_Clock()), _Steps()
    for line in lines:
        cli_job_runner.claude_line(json.loads(json.dumps(line)), watch, steps)
    summary = watch.summary()
    return ({key: getattr(watch, key) for key in ("events", "last_progress_at", "last_event_at",
                                                    "last_model_event_at", "steps", "new_steps")},
            {key: summary.get(key) for key in ("state", "events", "steps", "new_steps")})


@pytest.mark.parametrize("level", [True, False], ids=["full", "normal"])
def test_s2_the_watch_s_whole_state_is_the_same_with_and_without_turn_lines(log, monkeypatch, level):
    monkeypatch.setattr(log_detail, "FULL", level)
    without = [line for line in CLAUDE_LINES if line.get("event") != "turn"]
    assert _watch_state(CLAUDE_LINES) == _watch_state(without)
    assert len(_rows(log, "cli_job.turn")) == (2 if level else 0)


# --- S1: names and words are kept whole or not at all ----------------------------------------------------------------

UNSAFE = {"path": "dir/SECRETNAME file.txt", "sentence": "Read the SECRETNAME file now.",
          "huge": "SECRETNAME" + "x" * (1 << 20), "long": "SECRETNAME" + "a" * 55}


@pytest.mark.parametrize("kind", sorted(UNSAFE))
def test_s1_an_unsafe_name_or_word_reaches_no_row_in_any_form(log, kind):
    value = UNSAFE[kind]
    assert len(UNSAFE["long"]) == 65
    log_detail.tool_row("cli_job.tool", tool=value, outcome=value, component="harness.cli-job", status=value,
                        error_code=value, mcp_tool=value, job_root=value, tool_call_id=value,
                        correlation={"run_id": value} if kind != "long" else None)  # IDs: the log's 512 (below)
    log_detail.turn_row("cli_job.turn", turn=1, component="harness.cli-job", finish_reason=value, model=value,
                        job_root=value, outcome=value)
    tool, turn = _rows(log)
    assert "SECRET" not in json.dumps([tool, turn]), "not whole, not cleaned, not cut"
    assert tool["details"]["tool"] == "unknown" and tool["details"]["name_withheld"] is True
    named = [] if kind == "long" else ["correlation.run_id"]  # Source345a: an ID left out is named too.
    assert sorted(tool["details"]["withheld"]) == [*named, "error_code", "job_root", "mcp_tool", "status",
                                                   "tool_call_id"]
    assert sorted(turn["details"]["withheld"]) == ["finish_reason", "job_root", "model"]
    assert tool["outcome"] == "observed" and turn["outcome"] == "completed" and "run_id" not in tool["correlation"]


def test_s1_a_correlation_id_is_kept_whole_up_to_the_log_s_own_task_id_length_or_not_at_all():
    assert log_detail._ids({"run_id": "chat-" + "a" * 507, "job_id": "x" * 513, "lease_id": "a b",
                            "workload_id": "w/1", "request_id": "req-1"}) == {"run_id": "chat-" + "a" * 507,
                                                                               "workload_id": "w/1",  # Source345a
                                                                               "request_id": "req-1"}


def test_s1_a_long_value_is_refused_before_any_pattern_work(monkeypatch):
    asked = []

    class _Spy:
        def fullmatch(self, value):
            asked.append(len(value))
            return None
    for name in ("_NAME", "_MODEL", "_WORD", "_ID"):
        monkeypatch.setattr(log_detail, name, _Spy())
    huge = "a" * (1 << 20)
    assert (log_detail.safe_name(huge), log_detail.model_name(huge), log_detail.word(huge)) == (None, None, None)
    assert log_detail._ids({"run_id": huge}) == {} and asked == []
    log_detail.safe_name("command_execution")
    assert asked == [17], "a value of the right length is checked in full"


def test_s1_safe_names_and_words_are_kept_whole():
    assert log_detail.safe_name("mcp__server__look-up.v2") == "mcp__server__look-up.v2"
    assert log_detail.safe_name("a" * 64) == "a" * 64 and log_detail.safe_name("a" * 65) is None
    assert log_detail.model_name("openai/gpt-oss-120b@2") == "openai/gpt-oss-120b@2"
    assert log_detail.safe_name("openai/gpt") is None and log_detail.word("end:turn") is None
    assert log_detail.word("tool_use") == "tool_use" and log_detail.word("x" * 49) is None


# --- S5: a started tool is held guarded and bounded --------------------------------------------------------------------

def test_s5_tool_begun_keeps_only_a_short_string_key_and_a_whole_name_and_never_raises(log, monkeypatch):
    steps = _Steps()
    steps.tool_begun("k" * 257, "Bash")
    steps.tool_begun(["not", "a", "string"], "Bash")
    steps.tool_begun("t1", "dir/SECRETNAME file")
    steps.tool_begun("t2", "Bash")
    assert sorted(steps.began) == ["t1", "t2"]
    assert steps.began["t1"][1:] == (None, True) and steps.began["t2"][1:] == ("Bash", False)
    steps.tool_row("t1", failed=False)
    row, = _rows(log, "cli_job.tool")
    assert row["details"]["tool"] == "unknown" and row["details"]["name_withheld"] is True
    assert "SECRET" not in json.dumps(row)

    def broken(*args, **kwargs):
        raise RuntimeError("no")
    monkeypatch.setattr(log_detail, "safe_name", broken)
    assert steps.tool_begun("t3", "Bash") is None and "t3" not in steps.began


# --- Real child processes through the whole job runner --------------------------------------------------------------------

STAND_IN = r'''#!{python} -I
import json, sys, time
scenario = sys.stdin.read().strip().splitlines()[-1]
lines = json.loads(open(sys.argv[0] + ".lines.json").read())[scenario]
open("app.py", "w").write("print('two')\n")  # The job's work: a real edit in its copy.
for line in lines:
    print(json.dumps(line), flush=True)
    time.sleep(0.02)
'''


@pytest.fixture
def area():
    """A project with one commit, on a short path of this build's own (a job's proxy socket must fit 107 bytes)."""
    root = Path("/var/tmp/ar-p341a-t") / uuid.uuid4().hex[:6]
    project = root / "project"
    project.mkdir(parents=True)
    (project / "app.py").write_text("print('one')\n")
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@t.invalid", "commit", "-qm", "base"]):
        subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)
    (root / "prog" / "bin").mkdir(parents=True)
    fake = root / "prog" / "bin" / "fakecli"
    fake.write_text(STAND_IN.format(python=sys.executable))
    fake.chmod(0o755)
    Path(str(fake) + ".lines.json").write_text(json.dumps({"codex": CODEX_LINES, "grok": GROK_LINES}))
    yield SimpleNamespace(root=root, project=project, fake=fake)
    shutil.rmtree(root, ignore_errors=True)


CLAUDE_SDK = r'''"""A stand-in for claude_agent_sdk: one job of two API responses, with the raw stream events the managed
runtime's SDK hands over (include_partial_messages), a tool use and its result."""
from dataclasses import dataclass, field

from .types import StreamEvent


class ClaudeAgentOptions:
    def __init__(self, **options):
        self.__dict__.update(options)


@dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict


@dataclass
class ToolResultBlock:
    tool_use_id: str
    content: object
    is_error: bool = False


@dataclass
class AssistantMessage:
    content: list
    error: object = None


@dataclass
class UserMessage:
    content: list


@dataclass
class SystemMessage:
    subtype: str = ""


@dataclass
class ResultMessage:
    result: str
    subtype: str = "success"
    is_error: bool = False
    terminal_reason: str = "completed"
    num_turns: int = 2
    usage: dict = field(default_factory=dict)
    api_error_status: int = None


def _response(identity, stop, usage_in, usage_out, content):
    yield StreamEvent({"type": "message_start", "message": {"id": identity, "model": "claude-stand-in",
                                                             "usage": usage_in}})
    yield StreamEvent({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "MODEL-TEXT-EEE"}})
    yield AssistantMessage(content)
    yield StreamEvent({"type": "message_delta", "delta": {"stop_reason": stop}, "usage": usage_out})
    yield StreamEvent({"type": "message_stop"})


async def query(*, prompt, options):
    open("app.py", "w").write("print('two')\n")
    for message in _response("msg_1", "tool_use", {"input_tokens": 120, "cache_read_input_tokens": 30},
                             {"output_tokens": 17},
                             [ToolUseBlock("toolu_1", "Bash", {"command": "cat /SECRET-PATH-AAA/FILE-DDD"})]):
        yield message
    yield UserMessage([ToolResultBlock("toolu_1", "OUTPUT-BBB RESULT-HHH", False)])
    for message in _response("msg_2", "end_turn", {"input_tokens": 150}, {"output_tokens": 5}, []):
        yield message
    yield ResultMessage("FINAL-III", usage={"input_tokens": 270, "output_tokens": 22})
'''


def _claude_adapter(area):
    release = _claude_runtime(area.root / "state")
    inside = f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages/claude_agent_sdk"
    (release / inside / "__init__.py").write_text(CLAUDE_SDK)
    (release / inside / "types.py").write_text(
        "class StreamEvent:\n    def __init__(self, event):\n        self.event = event\n"
        "        self.parent_tool_use_id = None\n")
    return SimpleNamespace(provider_name="claude-sdk", login_environment_name=None, reasoning_effort="medium",
                           process_group_recovery_supported=True, service_tier=None, environment={},
                           executable="/nonexistent/python", managed_sdk_state_root=area.root / "state",
                           route=SimpleNamespace(model="stand-in", provider_id="test.fake-claude"))


def _job(area, monkeypatch, shape, run_name):
    """One whole job through run_cli_job. Codex and Grok lines come from the stand-in CLI (Grok's through Grok's real
    parser); Claude's from the real worker on the stand-in SDK."""
    if shape == "claude":
        adapter = _claude_adapter(area) if not hasattr(area, "claude") else area.claude
        area.claude = adapter
    else:
        adapter = SimpleNamespace(
            provider_name="codex", login_environment_name=None, process_group_recovery_supported=True,
            reasoning_effort=None, service_tier=None, executable=str(area.fake), environment={},
            route=SimpleNamespace(model="configured-default", provider_id="test.fake-cli"))
        if shape == "grok":
            monkeypatch.setitem(cli_job_runner.PARSERS, "codex", cli_job_runner.grok_line)
    copy = make_job_copy(area.project, area.root / run_name / "copy")
    try:
        return run_cli_job(adapter, copy=copy, prompt=shape, job_root=area.root / run_name / "job",
                           settings=JobSettings(limits=JobLimits(no_progress_seconds=60.0)))
    finally:
        monkeypatch.setitem(cli_job_runner.PARSERS, "codex", cli_job_runner.codex_line)


def _outcome_facts(outcome):
    return (outcome.ok, outcome.code, outcome.stopped_by, outcome.returncode, outcome.final_text,
            [{key: value for key, value in row.items() if key != "at"} for row in outcome.steps],
            {key: outcome.watch.get(key) for key in ("state", "events", "steps", "new_steps")},
            outcome.diff.get("patch_files"), outcome.diff.get("patch_bytes"))


@SANDBOX
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_real_child_a_whole_job_at_full_writes_its_rows_and_a_raising_writer_or_normal_changes_nothing(
        area, log, monkeypatch, shape):
    full = _job(area, monkeypatch, shape, "full")
    assert full.ok and full.code is None, (full.code, full.stopped_by, full.message)
    rows = _rows(log)
    tools = [row["details"]["tool"] for row in rows if row["event_type"] == "cli_job.tool"]
    turns = [row["details"] for row in rows if row["event_type"] == "cli_job.turn"]
    assert tools == {"codex": ["command_execution", "mcp_tool_call", "file_change"],
                     "grok": ["run_terminal_cmd", "read_file"], "claude": ["Bash"]}[shape]
    assert len(turns) == {"codex": 0, "grok": 2, "claude": 2}[shape]
    if shape == "claude":  # The worker's turn lines: the stream's own usage, model and stop reason per response.
        assert [(t["model"], t["finish_reason"], t["input_tokens"], t["output_tokens"]) for t in turns] == [
            ("claude-stand-in", "tool_use", 120, 17), ("claude-stand-in", "end_turn", 150, 5)]
        assert turns[0]["cache_read_input_tokens"] == 30 and type(turns[0]["stream_ms"]) is float
        assert "latency_ms" not in turns[0], "a Claude job's response time is its stream time, not a latency"
        bash, = [row for row in rows if row["event_type"] == "cli_job.tool"]
        assert bash["outcome"] == "completed" and bash["details"]["is_error"] is False
    assert all(row["details"]["job_root"] == "job" for row in rows)
    assert _clean(rows) == [], _clean(rows)
    record = json.loads((Path(full.records) / "job.json").read_text())
    assert record["steps"] and len(record["steps"]) == len(tools), "the job's own steps are as before"

    def broken(*args, **kwargs):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(model_call_watch, "record_step", broken)
    raising = _job(area, monkeypatch, shape, "raising")
    monkeypatch.undo()
    monkeypatch.setattr(model_call_watch, "_log", log)
    monkeypatch.setattr(log_detail, "FULL", False)
    counted = len(_rows(log))
    normal = _job(area, monkeypatch, shape, "normal")
    assert len(_rows(log)) == counted, "normal: none of these rows"
    assert _outcome_facts(full) == _outcome_facts(raising) == _outcome_facts(normal)


# --- The model's tool loop ----------------------------------------------------------------------------------------------

def test_the_model_loop_writes_a_turn_row_per_fresh_call_and_a_tool_row_per_tool_use(tmp_path, log, monkeypatch):
    from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelUsage
    from agent_rocko.model_tool_contracts import ModelToolCall
    from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner

    class _Counted(_ScriptedProvider):
        def execute(self, request, **kwargs):
            result = super().execute(request, **kwargs)
            return replace(result, usage=ModelUsage(40, 6, 46), cached_prompt_tokens=12, request_bytes=900,
                           response_bytes=300)

    (tmp_path / "env").mkdir()
    (tmp_path / "env2").mkdir()
    env, effects = _environment(tmp_path / "env"), []
    registry = _fixture_registry(lambda _ctx, args: effects.append(args["value"]) or args)
    provider = _Counted(env.binding.route, [
        ("", (ModelToolCall("call-1", "fixture_operation", {"value": 3}),)),
        ("MODEL-TEXT-EEE", ()),
    ])
    request = ModelRequest("detail-341a", (ModelMessage("user", "Do it once."),), max_output_tokens=512, stream=False)
    runner, _ = _turn_runner(env, provider, registry, max_turns=3)
    result = runner.run(request)
    assert result.final_result.content == "MODEL-TEXT-EEE" and effects == [3]
    rows = _rows(log)
    assert [row["event_type"] for row in rows] == [
        "harness.model_tools.turn", "harness.model_tools.tool", "harness.model_tools.turn"]
    first, tool, last = (row["details"] for row in rows)
    assert (first["turn"], first["tool_call_count"], first["finish_reason"], first["prompt_tokens"],
            first["completion_tokens"], first["cached_prompt_tokens"], first["request_bytes"]) == (
        1, 1, "tool_calls", 40, 6, 12, 900)
    assert (last["turn"], last["tool_call_count"], last["finish_reason"]) == (2, 0, "stop")
    assert first["model"] and type(first["latency_ms"]) is float
    assert (tool["tool"], tool["turn"], tool["index"], tool["status"], tool["replayed"]) == (
        "fixture.operation", 1, 1, "succeeded", False)
    assert rows[1]["outcome"] == "completed" and tool["argument_bytes"] == len('{"value":3}')
    assert type(tool["result_bytes"]) is int and tool["result_bytes"] > 0
    assert type(tool["duration_ms"]) is float and tool["duration_ms"] >= 0
    assert all(row["component"] == "mediated_model_tool_runner" for row in rows)
    # A turn row names the request of its own model call (as provider.completed does), not the chat's request.
    assert [row["correlation"]["request_id"] for row in rows if row["event_type"].endswith(".turn")] == [
        sent.request_id for sent in provider.requests]
    assert {row["correlation"]["run_id"] for row in rows} == {rows[0]["correlation"]["run_id"]}
    assert _clean(rows) == [], _clean(rows)
    # Normal: the same run writes none of them, and its result is the same.
    monkeypatch.setattr(log_detail, "FULL", False)
    env2 = _environment(tmp_path / "env2")
    provider2 = _Counted(env2.binding.route, [
        ("", (ModelToolCall("call-1", "fixture_operation", {"value": 3}),)),
        ("MODEL-TEXT-EEE", ()),
    ])
    runner2, _ = _turn_runner(env2, provider2, _fixture_registry(lambda _ctx, args: args), max_turns=3)
    assert runner2.run(request).final_result.content == "MODEL-TEXT-EEE"
    assert len(_rows(log)) == 3


# --- The setting -------------------------------------------------------------------------------------------------------

def test_the_start_level_is_read_from_the_environment_and_full_is_the_default(monkeypatch):
    # The value AR starts with; a save in the running app then sets LEVEL again (test_settings_live).
    for value, expected in ((None, "full"), ("normal", "normal"), ("full", "full"), (" Normal ", "normal"),
                            ("verbose", "full")):
        if value is None:
            monkeypatch.delenv("AR_LOG_DETAIL", raising=False)
        else:
            monkeypatch.setenv("AR_LOG_DETAIL", value)
        assert log_detail.level_from_environment() == expected
    assert log_detail.LEVEL in log_detail.LEVELS and log_detail.FULL == (log_detail.LEVEL == "full")


def test_the_setting_is_checked_exported_only_when_chosen_shown_on_the_page_and_in_the_settings_row(
        tmp_path, monkeypatch):
    from agent_rocko import cli
    from agent_rocko.harness_settings import defaults, normalize_settings, startup_environment
    snapshot = lambda settings: {"settings": settings, "revision": 1, "sha256": "0" * 64}  # noqa: E731
    assert "AR_LOG_DETAIL" not in startup_environment(snapshot(defaults()), {}), "unset: full, the code's default"
    for level in ("normal", "full"):
        exported = startup_environment(snapshot(normalize_settings({**defaults(), "log_detail": level})), {})
        assert exported["AR_LOG_DETAIL"] == level
    for wrong in ("verbose", "", None, 1):
        with pytest.raises(ValueError):
            normalize_settings({**defaults(), "log_detail": wrong})
    page = (UI / "endpoint-settings.js").read_text(encoding="utf-8")
    start = page.index("harnessDraft.log_detail")
    # The owner (2026-11-24): a saved level applies in the running app (harness_settings_live), so the hint says so.
    assert "No restart needed." in page[start:start + 1500] and '["normal", "Normal"]' in page[start:start + 1500]
    assert "Applies on restart." not in page[start:start + 1500]
    monkeypatch.setattr(cli, "_READ_LOGS", {})
    main = OperationDebugLog(tmp_path / "m")
    cli._start_log_index(main).stop()
    row, = [json.loads(line) for line in main.path.read_text(encoding="utf-8").splitlines()
            if json.loads(line)["event_type"] == "operation_log.settings"]
    assert row["details"]["log_detail"] == log_detail.LEVEL


# --- What a row costs while another process rotates the log --------------------------------------------------------------

ROTATOR = r'''
import sys, time
sys.path[:0] = {paths!r}
from agent_rocko.operation_debug_log import OperationDebugLog
log = OperationDebugLog(sys.argv[1], max_file_bytes=8192, max_record_bytes=4096)
ends, rotations = time.monotonic() + float(sys.argv[2]), 0
print("ready", flush=True)
while time.monotonic() < ends:
    before = log.path.stat().st_ino if log.path.exists() else None
    log.emit(level="INFO", event_type="rotator.row", component="test", message="x" * 3000, details={{}},
             outcome="observed")
    rotations += (log.path.stat().st_ino != before) if before is not None else 0
print("rotations", rotations, flush=True)
'''


def _time_rows(count):
    taken = []
    for number in range(count):
        started = time.perf_counter()
        log_detail.tool_row("cli_job.tool", tool="command_execution", outcome="completed",
                            component="harness.cli-job", index=number, duration_ms=1.0, exit_code=0,
                            job_root="job-341a")
        taken.append((time.perf_counter() - started) * 1000)
    return taken


def test_a_row_written_while_another_process_rotates_the_log_waits_only_for_the_rename(tmp_path, monkeypatch):
    """The number asked for: a row's time on its own and while another process rotates the same log over and over
    (each rotation is a rename under the log's process lock). Reported as a warning in the run's summary."""
    root = tmp_path / "log"
    main = OperationDebugLog(root)
    monkeypatch.setattr(model_call_watch, "_log", main)
    monkeypatch.setattr(log_detail, "FULL", True)
    alone = _time_rows(500)
    child = subprocess.Popen([sys.executable, "-c", ROTATOR.format(paths=[p for p in sys.path if p]), str(root), "4"],
                             stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "ready"
        busy = _time_rows(2000)
        rotations = int(child.stdout.readline().split()[1])
    finally:
        child.wait(timeout=30)
    assert rotations > 50, rotations

    def numbers(taken):
        ordered = sorted(taken)
        return {"p50_ms": round(statistics.median(ordered), 3),
                "p99_ms": round(ordered[int(len(ordered) * 0.99) - 1], 3), "max_ms": round(ordered[-1], 3)}
    report = {"alone": numbers(alone), "while_rotating": numbers(busy), "rotations": rotations,
              "rows_while_rotating": len(busy)}
    warnings.warn("341a lock wait: " + json.dumps(report, sort_keys=True))
    assert report["while_rotating"]["max_ms"] < 2000, report
