"""Focused tests for one-shot TTS lifecycle continuation."""

import json

import pytest

from agent_rocko.legacy_api import (
    LISTENER_LEASE_SCHEMA_VERSION,
    ListenerLease,
    ReadyEvidence,
    SharedIngressGateway,
)
from agent_rocko.adapters.tts import TtsJobStatusError, TtsJobStatusResult
from agent_rocko.contract_spine import CapabilityRegistration
from agent_rocko.tts_job_lifecycle import (
    TTS_JOB_STATUS_SUCCESS,
    TTS_JOB_STATUS_TRANSPORT,
    TtsJobLifecycleHandle,
)
from agent_rocko.tts_job_lifecycle_checkpoint_store import (
    TtsJobLifecycleCheckpointError,
    TtsJobLifecycleCheckpointStore,
)
from agent_rocko.tts_job_lifecycle_continuation import (
    continue_tts_job_lifecycle,
)


def _handle() -> TtsJobLifecycleHandle:
    registration = CapabilityRegistration(
        1, "tts", "build-1", "instance-1", "cap-1", 7, 100,
        {"host": "127.0.0.1", "port": 18443},
    )
    return TtsJobLifecycleHandle(
        "build-1", "instance-1", "cap-1", "model-x", "raw-job-1", registration
    )


def _save(path, handle=None):
    TtsJobLifecycleCheckpointStore(path, max_size=4096).save(handle or _handle())


class _Response:
    status_code = 200

    def json(self):
        return {"state": "running"}


class _Transport:
    def __init__(self):
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        return _Response()


class _FailingTransport:
    def get(self, url, **kwargs):
        raise RuntimeError("typed")


def _gateway(tmp_path):
    gateway = SharedIngressGateway.create(
        tmp_path / "ingress.json",
        gateway_id="gateway",
        endpoint={"host": "127.0.0.1", "port": 18444},
    )
    lease = ListenerLease(
        LISTENER_LEASE_SCHEMA_VERSION,
        "tts",
        "build-1",
        "instance-1",
        "cap-1",
        7,
        100,
        {"host": "127.0.0.1", "port": 18443},
    )
    gateway = gateway.reserve_backend(
        lease_id="lease", holder_id="holder", lease=lease, now=10
    )
    return gateway.commit_backend(
        lease_id="lease",
        holder_id="holder",
        evidence=ReadyEvidence("lease", 7, 11),
        now=11,
    )


def test_continuation_restores_exact_identity_and_calls_status_once(tmp_path):
    path = tmp_path / "job.json"
    original = _handle()
    _save(path, original)
    transport = _Transport()
    outcome = continue_tts_job_lifecycle(
        path, max_size=4096, gateway=_gateway(tmp_path), now=20, transport=transport
    )
    assert outcome.status == TTS_JOB_STATUS_SUCCESS
    assert isinstance(outcome.result, TtsJobStatusResult)
    assert outcome.result.job_id == "raw-job-1"
    assert transport.calls == ["http://127.0.0.1:18443/api/jobs/raw-job-1"]


def test_continuation_returns_typed_failure_unchanged(tmp_path):
    path = tmp_path / "job.json"
    _save(path)
    outcome = continue_tts_job_lifecycle(
        path,
        max_size=4096,
        gateway=_gateway(tmp_path),
        now=20,
        transport=_FailingTransport(),
    )
    assert outcome.status == TTS_JOB_STATUS_TRANSPORT
    assert isinstance(outcome.error, TtsJobStatusError)
    assert outcome.error.code == "transport_failure"
    assert outcome.error.route == "/api/jobs/raw-job-1"


@pytest.mark.parametrize("kind", ["missing", "malformed", "oversized", "identity"])
def test_invalid_checkpoint_fails_before_advancement(tmp_path, monkeypatch, kind):
    path = tmp_path / "job.json"
    if kind == "malformed":
        path.write_bytes(b"not-json")
    elif kind == "oversized":
        path.write_bytes(b"x" * 11)
    elif kind == "identity":
        payload = _handle().as_dict()
        payload["registration"]["build_id"] = "other"
        path.write_text(json.dumps(payload), encoding="utf-8")

    calls = []
    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_continuation.advance_tts_job_status",
        lambda handle: calls.append(handle),
    )
    with pytest.raises(TtsJobLifecycleCheckpointError):
        continue_tts_job_lifecycle(
            path,
            max_size=10 if kind == "oversized" else 4096,
            gateway=_gateway(tmp_path),
            now=20,
            transport=_Transport(),
        )
    assert calls == []


def test_continuation_rejects_non_positive_max_size_before_advancement(tmp_path, monkeypatch):
    path = tmp_path / "job.json"
    _save(path)
    calls = []
    monkeypatch.setattr(
        "agent_rocko.tts_job_lifecycle_continuation.advance_tts_job_status",
        lambda handle: calls.append(handle),
    )
    with pytest.raises(ValueError):
        continue_tts_job_lifecycle(
            path,
            max_size=0,
            gateway=_gateway(tmp_path),
            now=20,
            transport=_Transport(),
        )
    assert calls == []
