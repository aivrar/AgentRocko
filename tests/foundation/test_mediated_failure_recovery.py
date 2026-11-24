"""Reconstruction preserves failures without repeating provider work or effects."""
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolTurnError, MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import (
    ModelExecutionCancelled, ModelProviderCleanupError, ModelProviderError,
)
from . import test_mediated_task_budget as budget_tests
from .test_mediated_task_budget import _compose, _events, _one, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider

clock = budget_tests.clock


@pytest.mark.parametrize("failure", [
    ModelProviderError("timeout", "PRIVATE timeout"),
    ModelProviderError("upstream_status", "PRIVATE endpoint", status_code=429),
    ModelProviderError("cli_exit_error", "PRIVATE stderr", process_returncode=7),
    ModelExecutionCancelled(),
    ModelProviderCleanupError("resource_release_failed", ModelProviderCleanupError(
        "cli_cleanup_failed", ModelProviderError("cli_exit_error", "PRIVATE stderr", process_returncode=1))),
])
def test_reconstructed_failure_preserves_category_and_visible_terminal_activity(tmp_path, failure):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [failure])
    first = _compose(env, provider)
    with pytest.raises(ModelProviderError) as original:
        first.runner.run(_request())
    assert original.value is failure
    before = _events(env)
    budget = _one(before, "mediated_model_turn.budget_started")
    progress = []
    resumed = _compose(env, provider, seconds=900)
    with pytest.raises(ModelProviderError) as replay:
        resumed.runner.run(_request(), on_stream_event=progress.append)
    error = replay.value
    assert isinstance(error, type(failure))
    assert error.code == failure.code
    assert error.status_code == failure.status_code
    assert error.process_returncode == failure.process_returncode
    if isinstance(failure, ModelProviderCleanupError):
        assert error.primary_error.code == "cli_cleanup_failed"
        assert error.primary_error.primary_error.code == "cli_exit_error"
        assert error.primary_error.primary_error.process_returncode == 1
    assert "PRIVATE" not in str(error)
    assert len(provider.requests) == 1
    assert _events(env) == before
    assert _one(_events(env), "mediated_model_turn.budget_started") == budget
    assert progress[-1].activity["status"] == "failed"
    assert failure.code in progress[-1].activity["detail"]
    assert env.broker.snapshot()["active_activity_count"] == 0


@pytest.mark.parametrize("change", ["missing", "different_request", "after_failure", "invalid_turn"])
def test_failure_requires_exact_prior_preparation(tmp_path, monkeypatch, change):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [ModelProviderError("timeout", "Timed out")])
    runner = _compose(env, provider).runner
    with pytest.raises(ModelProviderError):
        runner.run(_request())
    before = _events(env)
    fresh = _compose(env, provider).runner

    def changed(_run_id):
        rows = []
        for event in before:
            if event.event_type != "mediated_model_turn.model_prepared":
                rows.append(event)
                continue
            if change == "missing":
                continue
            fields = dict(vars(event))
            if change == "after_failure":
                fields["sequence"] = before[-1].sequence + 1
            else:
                fields["payload"] = {**event.payload,
                    **({"turn": True} if change == "invalid_turn" else {"request_id": "different"})}
            rows.append(SimpleNamespace(**fields))
        return tuple(rows)

    monkeypatch.setattr(fresh, "_events", changed)
    with pytest.raises(MediatedModelToolTurnIndeterminate):
        fresh.run(_request())
    assert len(provider.requests) == 1 and _events(env) == before


def test_recorded_cancellation_cannot_become_a_new_timeout_after_downtime(tmp_path, clock):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [ModelExecutionCancelled()])
    runner = _compose(env, provider, seconds=1).runner
    with pytest.raises(ModelExecutionCancelled):
        runner.run(_request())
    before = _events(env)
    clock.advance(301 * 1_000_000_000)
    with pytest.raises(ModelExecutionCancelled):
        _compose(env, provider).runner.run(_request())
    assert len(provider.requests) == 1 and _events(env) == before


def test_legacy_and_untyped_failures_remain_terminal_without_inferred_retry(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    # Arbitrary exceptions may carry a misleading code. It is not a typed fact.
    failure = RuntimeError("PRIVATE diagnostic")
    failure.code = "timeout"
    provider = _ScriptedProvider(env.binding.route, [failure])
    runner = _compose(env, provider).runner
    with pytest.raises(RuntimeError):
        runner.run(_request())
    before = _events(env)
    saved = _one(before, "mediated_model_turn.model_failed")
    assert saved.payload["provider_failure"] is None
    assert saved.payload["error_code"] == "provider_failed"
    for legacy in (False, True):
        fresh = _compose(env, provider).runner
        if legacy:
            legacy_payload = {k: v for k, v in saved.payload.items() if k != "provider_failure"}
            legacy_payload.update(error_type="ModelProviderError", error_code="timeout")
            projected = SimpleNamespace(**{**vars(saved), "payload": legacy_payload})
            monkeypatch.setattr(fresh, "_events", lambda _id: tuple(
                projected if event is saved else event for event in before))
        with pytest.raises(MediatedModelToolTurnError, match="durable failure"):
            fresh.run(_request())
    assert len(provider.requests) == 1 and _events(env) == before


@pytest.mark.parametrize("field,value", [
    ("request_id", "different-request"), ("request_sha256", "0" * 64),
    ("schema_version", "99.0.0"), ("unexpected", True),
])
def test_invalid_failure_binding_stops_as_indeterminate(tmp_path, monkeypatch, field, value):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [ModelProviderError("timeout", "Timed out")])
    runner = _compose(env, provider).runner
    with pytest.raises(ModelProviderError):
        runner.run(_request())
    before = _events(env)
    fresh = _compose(env, provider).runner
    original_events = fresh._events

    def changed(run_id):
        # Exercise the runner's semantic validation after the store boundary.
        # Store hash validation has its own tests and remains enabled.
        return tuple(SimpleNamespace(**{**vars(event), "payload": {**event.payload, field: value}})
                     if event.event_type == "mediated_model_turn.model_failed" else event
                     for event in original_events(run_id))

    monkeypatch.setattr(fresh, "_events", changed)
    with pytest.raises(MediatedModelToolTurnIndeterminate):
        fresh.run(_request())
    assert len(provider.requests) == 1
    assert _events(env) == before
