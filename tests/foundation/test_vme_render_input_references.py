"""SK1: an admitted VME render holds its input media ("vme-render-input:" references, owner kind component) so
the storage keeper cannot clean a clip removed from the project while the render runs or waits for Recover
(indeterminate). Completed, failed and cancelled renders drop those holds; their "vme-render:" output and
receipt references stay. A start removes holds an earlier process left on an already-ended render."""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.operation_debug_log import OperationDebugLog
from agent_rocko.product_artifacts import ProductArtifactReference, ProductArtifactStore
from agent_rocko import vme_render_runtime as vrr
from agent_rocko.vme_render_runtime import VmeProjectRenderRuntime, VmeRenderCapacity, _input_reference_id

NOW = time.time_ns()
GENERATOR = "gen-op-1"


def _runtime(root, *, operation_log=None):
    return VmeProjectRenderRuntime(
        lambda _selector: {}, ProductArtifactStore(root / "artifacts"),
        DurableJobDocumentStore(root / "jobs" / "vme-render-operations.sqlite3"), process_runner=None,
        owner_instance_id="render-input-refs-test", operation_log=operation_log,
        ffmpeg_executable=str(root / "missing-ffmpeg"),
        ffprobe_executable=str(root / "missing-ffprobe"))


def _clip(artifacts, content):
    """Generated media whose own making has ended: without the render's hold the keeper could clean it."""
    clip = artifacts.put_bytes(content, media_type="video/mp4", producer="agent-rocko.test.generate")
    artifacts.add_reference(ProductArtifactReference(
        "gen:" + clip.sha256[:16], clip.artifact_id, "operation", GENERATOR, "output", NOW - 1, None))
    return clip


def _analysis(inputs, dependencies):
    return {
        "execution_ready": True,
        "availability": {"blockers": [], "encoding": {"encoder": "libx264", "device_uuid": None,
                                                      "fallback_reason": None}},
        "project": {"selector": {"kind": "current"}, "revision": 1, "change_token": "change-token",
                    "project_sha256": "2" * 64},
        "input_artifact_ids": tuple(inputs),
        "dependency_artifact_ids": tuple(dependencies),
        "estimated_working_bytes": 1,
        "project_document": {},
    }


@pytest.fixture
def setup(tmp_path, monkeypatch):
    root = tmp_path / "state"
    root.mkdir()
    runtime = _runtime(root)
    clip = _clip(runtime.artifacts, b"clip bytes")
    sidecar = _clip(runtime.artifacts, b"speech sidecar bytes")
    analysis = _analysis((clip.artifact_id,), (clip.artifact_id, sidecar.artifact_id))
    monkeypatch.setattr(runtime, "analyze", lambda *_a, **_k: analysis)
    monkeypatch.setattr(runtime, "_ensure_worker_locked", lambda: None)  # admission only, no worker
    yield root, runtime, clip, sidecar
    runtime._queued.clear()
    runtime._queue.clear()


def _render(runtime, operation_id):
    return runtime.render({"kind": "current"}, expected_revision=None, expected_change_token=None,
                          operation_id=operation_id, owner_id="vme-owner", idempotency_key=operation_id + "-key")


def _input_refs(artifacts, artifact):
    return {ref.reference_id for ref in artifacts.references(artifact.artifact_id)
            if ref.reference_id.startswith("vme-render-input:")}


def _release(artifacts, artifact, operation_id, render_state):
    return artifacts.release_finished_generation(
        artifact.artifact_id,
        owner_states={("operation", GENERATOR): "ended", ("operation", operation_id): render_state},
        confirmation=f"release-finished:{artifact.artifact_id}")


def _snapshot(runtime, operation_id):
    return runtime.operations.store.load("vme-render:" + operation_id)


def test_reference_id_is_deterministic_and_distinct_from_output_references():
    reference = _input_reference_id("op-1", "a" * 64)
    assert reference == _input_reference_id("op-1", "a" * 64)
    prefix = "vme-render-input:component:"
    assert reference.startswith(prefix) and len(reference) == len(prefix) + 32
    assert reference != _input_reference_id("op-1", "a" * 64, legacy=True)
    assert reference != _input_reference_id("op-2", "a" * 64)


@pytest.mark.parametrize("wait_for_recover", [False, True])
def test_admitted_and_recoverable_renders_keep_their_inputs(setup, wait_for_recover):
    _root, runtime, clip, sidecar = setup
    projected = _render(runtime, "r-1")
    assert projected["execution_phase"] == "queued"
    for artifact in (clip, sidecar):
        refs = runtime.artifacts.references(artifact.artifact_id)
        held = [ref for ref in refs if ref.reference_id == _input_reference_id("r-1", artifact.artifact_id)]
        assert len(held) == 1
        assert (held[0].owner_kind, held[0].owner_id, held[0].purpose, held[0].retain_until_ns) == (
            "component", "vme-render:r-1", "vme.render.input", None)
    if wait_for_recover:
        runtime._queued.clear()
        runtime._queue.clear()
        runtime.operations.transition(_snapshot(runtime, "r-1"), "indeterminate",
                                      failure_code="vme.render.restart_recovery_required")
        assert _snapshot(runtime, "r-1").document["state"] == "indeterminate"
    for artifact in (clip, sidecar):
        assert len(_input_refs(runtime.artifacts, artifact)) == 1
        result = _release(runtime.artifacts, artifact, "r-1", "active")
        assert result["deleted"] is False and "component" in result["reasons"]
        assert runtime.artifacts.get(artifact.artifact_id) is not None


@pytest.mark.parametrize("state", ["completed", "failed", "cancelled"])
def test_terminal_render_drops_input_holds_and_keeps_output_references(setup, state):
    _root, runtime, clip, sidecar = setup
    _render(runtime, "r-1")
    runtime._queued.clear()
    runtime._queue.clear()
    output = runtime.artifacts.put_bytes(b"render output", media_type="video/mp4", producer="agent-rocko.vme.render")
    output_ref = "vme-render:" + "f" * 32
    runtime.artifacts.add_reference(ProductArtifactReference(
        output_ref, output.artifact_id, "operation", "r-1", "vme.render.output", NOW - 1, None))
    runtime.operations.transition(_snapshot(runtime, "r-1"), state)
    for artifact in (clip, sidecar):
        assert _input_refs(runtime.artifacts, artifact) == set()
    assert runtime.artifacts.get_reference(output_ref) is not None
    # With the hold gone the ended clip is the keeper's to clean again.
    assert _release(runtime.artifacts, clip, "r-1", "ended")["deleted"] is True


def test_capacity_refusal_drops_the_input_holds(setup, monkeypatch):
    _root, runtime, clip, sidecar = setup
    monkeypatch.setattr(vrr, "VME_RENDER_ADMITTED_CAPACITY", 0)
    with pytest.raises(VmeRenderCapacity):
        _render(runtime, "r-full")
    assert _snapshot(runtime, "r-full").document["failure_code"] == "vme.render.queue_capacity_exceeded"
    assert _input_refs(runtime.artifacts, clip) == set() and _input_refs(runtime.artifacts, sidecar) == set()


def test_enqueue_failure_drops_the_input_holds(setup, monkeypatch):
    _root, runtime, clip, sidecar = setup

    def broken_worker():
        raise vrr.VmeRenderRuntimeError("VME render worker is unavailable")

    monkeypatch.setattr(runtime, "_ensure_worker_locked", broken_worker)
    with pytest.raises(vrr.VmeRenderRuntimeError):
        _render(runtime, "r-enqueue")
    assert _snapshot(runtime, "r-enqueue").document["failure_code"] == "vme.render.queue_admission_failed"
    assert _input_refs(runtime.artifacts, clip) == set() and _input_refs(runtime.artifacts, sidecar) == set()


def test_partial_acquire_failure_rolls_back_and_fails_the_render(setup, monkeypatch):
    _root, runtime, clip, sidecar = setup
    real = runtime.artifacts.ensure_reference

    def fail_second(reference):
        if reference.artifact_id == sidecar.artifact_id:
            raise OSError("disk went away")
        return real(reference)

    monkeypatch.setattr(runtime.artifacts, "ensure_reference", fail_second)
    with pytest.raises(OSError):
        _render(runtime, "r-partial")
    snapshot = _snapshot(runtime, "r-partial")
    assert (snapshot.document["state"], snapshot.document["failure_code"]) == (
        "failed", "vme.render.input_reference_failed")
    assert _input_refs(runtime.artifacts, clip) == set() and _input_refs(runtime.artifacts, sidecar) == set()


def test_input_cleaned_during_admission_reports_missing_input(setup, monkeypatch):
    _root, runtime, clip, sidecar = setup
    ensure_reference = runtime.artifacts.ensure_reference

    def clean_before_ensure(reference):
        if reference.artifact_id == sidecar.artifact_id:
            assert _release(runtime.artifacts, sidecar, "r-missing", "active")["deleted"] is True
        return ensure_reference(reference)

    monkeypatch.setattr(runtime.artifacts, "ensure_reference", clean_before_ensure)
    with pytest.raises(vrr.VmeRenderInputMissing, match=f"input artifact is missing: {sidecar.artifact_id}"):
        _render(runtime, "r-missing")
    snapshot = _snapshot(runtime, "r-missing")
    assert snapshot.document["state"] == "failed"
    assert snapshot.document["failure_code"] == "vme.render.input_reference_failed"
    assert _input_refs(runtime.artifacts, clip) == set()


def test_terminal_callback_runs_after_save_outside_lock_even_when_logging_fails(setup, monkeypatch):
    _root, runtime, clip, sidecar = setup
    _render(runtime, "r-log")
    before = _snapshot(runtime, "r-log")
    authority = runtime.operations
    release = authority._on_terminal
    called = []

    def lock_is_available():
        acquired = authority._lock.acquire(blocking=False)
        if acquired:
            authority._lock.release()
        return acquired

    def on_terminal(saved):
        assert saved == _snapshot(runtime, "r-log")
        with ThreadPoolExecutor(max_workers=1) as executor:
            assert executor.submit(lock_is_available).result()
        called.append(saved)
        release(saved)

    def fail_log(*_args):
        raise OSError("log unavailable")

    monkeypatch.setattr(authority, "_on_terminal", on_terminal)
    monkeypatch.setattr(authority, "_log", fail_log)
    with pytest.raises(OSError, match="log unavailable"):
        authority.transition(before, "failed")
    [saved] = called
    assert saved.document["state"] == "failed"
    assert authority.transition(saved, "failed") == saved
    assert called == [saved]
    for artifact in (clip, sidecar):
        assert _input_refs(runtime.artifacts, artifact) == set()


def test_release_failure_never_aborts_the_terminal_transition(setup, monkeypatch):
    _root, runtime, clip, _sidecar = setup
    _render(runtime, "r-1")
    runtime._queued.clear()
    runtime._queue.clear()

    def broken_remove(*_a, **_k):
        raise OSError("disk went away")

    monkeypatch.setattr(runtime.artifacts, "remove_reference", broken_remove)
    saved = runtime.operations.transition(_snapshot(runtime, "r-1"), "failed", failure_code="vme.render.test")
    assert saved.document["state"] == "failed"
    assert len(_input_refs(runtime.artifacts, clip)) == 1  # left for the next start


def _save_render(runtime, operation_id, state, phase, clip, *, dependencies=()):
    """A render record as an earlier process left it."""
    reserved, fresh = runtime.operations.reserve(
        operation_id=operation_id, owner_id="vme-owner", idempotency_key=operation_id + "-key",
        request_sha256="1" * 64, selector={"kind": "current"}, project_sha256="2" * 64, project_revision=0,
        project_change_token="change-token", input_artifact_ids=(clip.artifact_id,),
        dependency_artifact_ids=dependencies or (clip.artifact_id,), estimated_working_bytes=1)
    assert fresh is True
    return runtime.operations.store.save(
        reserved.document_id, {**reserved.document, "state": state, "execution_phase": phase},
        expected_revision=reserved.revision, command_id=operation_id + ":test-state")


def test_ended_render_hold_cannot_give_media_a_generation_record(tmp_path):
    runtime = _runtime(tmp_path)
    artifacts = runtime.artifacts
    clip = artifacts.put_bytes(b"clip without generation", media_type="video/mp4", producer="test")
    before = _release(artifacts, clip, "r-ended", "ended")
    assert before["deleted"] is False and before["reasons"] == ["no_generation_record"]

    saved = _save_render(runtime, "r-ended", "reserved", "running", clip)
    runtime._acquire_input_references(saved)
    # Simulate process exit after the terminal save, before the release callback.
    ended = runtime.operations.store.save(
        saved.document_id, {**saved.document, "state": "failed", "execution_phase": "failed"},
        expected_revision=saved.revision, command_id="r-ended:terminal")
    held = _release(artifacts, clip, "r-ended", "ended")
    assert held["deleted"] is False
    assert set(held["reasons"]) == {"component", "no_generation_record"}
    assert artifacts.get(clip.artifact_id) is not None

    runtime._release_input_references(ended)
    after = _release(artifacts, clip, "r-ended", "ended")
    assert after["deleted"] is False and after["reasons"] == ["no_generation_record"]


@pytest.mark.parametrize(("state", "phase", "missing"), [
    ("indeterminate", "recovery_required", False),
    ("indeterminate", "recovery_required", True),
    ("reserved", "running", False),
    ("reserved", "step-from-another-build", False),
])
def test_start_backfills_recoverable_renders(tmp_path, state, phase, missing):
    runtime = _runtime(tmp_path)
    clip = _clip(runtime.artifacts, b"clip bytes")
    sidecar = _clip(runtime.artifacts, b"sidecar bytes")
    operation_id = "r-backfill"
    _save_render(runtime, operation_id, state, phase, clip,
                 dependencies=(sidecar.artifact_id, clip.artifact_id))
    if missing:
        assert _release(runtime.artifacts, sidecar, operation_id, "unknown")["deleted"] is True
    log = OperationDebugLog(tmp_path / "logs")

    restarted = _runtime(tmp_path, operation_log=log)
    snapshot = _snapshot(restarted, operation_id)
    assert (snapshot.document["state"], snapshot.document["execution_phase"]) == (
        "indeterminate", "recovery_required")
    assert _input_refs(restarted.artifacts, clip) == {_input_reference_id(operation_id, clip.artifact_id)}
    sidecar_id = _input_reference_id(operation_id, sidecar.artifact_id)
    assert (restarted.artifacts.get_reference(sidecar_id) is None) == missing
    notes = log.tail(limit=5, event_type="vme.render_input_missing")
    assert len(notes) == int(missing)
    if missing:
        assert notes[0]["details"]["failure"]["code"] == "vme.render.input_missing"

    again = _runtime(tmp_path)
    assert _input_refs(again.artifacts, clip) == {_input_reference_id(operation_id, clip.artifact_id)}
    assert again.artifacts.get_reference(sidecar_id) == restarted.artifacts.get_reference(sidecar_id)


def test_start_removes_leaked_holds_of_ended_renders_and_keeps_recoverable_ones(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    runtime = _runtime(root)
    clip = _clip(runtime.artifacts, b"clip bytes")
    cases = {
        "r-completed": ("completed", "completed"),
        "r-failed": ("failed", "failed"),
        "r-cancelled": ("cancelled", "cancelled"),
        "r-recovery": ("indeterminate", "recovery_required"),
    }
    for operation_id, (state, phase) in cases.items():
        saved = _save_render(runtime, operation_id, state, phase, clip)
        runtime.artifacts.add_reference(ProductArtifactReference(
            _input_reference_id(operation_id, clip.artifact_id, legacy=True), clip.artifact_id,
            "operation", operation_id, "vme.render.input", saved.created_at_ns, None))
    assert len(_input_refs(runtime.artifacts, clip)) == 4
    restarted = _runtime(root)
    assert _input_refs(restarted.artifacts, clip) == {_input_reference_id("r-recovery", clip.artifact_id)}
    assert restarted.operations.store.load("vme-render:r-recovery").document["state"] == "indeterminate"


def test_start_keeps_holds_of_a_render_interrupted_mid_run(tmp_path):
    root = tmp_path / "state"
    root.mkdir()
    runtime = _runtime(root)
    clip = _clip(runtime.artifacts, b"clip bytes")
    saved = _save_render(runtime, "r-running", "reserved", "running", clip)
    runtime._acquire_input_references(saved)
    restarted = _runtime(root)
    snapshot = restarted.operations.store.load("vme-render:r-running")
    assert (snapshot.document["state"], snapshot.document["execution_phase"]) == (
        "indeterminate", "recovery_required")
    assert _input_refs(restarted.artifacts, clip) == {_input_reference_id("r-running", clip.artifact_id)}
