import subprocess
import sys
from unittest.mock import Mock, patch

import pytest

from agent_rocko import legacy_api as agent_rocko
from agent_rocko.legacy_api import (
    SharedIngressTtsRestartRequest,
    TtsRestartDispatchOutcome,
    dispatch_tts_restart_through_ingress,
)
import agent_rocko.shared_ingress_tts_restart as composition


def _request(**changes):
    values = {
        "checkpoint_path": "checkpoint.json",
        "checkpoint_max_size": 4096,
        "synthesis_request": object(),
        "artifact_id": "artifact-1",
        "max_bytes": 8192,
        "timeout": 3.5,
        "polling_interval": 0.25,
        "now": 123,
        "artifact_path": "artifact.wav",
        "receipt_path": "artifact.receipt.json",
    }
    values.update(changes)
    return SharedIngressTtsRestartRequest(**values)


def test_composition_forwards_every_value_once_without_behavior():
    request = _request()
    gateway = object()
    transports = (object(), object(), object())
    dependencies = tuple(object() for _ in range(8))
    expected = object()

    with patch.object(composition, "dispatch_tts_restart", return_value=expected) as dispatch:
        result = dispatch_tts_restart_through_ingress(
            gateway,
            request,
            submission_transport=transports[0],
            status_transport=transports[1],
            artifact_transport=transports[2],
            checkpoint_store=dependencies[0],
            submit=dependencies[1],
            continue_job=dependencies[2],
            start=dependencies[3],
            wait=dependencies[4],
            retrieve=dependencies[5],
            sleeper=dependencies[6],
            monotonic=dependencies[7],
            now_provider=dependencies[0],
        )

    assert result is expected
    dispatch.assert_called_once_with(
        request.checkpoint_path,
        max_size=request.checkpoint_max_size,
        request=request.synthesis_request,
        artifact_id=request.artifact_id,
        max_bytes=request.max_bytes,
        timeout=request.timeout,
        polling_interval=request.polling_interval,
        gateway=gateway,
        now=request.now,
        submission_transport=transports[0],
        status_transport=transports[1],
        artifact_transport=transports[2],
        checkpoint_store=dependencies[0],
        submit=dependencies[1],
        continue_job=dependencies[2],
        start=dependencies[3],
        wait=dependencies[4],
        retrieve=dependencies[5],
        sleeper=dependencies[6],
        monotonic=dependencies[7],
        now_provider=dependencies[0],
        artifact_path=request.artifact_path,
        receipt_path=request.receipt_path,
    )


@pytest.mark.parametrize(
    "kind",
    ["fresh_submission", "checkpoint_continuation", "already_delivered"],
    ids=["fresh_dispatch", "persisted_checkpoint", "already_delivered_recovery"],
)
def test_composition_returns_dispatch_outcome_unchanged(kind):
    expected = TtsRestartDispatchOutcome(kind, Mock())

    with patch.object(composition, "dispatch_tts_restart", return_value=expected):
        result = dispatch_tts_restart_through_ingress(
            object(),
            _request(),
            submission_transport=object(),
            status_transport=object(),
            artifact_transport=object(),
        )

    assert result is expected


def _real_dispatch_call(request, **dependencies):
    transports = tuple(Mock() for _ in range(3))
    result = dispatch_tts_restart_through_ingress(
        object(),
        request,
        submission_transport=transports[0],
        status_transport=transports[1],
        artifact_transport=transports[2],
        **dependencies,
    )
    return result, transports


def _saved_handle(checkpoint_path):
    registration = agent_rocko.CapabilityRegistration(
        1,
        "tts",
        "build",
        "instance",
        "capability",
        1,
        100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "job", registration
    )
    store = agent_rocko.TtsJobLifecycleCheckpointStore(
        checkpoint_path, max_size=4096
    )
    store.save(handle)
    return handle, store


def test_composition_exercises_real_dispatcher_fresh_branch(tmp_path):
    expected = object()
    submit = Mock(return_value=expected)
    continue_job = Mock(side_effect=AssertionError("must not continue"))

    result, _ = _real_dispatch_call(
        _request(
            checkpoint_path=tmp_path / "missing.json",
            artifact_path=None,
            receipt_path=None,
        ),
        submit=submit,
        continue_job=continue_job,
    )

    assert result.kind == "fresh_submission"
    assert result.outcome is expected
    submit.assert_called_once()
    continue_job.assert_not_called()


def test_composition_exercises_real_dispatcher_continuation_branch(tmp_path):
    checkpoint_path = tmp_path / "active.json"
    handle, store = _saved_handle(checkpoint_path)
    expected = object()
    submit = Mock(side_effect=AssertionError("must not submit"))
    continue_job = Mock(return_value=expected)

    result, _ = _real_dispatch_call(
        _request(
            checkpoint_path=checkpoint_path,
            artifact_path=None,
            receipt_path=None,
        ),
        checkpoint_store=store,
        submit=submit,
        continue_job=continue_job,
    )

    assert result.kind == "checkpoint_continuation"
    assert result.outcome is expected
    assert continue_job.call_args.args[0] == checkpoint_path
    assert continue_job.call_args.kwargs["checkpoint_store"] is store
    assert store.load().to_json() == handle.to_json()
    submit.assert_not_called()


def test_composition_exercises_real_dispatcher_already_delivered_branch(tmp_path):
    checkpoint_path = tmp_path / "delivered.json"
    handle, store = _saved_handle(checkpoint_path)
    checkpoint_path.rename(tmp_path / ".delivered.json.retired")
    submit = Mock(side_effect=AssertionError("must not submit"))
    continue_job = Mock(side_effect=AssertionError("must not continue"))

    result, transports = _real_dispatch_call(
        _request(
            checkpoint_path=checkpoint_path,
            artifact_path=None,
            receipt_path=None,
        ),
        checkpoint_store=store,
        submit=submit,
        continue_job=continue_job,
    )

    assert result.kind == "already_delivered"
    assert result.outcome.handle.to_json() == handle.to_json()
    submit.assert_not_called()
    continue_job.assert_not_called()
    for transport in transports:
        transport.assert_not_called()


def test_composition_exercises_real_dispatcher_invalid_intent(tmp_path):
    submit = Mock(side_effect=AssertionError("must not submit"))
    continue_job = Mock(side_effect=AssertionError("must not continue"))

    result, transports = _real_dispatch_call(
        _request(
            checkpoint_path=tmp_path / "missing.json",
            artifact_id=" ",
            artifact_path=None,
            receipt_path=None,
        ),
        submit=submit,
        continue_job=continue_job,
    )

    assert result.kind == "invalid"
    assert result.outcome.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_INVALID
    submit.assert_not_called()
    continue_job.assert_not_called()
    for transport in transports:
        transport.assert_not_called()


@pytest.mark.parametrize(
    "invalid_request",
    [
        object(),
        _request(checkpoint_max_size=0),
        _request(max_bytes=False),
        _request(receipt_path=None),
    ],
)
def test_invalid_request_fails_closed_without_dispatch(invalid_request):
    dispatch = Mock()
    with patch.object(composition, "dispatch_tts_restart", dispatch):
        with pytest.raises((TypeError, ValueError)):
            dispatch_tts_restart_through_ingress(
                object(),
                invalid_request,
                submission_transport=object(),
                status_transport=object(),
                artifact_transport=object(),
            )

    dispatch.assert_not_called()


def test_installed_wheel_exposes_and_composes_tts_restart_outside_repository(tmp_path, code_wheel):
    target = tmp_path / "installed"
    isolated_cwd = tmp_path / "outside-repository"
    isolated_cwd.mkdir()
    wheel = code_wheel
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--no-deps", "--no-index",
         "--target", str(target), str(wheel)],
        check=True, capture_output=True, text=True,
    )

    script = f'''\
import sys
from pathlib import Path

sys.path.insert(0, {str(target)!r})
from agent_rocko import legacy_api as agent_rocko
import agent_rocko.shared_ingress_tts_restart as composition
from agent_rocko.legacy_api import SharedIngressTtsRestartRequest, dispatch_tts_restart_through_ingress

assert Path(agent_rocko.__file__).resolve().is_relative_to(Path({str(target)!r}).resolve())
assert agent_rocko.SharedIngressTtsRestartRequest is SharedIngressTtsRestartRequest
assert agent_rocko.dispatch_tts_restart_through_ingress is dispatch_tts_restart_through_ingress
expected = object()
composition.dispatch_tts_restart = lambda *args, **kwargs: expected
request = SharedIngressTtsRestartRequest(
    checkpoint_path="checkpoint.json", checkpoint_max_size=4096,
    synthesis_request=object(), artifact_id="artifact-1", max_bytes=8192,
    timeout=3.5, polling_interval=0.25, now=123, artifact_path="artifact.wav",
    receipt_path="artifact.receipt.json",
)
result = dispatch_tts_restart_through_ingress(
    object(), request, submission_transport=object(), status_transport=object(),
    artifact_transport=object(),
)
assert result is expected
'''
    subprocess.run(
        [sys.executable, "-I", "-c", script], cwd=isolated_cwd,
        check=True, capture_output=True, text=True,
    )
