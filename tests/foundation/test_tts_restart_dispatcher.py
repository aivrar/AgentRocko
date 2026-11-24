from unittest.mock import Mock

from agent_rocko import legacy_api as agent_rocko
import pytest


def _args(tmp_path):
    gateway = agent_rocko.SharedIngressGateway.create(
        tmp_path / "gateway.json", gateway_id="gateway",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    return dict(
        max_size=4096, request={"text": "hello"}, artifact_id="audio",
        max_bytes=32, timeout=1, polling_interval=0.1, gateway=gateway,
        now=9, submission_transport=Mock(), status_transport=Mock(),
        artifact_transport=Mock(), now_provider=lambda: 9,
    )


def test_absent_checkpoint_uses_initial_workflow_once(tmp_path):
    continuation = Mock()
    args = _args(tmp_path)
    path = tmp_path / "missing.json"
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "new-job", registration
    )
    calls = []

    def start(**kwargs):
        calls.append(("start", kwargs))
        return agent_rocko.TtsJobStartOutcome(
            agent_rocko.TTS_JOB_START_SUCCESS, handle
        )

    def wait(received, **kwargs):
        calls.append(("wait", received, kwargs))
        return agent_rocko.TtsJobWaitOutcome(
            agent_rocko.TTS_JOB_WAIT_SUCCESS, result=object()
        )

    def retrieve(received, gateway, **kwargs):
        calls.append(("retrieve", received, gateway, kwargs))
        return agent_rocko.TtsJobArtifactOutcome(
            agent_rocko.TTS_JOB_ARTIFACT_SUCCESS, result=b"wave"
        )

    submitted = []

    def submit(*args, **kwargs):
        outcome = agent_rocko.run_tts_artifact_workflow(*args, **kwargs)
        submitted.append(outcome)
        return outcome

    submit = Mock(side_effect=submit)

    result = agent_rocko.dispatch_tts_restart(
        path,
        continue_job=continuation,
        submit=submit,
        start=start,
        wait=wait,
        retrieve=retrieve,
        sleeper=lambda _: None,
        monotonic=lambda: 0,
        **args,
    )

    assert isinstance(result, agent_rocko.TtsRestartDispatchOutcome)
    assert result.kind == "fresh_submission"
    assert result.outcome is submitted[0]
    assert result.outcome.status == agent_rocko.TTS_ARTIFACT_WORKFLOW_SUCCESS
    assert result.outcome.handle is handle
    assert result.outcome.handle.registration is handle.registration
    assert result.outcome.handle.build_id == "build"
    assert result.outcome.handle.instance_id == "instance"
    assert result.outcome.handle.capability_id == "capability"
    assert result.outcome.handle.model == "model"
    assert result.outcome.handle.job_id == "new-job"
    submit.assert_called_once()
    try:
        result.kind = "changed"
    except AttributeError:
        pass
    else:
        raise AssertionError("dispatch outcome must be immutable")
    assert [call[0] for call in calls] == ["start", "wait", "retrieve"]
    assert calls[0][1]["request"] == args["request"]
    assert calls[1][1] == handle
    assert calls[2][1] == handle
    continuation.assert_not_called()
    loaded = agent_rocko.TtsJobLifecycleCheckpointStore(
        path, max_size=args["max_size"]
    ).load()
    assert loaded.build_id == handle.build_id
    assert loaded.instance_id == handle.instance_id
    assert loaded.capability_id == handle.capability_id
    assert loaded.model == handle.model
    assert loaded.job_id == handle.job_id
    assert loaded.registration == registration


def test_missing_checkpoint_uses_shipped_default_submission_composition(tmp_path):
    args = _args(tmp_path)
    path = tmp_path / "missing-default.json"
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "default-job", registration
    )

    def start(**kwargs):
        return agent_rocko.TtsJobStartOutcome(
            agent_rocko.TTS_JOB_START_SUCCESS, handle
        )

    def wait(received, **kwargs):
        assert received is handle
        return agent_rocko.TtsJobWaitOutcome(
            agent_rocko.TTS_JOB_WAIT_SUCCESS, result=object()
        )

    def retrieve(received, gateway, **kwargs):
        assert received is handle
        return agent_rocko.TtsJobArtifactOutcome(
            agent_rocko.TTS_JOB_ARTIFACT_SUCCESS, result=b"wave"
        )

    result = agent_rocko.dispatch_tts_restart(
        path,
        start=start,
        wait=wait,
        retrieve=retrieve,
        sleeper=lambda _: None,
        monotonic=lambda: 0,
        **args,
    )

    assert result.kind == "fresh_submission"
    assert result.outcome.status == agent_rocko.TTS_ARTIFACT_WORKFLOW_SUCCESS
    assert result.outcome.handle is handle
    assert result.outcome.handle.registration is handle.registration
    assert result.outcome.handle.build_id == "build"
    assert result.outcome.handle.instance_id == "instance"
    assert result.outcome.handle.capability_id == "capability"
    assert result.outcome.handle.model == "model"
    assert result.outcome.handle.job_id == "default-job"


def test_existing_checkpoint_uses_shipped_default_continuation_composition(
    tmp_path,
):
    class Response:
        status_code = 200
        headers = {"content-type": "audio/wav", "content-length": "4"}
        content = b"wave"

        def json(self):
            return {"state": "completed"}

    class Transport:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append(url)
            return Response()

        def post(self, *args, **kwargs):
            raise AssertionError("restart must not submit")

    args = _args(tmp_path)
    path = tmp_path / "existing-default.json"
    lease = agent_rocko.ListenerLease(
        agent_rocko.LISTENER_LEASE_SCHEMA_VERSION,
        "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    gateway = args["gateway"].reserve_backend(
        lease_id="lease", holder_id="holder", lease=lease, now=1
    ).commit_backend(
        lease_id="lease", holder_id="holder",
        evidence=agent_rocko.ReadyEvidence("lease", 1, 2), now=2,
    )
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "default-job", registration
    )
    agent_rocko.TtsJobLifecycleCheckpointStore(path, max_size=4096).save(handle)
    transport = Transport()
    args.update(
        gateway=gateway,
        submission_transport=transport,
        status_transport=transport,
        artifact_transport=transport,
    )
    observed = []

    def wait(received, **kwargs):
        observed.append(received)
        return agent_rocko.TtsJobWaitOutcome(
            agent_rocko.TTS_JOB_WAIT_SUCCESS, result=object()
        )

    result = agent_rocko.dispatch_tts_restart(
        path,
        wait=wait,
        sleeper=lambda _: None,
        monotonic=lambda: 0,
        **args,
    )

    assert result.kind == "checkpoint_continuation"
    assert result.outcome.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS
    assert result.outcome.handle is observed[0]
    assert result.outcome.handle.registration is observed[0].registration
    assert result.outcome.handle.build_id == "build"
    assert result.outcome.handle.instance_id == "instance"
    assert result.outcome.handle.capability_id == "capability"
    assert result.outcome.handle.model == "model"
    assert result.outcome.handle.job_id == "default-job"
    assert transport.calls == [
        "http://127.0.0.1:12001/api/jobs/audio/output",
    ]


def test_present_checkpoint_continues_exact_path_without_submission(tmp_path):
    class Response:
        status_code = 200
        headers = {"content-type": "audio/wav", "content-length": "4"}
        content = b"wave"

        def json(self):
            return {"state": "completed"}

    class Transport:
        def __init__(self):
            self.calls = []

        def get(self, url, **kwargs):
            self.calls.append(url)
            return Response()

        def post(self, *args, **kwargs):
            raise AssertionError("restart must not submit")

    args = _args(tmp_path)
    path = tmp_path / "job.json"
    lease = agent_rocko.ListenerLease(
        agent_rocko.LISTENER_LEASE_SCHEMA_VERSION,
        "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    gateway = args["gateway"].reserve_backend(
        lease_id="lease", holder_id="holder", lease=lease, now=1
    ).commit_backend(
        lease_id="lease", holder_id="holder",
        evidence=agent_rocko.ReadyEvidence("lease", 1, 2), now=2,
    )
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    agent_rocko.TtsJobLifecycleCheckpointStore(path, max_size=4096).save(handle)
    transport = Transport()
    args.update(
        gateway=gateway,
        submission_transport=transport,
        status_transport=transport,
        artifact_transport=transport,
    )

    continued = []

    def continue_job(*args, **kwargs):
        outcome = agent_rocko.continue_tts_job_artifact(*args, **kwargs)
        continued.append(outcome)
        return outcome

    continue_job = Mock(side_effect=continue_job)

    result = agent_rocko.dispatch_tts_restart(
        path,
        sleeper=lambda _: None,
        monotonic=lambda: 0,
        continue_job=continue_job,
        **args,
    )

    assert result.kind == "checkpoint_continuation"
    assert result.outcome is continued[0]
    assert result.outcome.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS
    assert result.outcome.handle is continued[0].handle
    assert result.outcome.handle.registration is continued[0].handle.registration
    assert result.outcome.handle.build_id == "build"
    assert result.outcome.handle.instance_id == "instance"
    assert result.outcome.handle.capability_id == "capability"
    assert result.outcome.handle.model == "model"
    assert result.outcome.handle.job_id == "raw-job"
    continue_job.assert_called_once()
    assert transport.calls == [
        "http://127.0.0.1:12001/api/jobs/raw-job",
        "http://127.0.0.1:12001/api/jobs/audio/output",
    ]


def test_invalid_present_checkpoint_fails_closed_without_submission(tmp_path):
    path = tmp_path / "job.json"
    path.write_bytes(b"malformed")
    submit = Mock(side_effect=AssertionError("must not resubmit"))

    try:
        agent_rocko.dispatch_tts_restart(
            path, submit=submit, **_args(tmp_path)
        )
    except agent_rocko.TtsJobLifecycleCheckpointError as error:
        assert str(error) == "checkpoint is invalid"
    else:
        raise AssertionError("invalid checkpoint must preserve typed failure")
    submit.assert_not_called()


@pytest.mark.parametrize("marker", ["retiring", "retired"])
def test_retirement_terminal_is_replayed_without_transport_calls(tmp_path, marker):
    args = _args(tmp_path)
    path = tmp_path / "job.json"
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "delivered", registration
    )
    store = agent_rocko.TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(handle)
    path.rename(tmp_path / f".job.json.{marker}")
    submit = Mock(side_effect=AssertionError("must not submit"))
    continue_job = Mock(side_effect=AssertionError("must not continue"))
    start = Mock(side_effect=AssertionError("must not start"))
    wait = Mock(side_effect=AssertionError("must not wait"))
    retrieve = Mock(side_effect=AssertionError("must not retrieve"))

    result = agent_rocko.dispatch_tts_restart(
        path,
        submit=submit,
        continue_job=continue_job,
        start=start,
        wait=wait,
        retrieve=retrieve,
        **args,
    )

    assert result.kind == "already_delivered"
    assert result.outcome.status == (
        agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_ALREADY_DELIVERED
    )
    assert result.outcome.handle.to_json() == handle.to_json()
    assert (tmp_path / ".job.json.retired").read_bytes() == handle.to_json()
    assert not (tmp_path / ".job.json.retiring").exists()
    submit.assert_not_called()
    continue_job.assert_not_called()
    start.assert_not_called()
    wait.assert_not_called()
    retrieve.assert_not_called()
    args["submission_transport"].assert_not_called()
    args["status_transport"].assert_not_called()
    args["artifact_transport"].assert_not_called()


def test_checkpoint_inspection_failure_fails_closed_without_submission(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    submit = Mock(side_effect=AssertionError("must not resubmit"))

    def deny_checkpoint_inspection(self):
        raise PermissionError("checkpoint cannot be inspected")

    monkeypatch.setattr(type(path), "lstat", deny_checkpoint_inspection)

    try:
        agent_rocko.dispatch_tts_restart(path, submit=submit, **_args(tmp_path))
    except agent_rocko.TtsJobLifecycleCheckpointError as error:
        assert str(error) == "checkpoint cannot be read"
    else:
        raise AssertionError("inspection failure must preserve typed failure")
    submit.assert_not_called()


def test_restart_recovers_durable_stages_without_any_transport(tmp_path, monkeypatch):
    import agent_rocko.tts_artifact_delivery_commit as delivery

    args = _args(tmp_path)
    path = tmp_path / "job.json"
    artifact_path, receipt_path = tmp_path / "audio.wav", tmp_path / "audio.json"
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    store = agent_rocko.TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(handle)

    def stop_after_artifact(name):
        if name == "after_artifact_publish":
            raise RuntimeError("power loss")

    monkeypatch.setattr(delivery, "_fault_point", stop_after_artifact)
    with pytest.raises(RuntimeError, match="power loss"):
        delivery.commit_tts_artifact_delivery(
            handle, "audio", b"wave", "audio/wav", artifact_path,
            receipt_path, store, 32,
        )
    monkeypatch.setattr(delivery, "_fault_point", lambda _name: None)

    submit = Mock(side_effect=AssertionError("must not submit"))
    continue_job = Mock(side_effect=AssertionError("must not continue"))
    result = agent_rocko.dispatch_tts_restart(
        path, checkpoint_store=store, submit=submit,
        continue_job=continue_job, artifact_path=artifact_path,
        receipt_path=receipt_path, **args,
    )

    assert result.kind == "already_delivered"
    assert delivery.verify_tts_artifact_delivery(
        handle, "audio", artifact_path, receipt_path, 32, "audio/wav"
    )
    assert not tuple(tmp_path.glob(".*.stage"))
    submit.assert_not_called()
    continue_job.assert_not_called()
    args["submission_transport"].assert_not_called()
    args["status_transport"].assert_not_called()
    args["artifact_transport"].assert_not_called()


def test_restart_conflicting_delivery_fails_before_transport(tmp_path):
    args = _args(tmp_path)
    path = tmp_path / "job.json"
    artifact_path, receipt_path = tmp_path / "audio.wav", tmp_path / "audio.json"
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    store = agent_rocko.TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(handle)
    artifact_path.write_bytes(b"conflict")
    submit = Mock(side_effect=AssertionError("must not submit"))
    continue_job = Mock(side_effect=AssertionError("must not continue"))

    with pytest.raises(ValueError, match="incomplete"):
        agent_rocko.dispatch_tts_restart(
            path, checkpoint_store=store, submit=submit,
            continue_job=continue_job, artifact_path=artifact_path,
            receipt_path=receipt_path, **args,
        )
    submit.assert_not_called()
    continue_job.assert_not_called()
    args["submission_transport"].assert_not_called()
    args["status_transport"].assert_not_called()
    args["artifact_transport"].assert_not_called()


def test_terminal_checkpoint_with_missing_delivery_fails_closed(tmp_path):
    args = _args(tmp_path)
    path = tmp_path / "job.json"
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    store = agent_rocko.TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(handle)
    store.retire(handle)

    with pytest.raises(ValueError, match="missing its durable"):
        agent_rocko.dispatch_tts_restart(
            path, checkpoint_store=store,
            artifact_path=tmp_path / "missing.wav",
            receipt_path=tmp_path / "missing.json", **args,
        )
    args["submission_transport"].assert_not_called()
    args["status_transport"].assert_not_called()
    args["artifact_transport"].assert_not_called()


def test_restart_intent_mismatch_has_no_submission_recovery_or_transport_calls(tmp_path, monkeypatch):
    args = _args(tmp_path)
    path = tmp_path / "job.json"
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    store = agent_rocko.TtsJobLifecycleCheckpointStore(path, max_size=4096)
    store.save(handle, artifact_id="persisted", max_bytes=32)
    submit, continue_job, recover = Mock(), Mock(), Mock()
    monkeypatch.setattr("agent_rocko.tts_restart_dispatcher.recover_tts_artifact_delivery", recover)

    result = agent_rocko.dispatch_tts_restart(
        path, checkpoint_store=store, submit=submit, continue_job=continue_job,
        artifact_path=tmp_path / "audio.wav", receipt_path=tmp_path / "audio.json", **args,
    )

    assert result.kind == "invalid"
    submit.assert_not_called()
    continue_job.assert_not_called()
    recover.assert_not_called()
    args["submission_transport"].assert_not_called()
    args["status_transport"].assert_not_called()
    args["artifact_transport"].assert_not_called()
