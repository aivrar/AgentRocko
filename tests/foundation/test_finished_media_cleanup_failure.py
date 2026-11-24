from pathlib import Path

import pytest

import agent_rocko.finished_media_runtime as media
from .test_finished_media_contracts import _plan, _runtime, _wav_bytes


def _refusing_cleanup(tmp_path, monkeypatch, *, after_native=False):
    runtime, artifacts, _broker = _runtime(tmp_path)
    source = artifacts.put_bytes(_wav_bytes(), media_type="audio/wav", producer="fixture")
    runtime.analyze = lambda _plan: {"execution_ready": True, "availability": {"blockers": []}}
    monkeypatch.setattr(media, "_binary", lambda _value: Path(__file__).resolve())
    native_calls = []

    def probe(*_args, **_kwargs):
        native_calls.append("probe")
        return {"audio_stream_count": 1, "video_stream_count": 0, "duration_seconds": 1.0}, None

    runtime._probe = probe
    runtime._process_evidence = lambda _result: {}

    def native(_request, arguments, **_kwargs):
        native_calls.append("transcode")
        Path(arguments[-1]).write_bytes(b"partial media")
        raise RuntimeError("simulated failed transcode")

    monkeypatch.setattr(runtime.process_runner, "run", native)
    real_unlink = Path.unlink
    refused = []

    def unlink(path, *args, **kwargs):
        if (path.parent == artifacts.temporary_root and path.name.startswith(".media-output-")
                and (not after_native or "transcode" in native_calls)):
            refused.append(path)
            raise PermissionError("fixture owns this locked temp output")
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    return runtime, artifacts, _plan(source.artifact_id), native_calls, refused, real_unlink


@pytest.mark.parametrize("after_native", [False, True])
def test_temporary_cleanup_failure_releases_owner_and_recovers_without_render(
    tmp_path, monkeypatch, after_native,
):
    runtime, artifacts, plan, calls, refused, real_unlink = _refusing_cleanup(
        tmp_path, monkeypatch, after_native=after_native,
    )
    with pytest.raises(PermissionError, match="locked temp"):
        runtime.submit(plan, operation_id="cleanup-test", owner_id="user", idempotency_key="one")
    assert runtime._active == {}
    operation = runtime.operation("cleanup-test")
    assert operation.state == "indeterminate"
    assert operation.jobs[0].cleanup_truth == "unknown"
    assert operation.failure.code == "media.temporary_cleanup_failed"
    stored = runtime.operation_store.load("cleanup-test")
    assert stored.document["final_receipt"]["temporary_output_removed"] is False
    assert refused[-1].exists()
    assert runtime.cancel("cleanup-test").state == "indeterminate"
    assert runtime.recover("cleanup-test").jobs[0].cleanup_truth == "unknown"
    assert runtime.operation_store.load("cleanup-test").revision == stored.revision
    assert calls == (["probe", "transcode"] if after_native else ["probe"])
    original_calls = list(calls)

    monkeypatch.setattr(Path, "unlink", real_unlink)
    restarted = media.FinishedMediaRuntime(
        runtime.operation_store, artifacts, process_runner=runtime.process_runner,
        owner_instance_id="restarted-media-tests",
    )
    restarted._execute = lambda *_args, **_kwargs: pytest.fail("cleanup recovery reran media")
    recovered = restarted.recover("cleanup-test")
    assert recovered.state == "failed"  # Cleanup alone cannot invent an accepted output.
    assert recovered.jobs[0].cleanup_truth == "known"
    assert not refused[-1].exists()
    final = runtime.operation_store.load("cleanup-test")
    assert final.document["attempt"] == stored.document["attempt"]
    assert final.document["final_receipt"]["temporary_output_removed"] is True
    assert final.document["artifact_ids"] == stored.document["artifact_ids"]
    restarted.recover("cleanup-test")
    assert runtime.operation_store.load("cleanup-test").revision == final.revision
    assert calls == original_calls


def test_owner_marker_clears_even_when_cleanup_receipt_cannot_be_saved(tmp_path, monkeypatch):
    runtime, _artifacts, plan, _calls, _refused, _unlink = _refusing_cleanup(tmp_path, monkeypatch)
    save = runtime.operation_store.save

    def failed_save(*args, **kwargs):
        if kwargs.get("command_id", "").startswith("media-cleanup-failed-"):
            raise OSError("receipt store unavailable")
        return save(*args, **kwargs)

    monkeypatch.setattr(runtime.operation_store, "save", failed_save)
    with pytest.raises(OSError, match="receipt store unavailable"):
        runtime.submit(plan, operation_id="receipt-failed", owner_id="user", idempotency_key="one")
    assert runtime._active == {}
    assert runtime.operation("receipt-failed").state == "indeterminate"
    assert runtime.operation("receipt-failed").jobs[0].cleanup_truth == "indeterminate"


@pytest.mark.parametrize("name", ["../outside.wav", ".media-output-../outside.wav", "outside.wav"])
def test_cleanup_recovery_refuses_non_owned_names(tmp_path, monkeypatch, name):
    runtime, _artifacts, plan, calls, _refused, real_unlink = _refusing_cleanup(tmp_path, monkeypatch)
    with pytest.raises(PermissionError):
        runtime.submit(plan, operation_id="bad-name", owner_id="user", idempotency_key="one")
    monkeypatch.setattr(Path, "unlink", real_unlink)
    stored = runtime.operation_store.load("bad-name")
    document = media._clone(stored.document)
    document["final_receipt"]["temporary_output_name"] = name
    runtime.operation_store.save("bad-name", document, expected_revision=stored.revision, command_id="tampered-name")
    with pytest.raises(media.FinishedMediaRuntimeError, match="name is invalid"):
        runtime.recover("bad-name")
    assert calls == ["probe"]
