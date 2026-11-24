"""ACE generator + CLAP scorer composition, without downloading or loading models."""
from contextlib import contextmanager
from types import SimpleNamespace
import threading

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.omni_application_services import build_omni_generation_application_service_binding
from agent_rocko.omni_private_worker import OmniPrivateWorkerManager, OmniPrivateWorkerSupervisor, OmniPrivateWorkerConflict
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_omni_application_services import _GenericManager, _context, _ranked_payload


class CrossManager(_GenericManager):
    ace_id = "omni.ace_step.ranked-test"

    def __init__(self):
        super().__init__()
        self.role_calls = []
        self.aborted_workers = []

    def status(self, worker_id):
        if worker_id == self.ace_id:
            return {**super().status(self.worker_id), "worker_id": worker_id, "engine_id": "ace_step", "variant_id": "ace-1.5"}
        return super().status(worker_id)

    def validate_mode_prerequisites(self, worker_id, *, mode, timeout_seconds=5.0):
        # This fixture models plain generation, which has no extra ACE component.
        assert worker_id == self.ace_id and mode == "generate"
        assert 0 < timeout_seconds <= 5

    def audio_lab_state(self, worker_id, *, timeout_seconds=10):
        return {**super().audio_lab_state(worker_id, timeout_seconds=timeout_seconds), "sa": None}

    @contextmanager
    def cross_audio_ranked_session(self, worker_id, score_worker_id, *, timeout_seconds):
        assert worker_id == self.ace_id and score_worker_id == self.worker_id
        with super().audio_lab_ranked_session(score_worker_id, timeout_seconds=timeout_seconds):
            yield {"exclusive": True}

    def invoke(self, worker_id, **kwargs):
        assert worker_id == (self.worker_id if kwargs["mode"] == "clap_score" else self.ace_id)
        self.role_calls.append((worker_id, kwargs["mode"]))
        return {**super().invoke(self.worker_id, **kwargs), "worker_id": worker_id}

    def abort(self, worker_id, invocation_id):
        self.aborted_workers.append(worker_id)
        return {**super().abort(self.worker_id, invocation_id), "worker_id": worker_id}


def system(tmp_path):
    manager = CrossManager()
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    operations = DurableJobDocumentStore(tmp_path / "jobs.sqlite3")
    registry = build_application_service_registry((build_omni_generation_application_service_binding(
        None, artifacts, operations, generic_manager=manager),))
    body = _ranked_payload(engine_id="ace_step", worker_id=manager.ace_id)
    body["request"].pop("sampler")
    body["request"].update(score_worker_id=manager.worker_id, lyrics="instrumental", scheduler="euler")
    return registry, manager, body


def test_ace_ranked_uses_two_exact_workers_and_replays_without_work(tmp_path):
    registry, manager, body = system(tmp_path)
    manager.ranked_scores = [0.2, 0.9, 0.5]
    result = registry.invoke("omni.generate", _context(), body)
    assert result.ok, result.error_message
    assert result.result["engine_id"] == "ace_step"
    assert result.result["score_worker_id"] == manager.worker_id
    assert [item["candidate_index"] for item in result.result["candidates"]] == [2, 3, 1]
    assert manager.role_calls == [(manager.ace_id, "generate")] * 3 + [(manager.worker_id, "clap_score")] * 3
    assert all(manager.session_active_during_calls)
    assert all("score_worker_id" not in payload and "num_waveforms_per_prompt" not in payload for mode, payload, _ in manager.calls if mode == "generate")
    replay = registry.invoke("omni.generate", _context(), body)
    assert replay.ok and replay.result == result.result and manager.invoke_count == 6


def test_ace_ranked_requires_a_matching_scorer_before_generation(tmp_path):
    registry, manager, body = system(tmp_path)
    schema = registry.invoke("omni.generate", _context(), {"action": "schema", "engine_id": "ace_step", "mode": "generate_ranked"})
    assert schema.ok and "score_worker_id" in schema.result["required"]
    body["request"]["score_worker_id"] = manager.ace_id
    rejected = registry.invoke("omni.generate", _context(), body)
    assert not rejected.ok
    assert manager.invoke_count == manager.ranked_session_count == 0


def test_ace_ranked_scoring_cancel_reaches_both_workers_and_keeps_candidates(tmp_path):
    registry, manager, body = system(tmp_path)
    def cancel_on_score(_manager, mode, _payload):
        if mode == "clap_score":
            cancelled = registry.invoke("omni.generate", _context(), {"action": "cancel", "engine_id": "ace_step", "operation_id": body["operation_id"]})
            assert cancelled.ok, cancelled.error_message
    manager.on_invoke = cancel_on_score
    result = registry.invoke("omni.generate", _context(), body)
    assert result.ok, result.error_message
    assert result.result["state"] == "cancelled"
    assert set(manager.aborted_workers) == {manager.ace_id, manager.worker_id}
    assert manager.invoke_count == 4
    assert len(result.result["result"]["candidates"]) == 3


def test_ace_ranked_scoring_failure_recovers_candidates_without_generation(tmp_path):
    registry, manager, body = system(tmp_path)
    manager.raise_on_call = 4
    failed = registry.invoke("omni.generate", _context(), body)
    assert failed.status == 503
    replay = registry.invoke("omni.generate", _context(), body)
    assert replay.status == 409
    recovered = registry.invoke("omni.generate", _context(), {
        "action": "recover", "operation_id": body["operation_id"],
    })
    assert recovered.ok, recovered.error_message
    assert recovered.result["result"]["engine_id"] == "ace_step"
    assert recovered.result["result"]["score_worker_id"] == manager.worker_id
    assert len(recovered.result["result"]["candidates"]) == 3
    assert manager.invoke_count == 4
    assert not manager.ranked_session_active


def test_two_worker_lease_releases_first_lock_if_second_is_not_loaded():
    manager = OmniPrivateWorkerManager.__new__(OmniPrivateWorkerManager)
    workers = {}
    for identity, engine, loaded in (("a-generator", "ace_step", True), ("z-scorer", "audio_lab", False)):
        worker = OmniPrivateWorkerSupervisor.__new__(OmniPrivateWorkerSupervisor)
        worker.configuration = SimpleNamespace(engine_id=engine, worker_id=identity)
        worker._operation_lock = threading.RLock()
        worker._ranked_depth = {}
        worker.worker_lifecycle = SimpleNamespace(get=lambda key, loaded=loaded: SimpleNamespace(state="loaded" if loaded else "started"))
        workers[identity] = worker
    manager._require_worker = workers.__getitem__
    with pytest.raises(OmniPrivateWorkerConflict):
        with manager.cross_audio_ranked_session("a-generator", "z-scorer", timeout_seconds=1):
            pytest.fail("An unloaded scorer must not be admitted")
    released = []
    def acquire_after_failure():
        with workers["a-generator"]._operation_lock:
            released.append(True)
    waiter = threading.Thread(target=acquire_after_failure, daemon=True)
    waiter.start()
    waiter.join(timeout=1)
    assert released == [True], "Partial acquisition retained the generator lock"
