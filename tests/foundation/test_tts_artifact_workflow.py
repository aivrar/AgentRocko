"""Focused composition checks for the bounded TTS artifact workflow."""

import inspect
from types import SimpleNamespace
import pytest

from agent_rocko.legacy_api import (
    CAPABILITY_INVOCATION_SCHEMA_VERSION,
    LISTENER_LEASE_SCHEMA_VERSION,
    TTS_ARTIFACT_WORKFLOW_ARTIFACT_FAILED,
    TTS_ARTIFACT_WORKFLOW_CHECKPOINT_FAILED,
    TTS_ARTIFACT_WORKFLOW_INVALID,
    TTS_ARTIFACT_WORKFLOW_START_FAILED,
    TTS_ARTIFACT_WORKFLOW_SUCCESS,
    TTS_ARTIFACT_WORKFLOW_WAIT_FAILED,
    TTS_JOB_ARTIFACT_MISSING,
    TTS_JOB_ARTIFACT_SUCCESS,
    TTS_JOB_START_MISSING,
    TTS_JOB_START_SUCCESS,
    TTS_JOB_WAIT_SUCCESS,
    TTS_JOB_WAIT_TIMEOUT,
    TtsJobArtifactOutcome,
    TtsJobLifecycleHandle,
    TtsJobLifecycleCheckpointError,
    TtsJobLifecycleCheckpointStore,
    TtsJobStartOutcome,
    TtsJobWaitOutcome,
    CapabilityInvocation,
    ListenerLease,
    ReadyEvidence,
    run_tts_artifact_workflow,
    verify_tts_artifact_delivery,
)
from agent_rocko.shared_ingress import SharedIngressGateway
from agent_rocko.contract_spine import CapabilityRegistration


class _Response:
    def __init__(self, payload=None, *, status_code=200, content=b""):
        self.status_code, self._payload, self.content = status_code, payload, content
        self.headers = {"content-type": "audio/wav", "content-length": str(len(content))}

    def json(self):
        return self._payload


class _SubmissionTransport:
    def __init__(self, *, failing=False):
        self.failing = failing

    def post(self, url, json, **kwargs):
        if self.failing:
            raise ConnectionError("submission failed")
        return _Response({"model": "voice", "job_id": "raw-job-77", "status": "submitted", "total_chunks": 1,
                          "stem": "speech", "output_format": "wav", "poll_url": "/api/jobs/raw-job-77",
                          "output_url": "/api/jobs/raw-job-77/output"}, status_code=202)


class _StatusTransport:
    def __init__(self, store, expected, expected_url):
        self.store, self.expected, self.expected_url, self.calls = store, expected, expected_url, 0
        self.request_options = None

    def get(self, url, **kwargs):
        self.calls += 1
        self.request_options = kwargs
        assert url == self.expected_url
        checkpoint = self.store.load()
        assert (checkpoint.build_id, checkpoint.instance_id, checkpoint.capability_id,
                checkpoint.model, checkpoint.job_id, checkpoint.registration) == self.expected
        return _Response({"job_id": "raw-job-77", "state": "completed"})


class _ArtifactTransport:
    def __init__(self, expected_url):
        self.expected_url = expected_url

    def get(self, url, **kwargs):
        assert url == self.expected_url
        return _Response(status_code=200, content=b"audio")


def test_workflow_persists_exact_submitted_handle_and_artifact_intent():
    handle = SimpleNamespace(job_id="submitted-handle")
    saved = []

    class Store:
        def save(self, received, **kwargs):
            saved.append((received, kwargs))

    result = run_tts_artifact_workflow(
        object(), object(), artifact_id="delivery-audio", max_bytes=73,
        timeout=0, polling_interval=1, submission_transport=object(),
        status_transport=object(), artifact_transport=object(), checkpoint_store=Store(),
        start=lambda **_: TtsJobStartOutcome(TTS_JOB_START_SUCCESS, handle),
        wait=lambda *_, **__: TtsJobWaitOutcome(TTS_JOB_WAIT_SUCCESS),
        retrieve=lambda *_, **__: TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_MISSING),
        sleeper=lambda _: None, monotonic=lambda: 0, now=7,
    )

    assert result.status == TTS_ARTIFACT_WORKFLOW_ARTIFACT_FAILED
    assert saved == [(handle, {"artifact_id": "delivery-audio", "max_bytes": 73})]


def test_production_workflow_durably_checkpoints_before_polling(tmp_path):
    gateway = _gateway(tmp_path)
    lease = ListenerLease(LISTENER_LEASE_SCHEMA_VERSION, "tts", "build-77", "instance-77",
                          "synthesize", 1, 100, {"host": "127.0.0.1", "port": 12077})
    gateway = gateway.reserve_backend(lease_id="lease-77", holder_id="instance-77", lease=lease, now=10)
    gateway = gateway.commit_backend(lease_id="lease-77", holder_id="instance-77",
                                     evidence=ReadyEvidence("lease-77", 1, 11), now=11)
    sibling = ListenerLease(LISTENER_LEASE_SCHEMA_VERSION, "tts", "build-77", "sibling-77",
                            "synthesize", 1, 100, {"host": "127.0.0.1", "port": 12078})
    gateway = gateway.reserve_backend(lease_id="sibling-lease-77", holder_id="sibling-77",
                                     lease=sibling, now=11)
    gateway = gateway.commit_backend(lease_id="sibling-lease-77", holder_id="sibling-77",
                                     evidence=ReadyEvidence("sibling-lease-77", 1, 11), now=11)
    request = __import__("agent_rocko.adapters", fromlist=["TtsSynthesisSubmissionRequest"]).TtsSynthesisSubmissionRequest(
        "voice", CapabilityInvocation(CAPABILITY_INVOCATION_SCHEMA_VERSION, "tts", "build-77",
                                       "instance-77", "synthesize", "invoke-77", {"text": "hello"}))
    store = TtsJobLifecycleCheckpointStore(tmp_path / "job.json", max_size=4096)
    expected_registration = CapabilityRegistration(
        1, "tts", "build-77", "instance-77", "synthesize", 1, 100,
        {"host": "127.0.0.1", "port": 12077},
    )
    expected = ("build-77", "instance-77", "synthesize", "voice", "raw-job-77", expected_registration)
    status = _StatusTransport(store, expected, "http://127.0.0.1:12077/api/jobs/raw-job-77")
    result = run_tts_artifact_workflow(
        gateway, request, artifact_id="artifact-77", max_bytes=32, timeout=1, polling_interval=1,
        submission_transport=_SubmissionTransport(), status_transport=status,
        artifact_transport=_ArtifactTransport("http://127.0.0.1:12077/api/jobs/artifact-77/output"), checkpoint_store=store, now=11,
        sleeper=lambda _: None, monotonic=lambda: 0, now_provider=lambda: 11,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_SUCCESS
    assert result.handle.job_id == "raw-job-77" and result.handle.instance_id == "instance-77"
    assert status.calls == 1
    assert status.request_options == {"timeout": 1.0}


def test_now_is_required_keyword_and_not_a_caller_bound(tmp_path):
    parameter = inspect.signature(run_tts_artifact_workflow).parameters["now"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is inspect.Parameter.empty

    handle = _handle()
    seen = []
    result = run_tts_artifact_workflow(
        _gateway(tmp_path), object(), artifact_id="a", max_bytes=4, now=None,
        timeout=0, polling_interval=1, submission_transport=object(),
        status_transport=object(), artifact_transport=object(),
        start=lambda **kwargs: (seen.append(kwargs), TtsJobStartOutcome(TTS_JOB_START_SUCCESS, handle))[1],
        wait=lambda received, **kwargs: TtsJobWaitOutcome(TTS_JOB_WAIT_SUCCESS, result=object()),
        retrieve=lambda received, gateway, **kwargs: TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_SUCCESS, result=b"ok"),
        sleeper=lambda _: None, monotonic=lambda: 0,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_SUCCESS
    assert seen[0]["now"] is None


def _gateway(tmp_path):
    return SharedIngressGateway.create(tmp_path / "ingress.json", gateway_id="g", endpoint={"host": "127.0.0.1", "port": 9})


def _handle():
    return TtsJobLifecycleHandle("b", "i", "c", "m", "j", {"exact": True})


def _run(tmp_path, start, wait, retrieve):
    return run_tts_artifact_workflow(
        _gateway(tmp_path), object(), artifact_id="a", max_bytes=4, now=10,
        timeout=5, polling_interval=1, submission_transport=object(),
        status_transport=object(), artifact_transport=object(), start=start,
        wait=wait, retrieve=retrieve, sleeper=lambda _: None, monotonic=lambda: 0,
    )


def test_success_composes_exact_handle_and_all_typed_outcomes(tmp_path):
    handle = _handle()
    seen = []
    result = _run(
        tmp_path,
        lambda **kwargs: (seen.append(("start", kwargs)), TtsJobStartOutcome(TTS_JOB_START_SUCCESS, handle))[1],
        lambda received, **kwargs: (seen.append(("wait", received, kwargs)), TtsJobWaitOutcome(TTS_JOB_WAIT_SUCCESS, result=object()))[1],
        lambda received, gateway, **kwargs: (seen.append(("artifact", received, kwargs)), TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_SUCCESS, result=object()))[1],
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_SUCCESS
    assert result.handle is handle and result.artifact.status == TTS_JOB_ARTIFACT_SUCCESS
    assert [entry[0] for entry in seen] == ["start", "wait", "artifact"]
    assert seen[1][1] is handle and seen[2][1] is handle
    assert seen[2][2]["artifact_id"] == "a" and seen[2][2]["max_bytes"] == 4


def test_success_with_delivery_paths_publishes_pair_and_retires(tmp_path):
    registration = CapabilityRegistration(
        1, "tts", "b", "i", "c", 1, 100,
        {"host": "127.0.0.1", "port": 12001},
    )
    handle = TtsJobLifecycleHandle("b", "i", "c", "m", "j", registration)
    store = TtsJobLifecycleCheckpointStore(tmp_path / "job.json", max_size=4096)
    artifact_path, receipt_path = tmp_path / "audio.wav", tmp_path / "audio.json"
    result = run_tts_artifact_workflow(
        _gateway(tmp_path), object(), artifact_id="a", max_bytes=16, now=10,
        timeout=1, polling_interval=1, submission_transport=object(),
        status_transport=object(), artifact_transport=object(),
        checkpoint_store=store, artifact_path=artifact_path,
        receipt_path=receipt_path,
        start=lambda **_: TtsJobStartOutcome(TTS_JOB_START_SUCCESS, handle),
        wait=lambda *a, **k: TtsJobWaitOutcome(TTS_JOB_WAIT_SUCCESS, result=object()),
        retrieve=lambda *a, **k: TtsJobArtifactOutcome(
            TTS_JOB_ARTIFACT_SUCCESS,
            result=SimpleNamespace(
                content=b"wave",
                metadata=SimpleNamespace(media_type="audio/wav"),
            ),
        ),
        sleeper=lambda _: None, monotonic=lambda: 0,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_SUCCESS
    assert verify_tts_artifact_delivery(
        handle, "a", artifact_path, receipt_path, 16, "audio/wav"
    )
    assert store.inspect().state == "retired"


def test_start_failure_stops_before_wait_or_retrieval(tmp_path):
    def forbidden(*a, **k):
        raise AssertionError("unreached")

    result = _run(tmp_path, lambda **_: TtsJobStartOutcome(TTS_JOB_START_MISSING, error=object()), forbidden, forbidden)
    assert result.status == TTS_ARTIFACT_WORKFLOW_START_FAILED
    assert result.handle is None and result.wait is None and result.artifact is None


@pytest.mark.parametrize(
    "checkpoint_error",
    [
        TtsJobLifecycleCheckpointError("disk unavailable"),
        OSError("disk unavailable"),
        ValueError("invalid checkpoint"),
    ],
)
def test_modern_checkpoint_store_failures_are_typed_and_stop_before_wait_or_retrieval(
    tmp_path, checkpoint_error
):
    handle = _handle()

    class ModernFailingStore:
        def save(self, received, *, artifact_id, max_bytes):
            assert received is handle
            assert artifact_id == "a" and max_bytes == 4
            raise checkpoint_error

    def forbidden(*a, **k):
        raise AssertionError("unreached")

    try:
        result = run_tts_artifact_workflow(
            _gateway(tmp_path),
            object(),
            artifact_id="a",
            max_bytes=4,
            now=10,
            timeout=5,
            polling_interval=1,
            submission_transport=object(),
            status_transport=object(),
            artifact_transport=object(),
            checkpoint_store=ModernFailingStore(),
            start=lambda **_: TtsJobStartOutcome(TTS_JOB_START_SUCCESS, handle),
            wait=forbidden,
            retrieve=forbidden,
        )
    except UnboundLocalError as exc:
        pytest.fail(f"checkpoint failure escaped as UnboundLocalError: {exc}")
    assert result.status == TTS_ARTIFACT_WORKFLOW_CHECKPOINT_FAILED
    assert result.handle is handle and result.start is not None
    assert result.error is checkpoint_error
    assert result.wait is None and result.artifact is None


def test_timeout_is_preserved_and_never_retrieves(tmp_path):
    def forbidden(*a, **k):
        raise AssertionError("unreached")

    result = _run(tmp_path, lambda **_: TtsJobStartOutcome(TTS_JOB_START_SUCCESS, _handle()), lambda *a, **k: TtsJobWaitOutcome(TTS_JOB_WAIT_TIMEOUT, result=object()), forbidden)
    assert result.status == TTS_ARTIFACT_WORKFLOW_WAIT_FAILED
    assert result.wait.status == TTS_JOB_WAIT_TIMEOUT and result.artifact is None


def test_artifact_failure_is_preserved(tmp_path):
    result = _run(tmp_path, lambda **_: TtsJobStartOutcome(TTS_JOB_START_SUCCESS, _handle()), lambda *a, **k: TtsJobWaitOutcome(TTS_JOB_WAIT_SUCCESS, result=object()), lambda *a, **k: TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_MISSING, error=object()))
    assert result.status == TTS_ARTIFACT_WORKFLOW_ARTIFACT_FAILED
    assert result.artifact.status == TTS_JOB_ARTIFACT_MISSING


def test_invalid_caller_bounds_short_circuit_before_any_stage(tmp_path):
    def forbidden(*a, **k):
        raise AssertionError("unreached")

    gateway = _gateway(tmp_path)
    cases = [
        # artifact_id: non-string or empty/whitespace-only
        dict(artifact_id=None, max_bytes=4, timeout=5, polling_interval=1),
        dict(artifact_id=123, max_bytes=4, timeout=5, polling_interval=1),
        dict(artifact_id="", max_bytes=4, timeout=5, polling_interval=1),
        dict(artifact_id="   ", max_bytes=4, timeout=5, polling_interval=1),
        # max_bytes: boolean, non-integer, or <= 0
        dict(artifact_id="a", max_bytes=True, timeout=5, polling_interval=1),
        dict(artifact_id="a", max_bytes=False, timeout=5, polling_interval=1),
        dict(artifact_id="a", max_bytes=4.0, timeout=5, polling_interval=1),
        dict(artifact_id="a", max_bytes="4", timeout=5, polling_interval=1),
        dict(artifact_id="a", max_bytes=0, timeout=5, polling_interval=1),
        dict(artifact_id="a", max_bytes=-1, timeout=5, polling_interval=1),
        # timeout: boolean, non-numeric, non-finite, or negative (0 is valid)
        dict(artifact_id="a", max_bytes=4, timeout=True, polling_interval=1),
        dict(artifact_id="a", max_bytes=4, timeout=False, polling_interval=1),
        dict(artifact_id="a", max_bytes=4, timeout="5", polling_interval=1),
        dict(artifact_id="a", max_bytes=4, timeout=float("inf"), polling_interval=1),
        dict(artifact_id="a", max_bytes=4, timeout=float("-inf"), polling_interval=1),
        dict(artifact_id="a", max_bytes=4, timeout=float("nan"), polling_interval=1),
        dict(artifact_id="a", max_bytes=4, timeout=-5, polling_interval=1),
        # polling_interval: boolean, non-numeric, non-finite, or <= 0
        dict(artifact_id="a", max_bytes=4, timeout=5, polling_interval=True),
        dict(artifact_id="a", max_bytes=4, timeout=5, polling_interval=False),
        dict(artifact_id="a", max_bytes=4, timeout=5, polling_interval="1"),
        dict(artifact_id="a", max_bytes=4, timeout=5, polling_interval=float("inf")),
        dict(artifact_id="a", max_bytes=4, timeout=5, polling_interval=float("-inf")),
        dict(artifact_id="a", max_bytes=4, timeout=5, polling_interval=float("nan")),
        dict(artifact_id="a", max_bytes=4, timeout=5, polling_interval=0),
        dict(artifact_id="a", max_bytes=4, timeout=5, polling_interval=-1),
    ]
    for kwargs in cases:
        result = run_tts_artifact_workflow(
            gateway, object(), submission_transport=object(),
            status_transport=object(), artifact_transport=object(),
            start=forbidden, wait=forbidden, retrieve=forbidden,
            sleeper=lambda _: None, monotonic=lambda: 0, now=10, **kwargs,
        )
        assert result.status == TTS_ARTIFACT_WORKFLOW_INVALID
        assert result.handle is None and result.start is None
        assert result.wait is None and result.artifact is None


@pytest.mark.parametrize(
    "artifact_path,receipt_path,store",
    [
        ("artifact.wav", None, None),
        (None, "artifact.json", None),
        ("artifact.wav", "artifact.json", None),
    ],
)
def test_invalid_delivery_configuration_short_circuits_before_submission(
    tmp_path, artifact_path, receipt_path, store
):
    def forbidden(*a, **k):
        raise AssertionError("unreached")

    result = run_tts_artifact_workflow(
        _gateway(tmp_path), object(), artifact_id="a", max_bytes=4, now=10,
        timeout=5, polling_interval=1, submission_transport=object(),
        status_transport=object(), artifact_transport=object(),
        checkpoint_store=store, artifact_path=artifact_path, receipt_path=receipt_path,
        start=forbidden, wait=forbidden, retrieve=forbidden,
        sleeper=lambda _: None, monotonic=lambda: 0,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_INVALID
    assert result.handle is None and result.start is None


def test_unbound_delivery_checkpoint_store_short_circuits_before_submission(tmp_path):
    def forbidden(*a, **k):
        raise AssertionError("unreached")

    store = TtsJobLifecycleCheckpointStore(max_size=4096)
    result = run_tts_artifact_workflow(
        _gateway(tmp_path), object(), artifact_id="a", max_bytes=4, now=10,
        timeout=5, polling_interval=1, submission_transport=object(),
        status_transport=object(), artifact_transport=object(),
        checkpoint_store=store,
        artifact_path=tmp_path / "artifact.wav",
        receipt_path=tmp_path / "artifact.json",
        start=forbidden, wait=forbidden, retrieve=forbidden,
        sleeper=lambda _: None, monotonic=lambda: 0,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_INVALID
    assert not (tmp_path / "artifact.wav").exists()


def test_non_regular_delivery_target_short_circuits_before_submission(tmp_path):
    def forbidden(*a, **k):
        raise AssertionError("unreached")

    artifact = tmp_path / "artifact.wav"
    artifact.mkdir()
    store = TtsJobLifecycleCheckpointStore(tmp_path / "job.json", max_size=4096)
    result = run_tts_artifact_workflow(
        _gateway(tmp_path), object(), artifact_id="a", max_bytes=4, now=10,
        timeout=5, polling_interval=1, submission_transport=object(),
        status_transport=object(), artifact_transport=object(),
        checkpoint_store=store, artifact_path=artifact,
        receipt_path=tmp_path / "artifact.json",
        start=forbidden, wait=forbidden, retrieve=forbidden,
        sleeper=lambda _: None, monotonic=lambda: 0,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_INVALID


def test_valid_bounds_forward_exact_values_to_every_stage(tmp_path):
    handle = _handle()
    seen = []
    gateway = _gateway(tmp_path)
    request = object()
    submission_transport = object()
    status_transport = object()
    artifact_transport = object()
    def sleeper(_):
        return None

    def monotonic():
        return 0
    result = run_tts_artifact_workflow(
        gateway, request, artifact_id="a", max_bytes=4, now=10,
        timeout=0, polling_interval=1, submission_transport=submission_transport,
        status_transport=status_transport, artifact_transport=artifact_transport,
        start=lambda **kwargs: (seen.append(("start", kwargs)), TtsJobStartOutcome(TTS_JOB_START_SUCCESS, handle))[1],
        wait=lambda received, **kwargs: (seen.append(("wait", received, kwargs)), TtsJobWaitOutcome(TTS_JOB_WAIT_SUCCESS, result=object()))[1],
        retrieve=lambda received, received_gateway, **kwargs: (seen.append(("artifact", received, received_gateway, kwargs)), TtsJobArtifactOutcome(TTS_JOB_ARTIFACT_SUCCESS, result=object()))[1],
        sleeper=sleeper, monotonic=monotonic,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_SUCCESS
    assert result.handle is handle and result.artifact.status == TTS_JOB_ARTIFACT_SUCCESS
    assert [entry[0] for entry in seen] == ["start", "wait", "artifact"]
    assert seen[0][1]["gateway"] is gateway
    assert seen[0][1]["request"] is request
    assert seen[0][1]["transport"] is submission_transport
    assert seen[0][1]["now"] == 10
    assert seen[1][1] is handle
    assert seen[1][2]["timeout"] == 0 and seen[1][2]["polling_interval"] == 1
    assert seen[1][2]["gateway"] is gateway
    assert seen[1][2]["transport"] is status_transport
    assert seen[1][2]["sleeper"] is sleeper and seen[1][2]["monotonic"] is monotonic
    assert seen[1][2]["now"] == 10
    assert seen[2][1] is handle
    assert seen[2][2] is gateway
    assert seen[2][3]["artifact_id"] == "a" and seen[2][3]["max_bytes"] == 4
    assert seen[2][3]["transport"] is artifact_transport
    assert seen[2][3]["now"] == 10


def test_invalid_bounds_no_checkpoint_created_with_real_store(tmp_path):
    """With a real TtsJobLifecycleCheckpointStore, invalid bounds do not create a checkpoint."""
    store = TtsJobLifecycleCheckpointStore(tmp_path / "job.json", max_size=4096)
    gateway = _gateway(tmp_path)
    
    # Invalid artifact_id should short-circuit without writing to store
    result = run_tts_artifact_workflow(
        gateway, object(), artifact_id=None, max_bytes=4, timeout=5, polling_interval=1,
        submission_transport=object(), status_transport=object(), artifact_transport=object(),
        checkpoint_store=store,
        start=lambda **_: (_ for _ in ()).throw(AssertionError("unreached")),
        wait=lambda *a, **k: (_ for _ in ()).throw(AssertionError("unreached")),
        retrieve=lambda *a, **k: (_ for _ in ()).throw(AssertionError("unreached")),
        sleeper=lambda _: None, monotonic=lambda: 0, now=10,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_INVALID
    assert result.handle is None
    
    with pytest.raises(TtsJobLifecycleCheckpointError, match="checkpoint cannot be read"):
        store.load()


def test_failed_submission_no_checkpoint_created_with_real_store(tmp_path):
    """With a failed submission, no checkpoint is created and wait/retrieve are not entered."""
    store = TtsJobLifecycleCheckpointStore(tmp_path / "job.json", max_size=4096)
    gateway = _gateway(tmp_path)
    
    gateway = gateway.reserve_backend(
        lease_id="lease-77", holder_id="instance-77",
        lease=ListenerLease(LISTENER_LEASE_SCHEMA_VERSION, "tts", "build-77", "instance-77",
                             "synthesize", 1, 100, {"host": "127.0.0.1", "port": 12077}),
        now=10,
    )
    gateway = gateway.commit_backend(lease_id="lease-77", holder_id="instance-77",
                                     evidence=ReadyEvidence("lease-77", 1, 11), now=11)
    request = __import__("agent_rocko.adapters", fromlist=["TtsSynthesisSubmissionRequest"]).TtsSynthesisSubmissionRequest(
        "voice", CapabilityInvocation(CAPABILITY_INVOCATION_SCHEMA_VERSION, "tts", "build-77",
                                       "instance-77", "synthesize", "invoke-77", {"text": "hello"}))
    
    result = run_tts_artifact_workflow(
        gateway, request, artifact_id="valid-artifact", max_bytes=4, timeout=5, polling_interval=1,
        submission_transport=_SubmissionTransport(failing=True), status_transport=object(),
        artifact_transport=object(),
        checkpoint_store=store,
        wait=lambda *a, **k: (_ for _ in ()).throw(AssertionError("wait should not be called")),
        retrieve=lambda *a, **k: (_ for _ in ()).throw(AssertionError("retrieve should not be called")),
        sleeper=lambda _: None, monotonic=lambda: 0, now=10,
    )
    assert result.status == TTS_ARTIFACT_WORKFLOW_START_FAILED
    assert result.handle is None
    assert result.wait is None
    assert result.artifact is None
    
    with pytest.raises(TtsJobLifecycleCheckpointError, match="checkpoint cannot be read"):
        store.load()
