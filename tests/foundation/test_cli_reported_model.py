"""Source297 (auditor 081500): the model a CLI says it used is the one AR records and shows. Grok names it only as the
key of `modelUsage` on its `end` line; Codex's stream names none, so it stays the requested value. The lines below are
real ones from AR's own job records, with text, ids and timings removed."""
import json
from types import SimpleNamespace

from agent_rocko.cli_job_runner import _context_report, _Steps, claude_line, grok_line
from agent_rocko.cli_job_watch import JobWatch
from agent_rocko.native_cli_provider import _codex_result, _grok_result, model_usage_main

# Grok's end line as AR received it in trial run PR5T2 (2026-11-09), message text removed.
GROK_END = {"type": "end", "stopReason": "end_turn",
            "usage": {"input_tokens": 1200, "output_tokens": 40},
            "modelUsage": {"grok-4.7-build": {"inputTokens": 1200, "outputTokens": 40}}}
# Codex's events as AR received them (run 1's reviewer), text removed: no event names a model.
CODEX = [{"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"},
         {"type": "item.completed", "item": {"id": "i", "type": "agent_message", "text": "ok"}},
         {"type": "turn.completed", "usage": {"input_tokens": 9, "cached_input_tokens": 0, "output_tokens": 2,
                                              "reasoning_output_tokens": 0}}]


def _lines(*rows):
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def _process(stdout):
    return SimpleNamespace(stdout=stdout, stdout_lines=[(line, 1) for line in stdout.splitlines()],
                           completed_monotonic_ns=2)


def test_grok_names_its_model_in_model_usage_and_ar_records_it():
    stream = _lines({"type": "text", "data": "Hello"}, GROK_END)
    assert _grok_result(_process(stream), "configured-default").observed_model == "grok-4.7-build"
    # More than one model: the one that answered wrote the most; a helper that wrote little is not it.
    assert model_usage_main({"grok-helper": {"outputTokens": 3}, "grok-4.7-build": {"outputTokens": 40}}) == (
        "grok-4.7-build")
    assert model_usage_main({}) is None and model_usage_main(["grok-4.7"]) is None


def test_a_grok_own_tools_job_records_the_model_from_its_end_line():
    steps, watch = _Steps(), JobWatch()
    for row in ({"type": "text", "data": "done"}, GROK_END):
        grok_line(row, watch, steps)
    assert _context_report(None, "grok", steps)["model"] == "grok-4.7-build"


def test_claude_job_uses_response_model_without_a_context_window():
    steps, watch = _Steps(), JobWatch()
    steps.result_shape = {"model_usage": [{"model": "aggregate", "numbers": {"outputTokens": 40}}]}
    assert _context_report(None, "claude-sdk", steps)["model"] == "aggregate"
    for model, nested in (("answering-model", False), ("side-task", True)):
        claude_line({"type": "job", "event": "turn", "model": model, "nested": nested}, watch, steps)
    assert _context_report(None, "claude-sdk", steps)["model"] == "answering-model"


def test_codex_names_no_model_so_the_requested_one_stays():
    assert _codex_result(_process(_lines(*CODEX)), "configured-default").observed_model == "configured-default"
