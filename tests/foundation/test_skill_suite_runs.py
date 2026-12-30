"""Tests for skill_suite_runs dynamic output headroom and low internal effort."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_rocko.skill_suite_runs import (
    SUITE_ANSWER_MAX_TOKENS,
    SUITE_THINKING_MAX_TOKENS,
    SUITE_THINKING_MIN_CONTEXT,
    ExecutorRunner,
    _suite_output_tokens,
)


@pytest.mark.parametrize(
    "attrs,expected",
    [
        ({}, SUITE_THINKING_MAX_TOKENS),
        ({"context_tokens": SUITE_THINKING_MIN_CONTEXT, "model_output_tokens": 8192}, SUITE_THINKING_MAX_TOKENS),
        ({"context_tokens": 32768, "model_output_tokens": 1024}, 1024),
        ({"context_tokens": 4096, "model_output_tokens": 8192}, SUITE_ANSWER_MAX_TOKENS),
        ({"context_tokens": 2048, "model_output_tokens": 8192}, SUITE_ANSWER_MAX_TOKENS),
        ({"context_tokens": 1024, "model_output_tokens": 8192}, 256),
        ({"context_tokens": 512, "model_output_tokens": 8192}, 256),
        ({"context_tokens": 512, "model_output_tokens": 128}, 128),
        ({"context_tokens": True, "model_output_tokens": 8192}, SUITE_THINKING_MAX_TOKENS),
        ({"model_context_tokens": 4096, "model_output_tokens": 8192}, SUITE_ANSWER_MAX_TOKENS),
    ],
)
def test_suite_output_tokens_respects_context_and_executor_limits(attrs, expected):
    executor = SimpleNamespace(**attrs)
    assert _suite_output_tokens(executor) == expected


def test_executor_runner_defaults_override_and_low_internal_effort():
    seen = []

    class _Executor:
        context_tokens = 16384
        model_output_tokens = 8192

        def execute(self, request, *, cancellation=None):
            seen.append((request, cancellation))
            return SimpleNamespace(
                content='{"ok": true}',
                latency_ms=12.5,
                process_peak_rss_bytes=4096,
            )

    token = object()
    runner = ExecutorRunner(_Executor(), "run-headroom", cancellation=token)
    assert runner.max_output_tokens == SUITE_THINKING_MAX_TOKENS

    obs = runner("Return JSON", "Always emit strict JSON")
    assert obs.text == '{"ok": true}'
    assert obs.elapsed_us == 12500
    assert obs.provider_cost_microunits == 0
    assert obs.peak_memory_bytes == 4096

    req, sent_cancel = seen[0]
    assert sent_cancel is token
    assert req.request_id == "run-headroom.001"
    assert req.max_output_tokens == SUITE_THINKING_MAX_TOKENS
    assert req.temperature == 0.0
    assert req.internal_effort == "low"
    assert [m.role for m in req.messages] == ["system", "user"]

    small_executor = _Executor()
    small_executor.context_tokens = 4096
    small_runner = ExecutorRunner(small_executor, "run-small")
    assert small_runner.max_output_tokens == SUITE_ANSWER_MAX_TOKENS

    override_runner = ExecutorRunner(small_executor, "run-override", max_output_tokens=768)
    assert override_runner.max_output_tokens == 768
    override_runner("Prompt only", None)
    override_req, _ = seen[1]
    assert override_req.max_output_tokens == 768
    assert override_req.internal_effort == "low"
    assert [m.role for m in override_req.messages] == ["user"]
