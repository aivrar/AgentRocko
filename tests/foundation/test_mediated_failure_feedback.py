"""Every stopped provider step reports a bounded, evidence-based final state."""
import json

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolTurnError, MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelProviderCleanupError, ModelProviderError
from .test_mediated_task_budget import _compose, _events, _one, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider


def model_rows(progress):
    return [event.activity for event in progress if event.activity is not None
            and event.activity["activity_id"] == "model-1"]


def test_untyped_failure_and_reconstruction_both_stop_the_model_row(tmp_path):
    env = _environment(tmp_path)
    original = RuntimeError("Provider callback failed")
    provider = _ScriptedProvider(env.binding.route, [original])
    for error_type in (RuntimeError, MediatedModelToolTurnError):
        progress = []
        with pytest.raises(error_type):
            _compose(env, provider).runner.run(_request(), on_stream_event=progress.append)
        assert [row["status"] for row in model_rows(progress)] == ["running", "failed"]
        assert [event.sequence for event in progress] == list(range(1, len(progress) + 1))
    assert len(provider.requests) == 1
    assert env.broker.snapshot()["active_activity_count"] == 0


def test_prepared_only_reconstruction_reports_unconfirmed_without_dispatch(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    runner = _compose(env, provider).runner
    append = runner._append
    class Crash(BaseException):
        pass
    def crash(*args, **kwargs):
        event = append(*args, **kwargs)
        if event.event_type == "mediated_model_turn.model_prepared":
            raise Crash()
        return event
    monkeypatch.setattr(runner, "_append", crash)
    with pytest.raises(Crash):
        runner.run(_request())
    before = _events(env)
    progress = []
    with pytest.raises(MediatedModelToolTurnIndeterminate):
        _compose(env, provider).runner.run(_request(), on_stream_event=progress.append)
    assert [row["status"] for row in model_rows(progress)] == ["running", "unconfirmed"]
    assert provider.requests == [] and _events(env) == before


@pytest.mark.parametrize("secondary", ["failure_journal", "receipt_read", "terminal_callback", "failure_log"])
def test_secondary_failure_preserves_primary_cleanup_error(tmp_path, monkeypatch, secondary):
    env = _environment(tmp_path)
    original = ModelProviderCleanupError("cli_cleanup_failed", ModelProviderError("timeout", "Timed out"))
    provider = _ScriptedProvider(env.binding.route, [original])
    runner = _compose(env, provider).runner
    append, events, emit = runner._append, runner._events, runner._emit
    def fail_append(*args, **kwargs):
        if kwargs["event_type"] == "mediated_model_turn.model_failed":
            raise OSError("PRIVATE journal diagnostic")
        return append(*args, **kwargs)
    def fail_read(*args):
        if provider.requests:
            raise OSError("PRIVATE read diagnostic")
        return events(*args)
    def fail_log(**kwargs):
        if kwargs["event_type"] == "harness.model_tools.provider.failed":
            raise OSError("PRIVATE log diagnostic")
        return emit(**kwargs)
    progress = []
    def feedback(event):
        progress.append(event)
        if secondary == "terminal_callback" and event.activity["status"] != "running":
            raise ValueError("PRIVATE callback diagnostic")
    if secondary == "failure_journal":
        monkeypatch.setattr(runner, "_append", fail_append)
    elif secondary == "receipt_read":
        monkeypatch.setattr(runner, "_events", fail_read)
    elif secondary == "failure_log":
        monkeypatch.setattr(runner, "_emit", fail_log)
    with pytest.raises(ModelProviderCleanupError) as failure:
        runner.run(_request(), on_stream_event=feedback)
    assert failure.value is original
    assert "PRIVATE" not in json.dumps(original.__notes__)
    rows = model_rows(progress)
    assert rows[-1]["status"] == ("unconfirmed" if secondary in {"failure_journal", "receipt_read"} else "failed")
    assert len(provider.requests) == 1
    if secondary == "failure_journal":
        before = _events(env)
        _one(before, "mediated_model_turn.model_prepared")
        with pytest.raises(MediatedModelToolTurnIndeterminate):
            _compose(env, provider).runner.run(_request())
        assert len(provider.requests) == 1 and _events(env) == before


@pytest.mark.parametrize("corrupt", [False, True])
def test_post_observation_failure_only_reports_verified_completion(tmp_path, monkeypatch, corrupt):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [("Observed response", ())])
    runner = _compose(env, provider).runner
    primary = RuntimeError("Post-observation failure")
    emit = runner._emit
    def fail_log(**kwargs):
        if kwargs["event_type"] == "harness.model_tools.provider.completed":
            raise primary
        return emit(**kwargs)
    monkeypatch.setattr(runner, "_emit", fail_log)
    if corrupt:
        def reject_artifact(_artifact):
            raise ValueError("PRIVATE corrupt artifact")
        monkeypatch.setattr(env.artifact_store, "read", reject_artifact)
    progress = []
    with pytest.raises(RuntimeError) as stopped:
        runner.run(_request(), on_stream_event=progress.append)
    assert stopped.value is primary
    assert model_rows(progress)[-1]["status"] == ("unconfirmed" if corrupt else "completed")
    assert len(provider.requests) == 1
    _one(_events(env), "mediated_model_turn.model_observed")
