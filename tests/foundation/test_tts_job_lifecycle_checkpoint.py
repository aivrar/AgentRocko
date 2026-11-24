"""Focused strict checkpoint tests for the immutable TTS lifecycle handle."""

import json
from dataclasses import dataclass

import pytest

from agent_rocko.adapters.tts import TtsJobStatusResult
from agent_rocko.contract_spine import CapabilityRegistration
from agent_rocko.tts_job_lifecycle import (
    TTS_JOB_STATUS_SUCCESS,
    TtsJobLifecycleHandle,
    advance_tts_job_status,
)
from agent_rocko.tts_route import TTS_ROUTE_MISSING, TTS_ROUTE_SUCCESS, TtsRouteOutcome


def registration() -> CapabilityRegistration:
    return CapabilityRegistration(1, "tts", "build-1", "instance-1", "cap-1", 7, 100, {"host": "127.0.0.1", "port": 18443})


def handle() -> TtsJobLifecycleHandle:
    return TtsJobLifecycleHandle("build-1", "instance-1", "cap-1", "model-x", "job-1", registration())


def test_checkpoint_round_trip_is_complete_and_deterministic() -> None:
    original = handle()
    restored = TtsJobLifecycleHandle.from_json(original.to_json())

    assert restored == original
    assert restored.registration == original.registration
    assert original.to_json() == restored.to_json()
    assert original.to_json() == json.dumps(
        original.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p.update(schema_version=99),
        lambda p: p.pop("job_id"),
        lambda p: p.update(extra=True),
        lambda p: p["registration"].update(extra=True),
        lambda p: p["registration"].update(build_id="other"),
    ],
)
def test_checkpoint_dict_rejects_invalid_payloads(mutate) -> None:
    payload = handle().as_dict()
    mutate(payload)
    with pytest.raises((TypeError, ValueError)):
        TtsJobLifecycleHandle.from_dict(payload)


@pytest.mark.parametrize("payload", [None, [], "text", b"[]", b"not-json"])
def test_checkpoint_json_rejects_non_objects_and_malformed_json(payload) -> None:
    with pytest.raises((TypeError, ValueError)):
        TtsJobLifecycleHandle.from_json(payload)


def test_checkpoint_json_rejects_duplicate_keys() -> None:
    payload = handle().to_json().decode("utf-8")
    duplicate = payload[:-1] + ',"job_id":"job-duplicate"}'
    with pytest.raises(ValueError):
        TtsJobLifecycleHandle.from_json(duplicate)


@dataclass
class Boundary:
    calls: int = 0

    def route(self, **kwargs):
        return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "ok", registration())

    def status(self, **kwargs):
        self.calls += 1
        return TtsJobStatusResult(job_id="job-1", route="/status/job-1", payload={"state": "completed"})


def test_restored_handle_preserves_exact_instance_routing_boundary() -> None:
    boundary = Boundary()
    outcome = advance_tts_job_status(
        TtsJobLifecycleHandle.from_json(handle().to_json()),
        route=boundary.route,
        status=boundary.status,
    )
    assert outcome.status == TTS_JOB_STATUS_SUCCESS
    assert boundary.calls == 1


def test_restored_handle_mismatch_fails_before_transport() -> None:
    boundary = Boundary()

    def mismatched_route(**kwargs):
        return TtsRouteOutcome(TTS_ROUTE_SUCCESS, "replacement", {"wrong": True})

    outcome = advance_tts_job_status(
        TtsJobLifecycleHandle.from_json(handle().to_json()),
        route=mismatched_route,
        status=boundary.status,
    )
    assert outcome.status == TTS_ROUTE_MISSING
    assert boundary.calls == 0
