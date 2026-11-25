from __future__ import annotations

import ast
import logging
from pathlib import Path
from types import SimpleNamespace
import uuid

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.omni_application_services import (
    OmniApplicationOperationAuthority,
    build_omni_generation_application_service_binding,
)
from agent_rocko.omni_private_worker import OmniPrivateWorkerResourceDeferred
from tests.foundation.test_omni_application_services import (
    _context, _generic_payload, _generic_system,
)


def test_capacity_wait_survives_restart_and_exact_retry_generates_once(tmp_path):
    registry, manager, artifacts, operations, source = _generic_system(tmp_path)
    payload = _generic_payload(source.artifact_id)

    def defer(*args):
        raise OmniPrivateWorkerResourceDeferred("host_pressure_ram: wait")

    manager.before_invoke = defer
    held = registry.invoke("omni.generate", _context(), payload)
    assert held.status == 503
    saved = operations.load("omni:generic-omni-operation-1")
    assert saved.document["state"] == "reserved"
    assert saved.document["failure_code"] == "omni.resource_wait"
    assert manager.invoke_count == 0
    registry = build_application_service_registry((
        build_omni_generation_application_service_binding(
            None, artifacts, operations, generic_manager=manager),
    ))
    recovered = registry.invoke("omni.generate", _context(), {
        "action": "recover", "operation_id": payload["operation_id"],
    })
    assert recovered.ok
    assert recovered.result["result"]["generation_started"] is False
    changed = {**payload, "request": {**payload["request"], "prompt": "different"}}
    assert registry.invoke("omni.generate", _context(), changed).status == 409
    manager.before_invoke = None
    completed = registry.invoke("omni.generate", _context(), payload)
    assert completed.ok
    assert registry.invoke("omni.generate", _context(), payload).ok
    assert manager.invoke_count == 1


def test_capacity_wait_cancellation_cannot_be_reopened(tmp_path):
    registry, manager, _, operations, source = _generic_system(tmp_path)
    payload = _generic_payload(source.artifact_id)

    def defer(*args):
        raise OmniPrivateWorkerResourceDeferred("host_pressure_cpu: wait")

    manager.before_invoke = defer
    assert registry.invoke("omni.generate", _context(), payload).status == 503
    manager.abort_conflict = True
    cancelled = registry.invoke("omni.generate", _context(), {
        "action": "cancel", "operation_id": payload["operation_id"], "engine_id": "audio_lab",
    })
    assert cancelled.ok and cancelled.result["operation"]["state"] == "cancelled"
    assert manager.abort_count == 0
    manager.before_invoke = None
    assert registry.invoke("omni.generate", _context(), payload).result["state"] == "cancelled"
    assert manager.invoke_count == 0


@pytest.mark.parametrize("cancel", [False, True])
def test_resident_worker_wait_continues_or_cancels_before_dispatch(tmp_path, monkeypatch, cancel):
    from tests.foundation.test_omni_private_worker import _manager, _configuration
    from agent_rocko.omni_private_worker import OmniPrivateWorkerCancelledBeforeEffect

    manager, containment, lifecycle, broker = _manager(tmp_path)
    configuration = _configuration()
    manager.start(configuration)
    manager.load(configuration.worker_id)
    probes = []
    monkeypatch.setattr("agent_rocko.omni_private_worker.RESOURCE_WAIT_SECONDS", 2)

    def pressure(request):
        probes.append(request)
        return "host_pressure_sampling" if len(probes) == 1 else None

    broker.pressure_guard = pressure
    try:
        arguments = dict(invocation_id="wait-test", mode="chat", payload={"text": "hello"},
                         timeout_seconds=5, cancel_check=lambda: cancel and bool(probes))
        if cancel:
            with pytest.raises(OmniPrivateWorkerCancelledBeforeEffect):
                manager.invoke(configuration.worker_id, **arguments)
            assert len(probes) == 1
        else:
            assert manager.invoke(configuration.worker_id, **arguments)["result"]["status"] == "ok"
            assert len(probes) == 2
        assert lifecycle.get(configuration.worker_id).state == "loaded"
        assert manager.status(configuration.worker_id)["active_invocation"] is None
    finally:
        manager.stop(configuration.worker_id)
    assert not containment.active() and broker.snapshot()["active_count"] == 0


def test_two_authorities_cannot_both_resume_one_no_effect_wait(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    registry, manager, _, operations, source = _generic_system(tmp_path)
    payload = _generic_payload(source.artifact_id)

    def defer(*args):
        raise OmniPrivateWorkerResourceDeferred("host_pressure_sampling")

    manager.before_invoke = defer
    assert registry.invoke("omni.generate", _context(), payload).status == 503
    document = operations.load("omni:generic-omni-operation-1").document
    authorities = [OmniApplicationOperationAuthority(operations) for _ in range(2)]
    barrier = Barrier(2)

    def claim(authority):
        barrier.wait(timeout=5)
        return authority.reserve(
            operation_id=document["operation_id"], owner_id=document["owner_id"],
            idempotency_key=document["idempotency_key"], engine_id=document["engine_id"],
            request=payload, job_id=document["job_id"], worker_id=document["worker_id"],
            mode=document["mode"], streaming=document["streaming"],
        )[1]

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(claim, authorities)) == [False, True]


def chunk_harness(tmp_path, verification):
    import sys

    tree = ast.parse(Path("engines/tts_server/server/tts_api_server.py").read_bytes())
    names = {"SpeechVerificationUnavailable", "_verify_generated_chunk", "_process_single_chunk"}
    definitions = [node for node in tree.body
                   if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names]
    clock = SimpleNamespace(value=0.0)
    cancelled = [False]
    generated, verified, updates = [], [], []

    def infer(*args, **kwargs):
        generated.append(args)
        return [0.1] * 20, 20

    def write(name, *args, **kwargs):
        Path(name).write_bytes(b"same generated chunk")

    def verify(path, *args, **kwargs):
        verified.append((path, Path(path).read_bytes()))
        return verification(namespace, len(verified), cancelled)

    from agent_rocko.speech_postprocessing import SpeechPostprocessingUnavailable
    namespace = {
        "SpeechPostprocessingUnavailable": SpeechPostprocessingUnavailable,
        "Path": Path, "httpx": SimpleNamespace(Client=object), "uuid": uuid,
        "time": SimpleNamespace(monotonic=lambda: clock.value,
                                sleep=lambda seconds: setattr(clock, "value", clock.value + seconds)),
        "job_manager": SimpleNamespace(is_cancelled=lambda _: cancelled[0],
                                       update_chunk=lambda *args, **kwargs: updates.append(kwargs)),
        "_infer_via_worker": infer, "OUTPUT_DIR": tmp_path,
        "_subtitle_source_text": lambda model, text: text,
        "_verify_whisper_via_worker": verify, "WHISPER_MODEL_SIZE": "base",
        "logger": logging.getLogger(__name__), "_ts": lambda: "test",
    }
    exec(compile(ast.Module(body=definitions, type_ignores=[]), "actual-speech-chunk", "exec"), namespace)
    destination = tmp_path / "job"
    destination.mkdir()
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
        monkeypatch.setitem(sys.modules, "soundfile", SimpleNamespace(write=write, read=lambda _: ([0.1] * 20, 20)))
        result = namespace["_process_single_chunk"](
            "kokoro", "job", 0, "hello", {}, {}, destination,
            20, 1.0, 0, 0, 90, True, True, 3, None,
        )
    return result, generated, verified, updates, destination


def test_verifier_recovers_without_generating_speech_twice(tmp_path):
    def verify(namespace, attempt, cancelled):
        if attempt < 3:
            raise namespace["SpeechVerificationUnavailable"]("worker busy")
        return True, 1.0, "hello"

    result, generated, verified, _, destination = chunk_harness(tmp_path, verify)
    assert result is None
    assert len(generated) == 1 and len(verified) == 3
    assert len(set(verified)) == 1
    assert (destination / "chunk_000.wav").read_bytes() == b"same generated chunk"
    assert not list(tmp_path.glob("raw_*.wav"))


def test_unavailable_verifier_is_bounded_and_never_passes_unverified_audio(tmp_path):
    def verify(namespace, attempt, cancelled):
        raise namespace["SpeechVerificationUnavailable"]("managed worker unavailable")

    result, generated, verified, updates, destination = chunk_harness(tmp_path, verify)
    assert result["error"] == "verification_unavailable"
    assert result["reason"] == "managed worker unavailable"
    assert len(generated) == 1 and len(verified) == 3
    assert not list(destination.iterdir()) and not list(tmp_path.glob("raw_*.wav"))
    assert all(update["status"] == "failed" for update in updates)


def test_verification_wait_honors_cancel_without_regeneration(tmp_path):
    def verify(namespace, attempt, cancelled):
        cancelled[0] = True
        raise namespace["SpeechVerificationUnavailable"]("worker busy")

    result, generated, verified, _, destination = chunk_harness(tmp_path, verify)
    assert result["error"] == "cancelled"
    assert len(generated) == len(verified) == 1
    assert not list(destination.iterdir()) and not list(tmp_path.glob("raw_*.wav"))


def test_real_transcript_mismatch_still_uses_quality_retry(tmp_path):
    result, generated, verified, _, _ = chunk_harness(
        tmp_path, lambda ns, attempt, cancel: (attempt > 1, 1.0 if attempt > 1 else 0.0, "hello"),
    )
    assert result is None
    assert len(generated) == len(verified) == 2
    assert verified[0][0] != verified[1][0]
