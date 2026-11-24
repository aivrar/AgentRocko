from types import SimpleNamespace
from unittest.mock import Mock

from agent_rocko import legacy_api as agent_rocko


def test_public_continuation_waits_then_retrieves_exact_loaded_handle(monkeypatch, tmp_path):
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    checkpoint = tmp_path / "checkpoint.json"
    agent_rocko.TtsJobLifecycleCheckpointStore(checkpoint, max_size=4096).save(handle)
    waited = SimpleNamespace(status=agent_rocko.TTS_JOB_WAIT_SUCCESS)
    artifact = SimpleNamespace(status=agent_rocko.TTS_JOB_ARTIFACT_SUCCESS)
    events = []
    wait = Mock(side_effect=lambda *args, **kwargs: (events.append(("wait", args, kwargs)) or waited))
    retrieve = Mock(side_effect=lambda *args, **kwargs: (events.append(("retrieve", args, kwargs)) or artifact))
    monkeypatch.setattr("agent_rocko.tts_job_artifact_continuation.wait_for_tts_job", wait)
    monkeypatch.setattr("agent_rocko.tts_job_artifact_continuation.get_tts_job_artifact", retrieve)
    gateway = agent_rocko.SharedIngressGateway.create(
        tmp_path / "gateway.json",
        gateway_id="test-gateway",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )

    status_transport = Mock()
    artifact_transport = Mock()
    result = agent_rocko.continue_tts_job_artifact(
        checkpoint,
        max_size=4096,
        artifact_id="audio",
        max_bytes=17,
        timeout=3,
        polling_interval=0.1,
        gateway=gateway,
        now=9,
        status_transport=status_transport,
        artifact_transport=artifact_transport,
    )

    assert result.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS
    wait.assert_called_once_with(
        handle,
        timeout=3,
        polling_interval=0.1,
        gateway=gateway,
        now=9,
        transport=status_transport,
    )
    retrieve.assert_called_once_with(
        handle,
        gateway,
        artifact_id="audio",
        max_bytes=17,
        now=9,
        transport=artifact_transport,
    )
    assert [event[0] for event in events] == ["wait", "retrieve"]


def test_public_defaults_preserve_identity_and_order_without_submission(tmp_path):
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
            raise AssertionError("continuation must not submit")

    gateway = agent_rocko.SharedIngressGateway.create(
        tmp_path / "gateway.json",
        gateway_id="test-gateway",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    lease = agent_rocko.ListenerLease(
        agent_rocko.LISTENER_LEASE_SCHEMA_VERSION,
        "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    gateway = gateway.reserve_backend(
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
    agent_rocko.TtsJobLifecycleCheckpointStore(
        tmp_path / "job.json", max_size=4096
    ).save(handle)
    transport = Transport()

    result = agent_rocko.continue_tts_job_artifact(
        tmp_path / "job.json", max_size=4096, artifact_id="audio", max_bytes=4,
        timeout=1, polling_interval=1, gateway=gateway, now=2,
        status_transport=transport, artifact_transport=transport,
        sleeper=lambda _: None, monotonic=lambda: 0, now_provider=lambda: 2,
    )

    assert result.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS
    assert result.handle == handle
    assert [url for url in transport.calls] == [
        "http://127.0.0.1:12001/api/jobs/raw-job",
        "http://127.0.0.1:12001/api/jobs/audio/output",
    ]


def test_invalid_bounds_are_rejected_before_checkpoint_io(monkeypatch):
    inspected = Mock()
    monkeypatch.setattr(
        "agent_rocko.tts_job_artifact_continuation.TtsJobLifecycleCheckpointStore.inspect",
        inspected,
    )

    result = agent_rocko.continue_tts_job_artifact(
        "checkpoint.json",
        max_size=4096,
        artifact_id="audio",
        max_bytes=0,
        timeout=3,
        polling_interval=0.1,
        gateway="gateway",
        now=9,
        status_transport="status",
        artifact_transport="artifact",
    )

    assert result.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_INVALID
    assert result.artifact.status == agent_rocko.TTS_JOB_ARTIFACT_INVALID
    inspected.assert_not_called()


def test_matching_intent_uses_one_authoritative_checkpoint_read(tmp_path, monkeypatch):
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    checkpoint = tmp_path / "job.json"
    store = agent_rocko.TtsJobLifecycleCheckpointStore(checkpoint, max_size=4096)
    store.save(handle, artifact_id="audio", max_bytes=16)
    reads = []

    path_open = type(checkpoint).open

    def count_checkpoint_file_reads(candidate, *args, **kwargs):
        if candidate == checkpoint and args[:1] == ("rb",):
            reads.append(candidate)
        return path_open(candidate, *args, **kwargs)

    # Count the filesystem boundary rather than one store helper: this catches
    # every production read path that opens the checkpoint while continuing.
    monkeypatch.setattr(type(checkpoint), "open", count_checkpoint_file_reads)
    wait = Mock(return_value=SimpleNamespace(status=agent_rocko.TTS_JOB_WAIT_SUCCESS))
    retrieve = Mock(return_value=SimpleNamespace(status=agent_rocko.TTS_JOB_ARTIFACT_SUCCESS))
    transport = Mock()

    outcome = agent_rocko.continue_tts_job_artifact(
        checkpoint, max_size=4096, artifact_id="audio", max_bytes=16,
        timeout=0, polling_interval=1, gateway=agent_rocko.SharedIngressGateway.create(
            tmp_path / "gateway.json", gateway_id="gateway",
            endpoint={"host": "127.0.0.1", "port": 10443},
        ), now=2, status_transport=transport, artifact_transport=transport,
        wait=wait, retrieve=retrieve, checkpoint_store=store,
    )

    assert outcome.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS
    assert reads == [checkpoint]
    wait.assert_called_once()
    retrieve.assert_called_once()


def test_intent_mismatch_performs_no_recovery_or_transport_work(tmp_path, monkeypatch):
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    checkpoint = tmp_path / "job.json"
    store = agent_rocko.TtsJobLifecycleCheckpointStore(checkpoint, max_size=4096)
    store.save(handle, artifact_id="persisted", max_bytes=16)
    recovery = Mock()
    monkeypatch.setattr("agent_rocko.tts_job_artifact_continuation.recover_tts_artifact_delivery", recovery)
    status_transport, artifact_transport = Mock(), Mock()
    wait, retrieve, submit = Mock(), Mock(), Mock()
    gateway = agent_rocko.SharedIngressGateway.create(
        tmp_path / "gateway.json", gateway_id="gateway",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )

    outcome = agent_rocko.continue_tts_job_artifact(
        checkpoint, max_size=4096, artifact_id="requested", max_bytes=16,
        timeout=0, polling_interval=1, gateway=gateway, now=2,
        status_transport=status_transport, artifact_transport=artifact_transport,
        wait=wait, retrieve=retrieve, checkpoint_store=store,
        artifact_path=tmp_path / "audio.wav", receipt_path=tmp_path / "audio.json",
    )

    assert outcome.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_INVALID
    recovery.assert_not_called()
    wait.assert_not_called()
    retrieve.assert_not_called()
    submit.assert_not_called()
    status_transport.get.assert_not_called()
    artifact_transport.get.assert_not_called()


def test_continuation_delivery_publishes_pair_and_retires(tmp_path, monkeypatch):
    registration = agent_rocko.CapabilityRegistration(
        1, "tts", "build", "instance", "capability", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = agent_rocko.TtsJobLifecycleHandle(
        "build", "instance", "capability", "model", "raw-job", registration
    )
    checkpoint = tmp_path / "job.json"
    store = agent_rocko.TtsJobLifecycleCheckpointStore(checkpoint, max_size=4096)
    store.save(handle)
    gateway = agent_rocko.SharedIngressGateway.create(
        tmp_path / "gateway.json", gateway_id="gateway",
        endpoint={"host": "127.0.0.1", "port": 10443},
    )
    wait = Mock(return_value=SimpleNamespace(status=agent_rocko.TTS_JOB_WAIT_SUCCESS))
    retrieve = Mock(return_value=SimpleNamespace(
        status=agent_rocko.TTS_JOB_ARTIFACT_SUCCESS,
        result=SimpleNamespace(
            content=b"wave",
            metadata=SimpleNamespace(media_type="audio/wav"),
        ),
    ))
    artifact_path, receipt_path = tmp_path / "audio.wav", tmp_path / "audio.json"
    outcome = agent_rocko.continue_tts_job_artifact(
        checkpoint, max_size=4096, artifact_id="audio", max_bytes=16,
        timeout=1, polling_interval=1, gateway=gateway, now=2,
        status_transport=Mock(), artifact_transport=Mock(), wait=wait,
        retrieve=retrieve, checkpoint_store=store,
        artifact_path=artifact_path, receipt_path=receipt_path,
    )
    assert outcome.status == agent_rocko.TTS_JOB_ARTIFACT_CONTINUATION_SUCCESS
    assert agent_rocko.verify_tts_artifact_delivery(
        handle, "audio", artifact_path, receipt_path, 16, "audio/wav"
    )
    assert store.inspect().state == agent_rocko.TTS_JOB_LIFECYCLE_CHECKPOINT_RETIRED
