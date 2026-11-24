from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest


SERVER_ROOT = Path("engines/tts_server/server").resolve()
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

import reference_artifacts as reference_artifacts_module  # noqa: E402
import job_manager as job_manager_module  # noqa: E402
from reference_audio import (  # noqa: E402
    VibeVoiceReferenceError,
    prepare_vibevoice_reference_audio,
)
from job_manager import JobManager  # noqa: E402
from reference_artifacts import (  # noqa: E402
    OrderedReferenceUpload,
    PreparedReferenceCache,
    ReferenceArtifactError,
    ReferenceVerificationCache,
    resolve_job_reference_artifacts,
    stage_ordered_reference_artifacts,
)


def _wav_bytes(sample_count: int) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16_000)
        stream.writeframes(b"\x00\x00" * sample_count)
    return output.getvalue()


def _upload(content: bytes) -> OrderedReferenceUpload:
    digest = hashlib.sha256(content).hexdigest()
    return OrderedReferenceUpload(
        artifact_id=f"sha256:{digest}",
        filename=f"artifact-{digest[:24]}.wav",
        media_type="audio/wav",
        size_bytes=len(content),
        stream=io.BytesIO(content),
    )


def test_ordered_duplicates_stage_and_revalidate_inside_exact_job(
    tmp_path: Path,
) -> None:
    jobs_root = tmp_path / "jobs"
    jobs_root.mkdir()
    job_dir = jobs_root / "temp_vibevoice_ordered"
    first = _wav_bytes(40)
    second = _wav_bytes(80)
    descriptors = stage_ordered_reference_artifacts(
        job_dir,
        jobs_root,
        (_upload(second), _upload(first), _upload(second)),
    )
    (job_dir / "job.json").write_text(
        json.dumps({"job_id": "job-ordered"}), encoding="utf-8"
    )

    paths = resolve_job_reference_artifacts(
        job_dir,
        descriptors,
        jobs_root=jobs_root,
        expected_job_id="job-ordered",
    )

    assert [row["slot"] for row in descriptors] == [1, 2, 3]
    assert descriptors[0]["artifact_id"] == descriptors[2]["artifact_id"]
    assert [path.read_bytes() for path in paths] == [second, first, second]
    assert all(path.parent.name == "references" for path in paths)


def test_staging_failure_removes_only_the_uncommitted_job(tmp_path: Path) -> None:
    jobs_root = tmp_path / "jobs"
    jobs_root.mkdir()
    job_dir = jobs_root / "temp_vibevoice_invalid"
    content = _wav_bytes(20)
    invalid = OrderedReferenceUpload(
        artifact_id=f"sha256:{'0' * 64}",
        filename=f"artifact-{'0' * 24}.wav",
        media_type="audio/wav",
        size_bytes=len(content),
        stream=io.BytesIO(content),
    )

    with pytest.raises(ReferenceArtifactError, match="immutable manifest"):
        stage_ordered_reference_artifacts(job_dir, jobs_root, (invalid,))

    assert not job_dir.exists()
    assert jobs_root.is_dir()


def test_revalidation_rejects_content_change_and_job_escape(tmp_path: Path) -> None:
    jobs_root = tmp_path / "jobs"
    jobs_root.mkdir()
    job_dir = jobs_root / "temp_vibevoice_integrity"
    descriptors = stage_ordered_reference_artifacts(
        job_dir, jobs_root, (_upload(_wav_bytes(20)),)
    )
    (job_dir / "job.json").write_text(
        json.dumps({"job_id": "job-integrity"}), encoding="utf-8"
    )
    target = next((job_dir / "references").iterdir())
    content = target.read_bytes()
    target.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))

    with pytest.raises(ReferenceArtifactError, match="digest changed"):
        resolve_job_reference_artifacts(
            job_dir,
            descriptors,
            jobs_root=jobs_root,
            expected_job_id="job-integrity",
        )
    with pytest.raises(ReferenceArtifactError, match="outside"):
        stage_ordered_reference_artifacts(
            tmp_path / "temp_outside", jobs_root, (_upload(_wav_bytes(10)),)
        )


def test_revalidation_bounds_the_private_job_manifest_read(tmp_path: Path) -> None:
    jobs_root = tmp_path / "jobs"
    jobs_root.mkdir()
    job_dir = jobs_root / "temp_vibevoice_manifest_bound"
    descriptors = stage_ordered_reference_artifacts(
        job_dir, jobs_root, (_upload(_wav_bytes(20)),)
    )
    (job_dir / "job.json").write_bytes(
        b"x" * (reference_artifacts_module.MAX_REFERENCE_JOB_MANIFEST_BYTES + 1)
    )

    with pytest.raises(ReferenceArtifactError, match="exceeds its byte limit"):
        resolve_job_reference_artifacts(
            job_dir,
            descriptors,
            jobs_root=jobs_root,
            expected_job_id="job-bounded",
        )


def test_job_manager_persists_descriptors_not_live_reference_paths(
    tmp_path: Path,
) -> None:
    manager = JobManager(tmp_path / "jobs")
    job_dir = manager.jobs_dir / "temp_vibevoice_job"
    descriptors = stage_ordered_reference_artifacts(
        job_dir, manager.jobs_dir, (_upload(_wav_bytes(20)),)
    )
    live = {
        "text": "Speaker 1: hello",
        "reference_artifacts": list(descriptors),
        "_reference_job_dir": str(job_dir),
        "_reference_job_id": "not-persisted",
    }
    durable = {
        "text": "Speaker 1: hello",
        "reference_artifacts": list(descriptors),
    }
    job = manager.create_job(
        "vibevoice",
        "Speaker 1: hello",
        ["Speaker 1: hello"],
        live,
        job_dir=job_dir,
        persisted_params=durable,
    )
    stored = manager.get_job(job["job_id"])

    assert stored is not None
    assert stored["parameters"] == durable
    serialized = json.dumps(stored["parameters"])
    assert "_reference_job_dir" not in serialized
    assert "_reference_job_id" not in serialized
    assert str(tmp_path) not in serialized

    with pytest.raises(ValueError, match="cannot persist"):
        rejected_dir = manager.jobs_dir / "temp_vibevoice_rejected"
        manager.create_job(
            "vibevoice",
            "hello",
            ["hello"],
            live,
            job_dir=rejected_dir,
            persisted_params=live,
        )
    assert not rejected_dir.exists()


def test_startup_orphan_cleanup_is_bounded_and_keeps_committed_jobs(
    tmp_path: Path,
) -> None:
    manager = JobManager(tmp_path / "jobs")
    orphan = manager.jobs_dir / "temp_orphan"
    orphan.mkdir()
    (orphan / "references").mkdir()
    committed = manager.jobs_dir / "temp_committed"
    committed.mkdir()
    (committed / "job.json").write_text(
        json.dumps({"job_id": "committed-job"}), encoding="utf-8"
    )

    assert manager.cleanup_orphan_job_directories(limit=1) == 1
    assert not orphan.exists()
    assert committed.is_dir()


def test_gateway_and_worker_keep_guard_staging_and_revalidation_order() -> None:
    gateway = (SERVER_ROOT / "tts_api_server.py").read_text(encoding="utf-8")
    worker = (SERVER_ROOT / "tts_worker.py").read_text(encoding="utf-8")
    middleware = gateway.index("async def require_api_token")
    preparse_guard = gateway.index(
        'request.url.path == "/api/tts/vibevoice/artifacts/submit"', middleware
    )
    call_next = gateway.index("return await call_next(request)", middleware)
    route = gateway.index("async def tts_vibevoice_artifact_submit")
    guard = gateway.index('_require_runtime_content_http("vibevoice")', route)
    read = gateway.index("upload.file.seek(0)", route)
    handler = gateway.index("async def _handle_pipeline_request", route)
    stage = gateway.index("stage_ordered_reference_artifacts", handler)
    create = gateway.index("job_manager.create_job", handler)
    assert middleware < preparse_guard < call_next < route
    assert route < guard < read < handler < stage < create
    infer = worker.index("def _infer_vibevoice")
    resolve = worker.index("_vibevoice_reference_cache.resolve", infer)
    trim = worker.index("_trim_ref_audio_path", infer)
    assert infer < resolve < trim
    assert "jobs_root=JOBS_DIR" in worker[resolve:trim]
    assert "max_seconds=15.0" in worker[resolve:trim + 1000]
    assert "_vibevoice_reference_cache.clear()" in worker
    assert "_vibevoice_prepared_reference_cache.clear()" in worker


def test_recovery_preflight_and_worker_reference_errors_fail_closed() -> None:
    gateway = (SERVER_ROOT / "tts_api_server.py").read_text(encoding="utf-8")
    worker = (SERVER_ROOT / "tts_worker.py").read_text(encoding="utf-8")
    recovery = gateway.index("def _run_pipeline_recovery")
    delegated = gateway.index("def _infer_via_worker", recovery)
    recovery_source = gateway[recovery:delegated]
    fail = recovery_source.index(
        'job_manager.fail_job(job_id, "Recovery preflight failed")'
    )
    unregister = recovery_source.index("active.discard(job_id)", fail)
    pipeline = recovery_source.index("_run_pipeline(", unregister)
    assert fail < unregister < pipeline
    assert 'raise RuntimeError("TTS recovery preflight failed")' in recovery_source

    worker_error = worker.index("except VibeVoiceReferenceError as exc:")
    generic_error = worker.index("except Exception as e:", worker_error)
    error_source = worker[worker_error:generic_error]
    assert '"code": "vibevoice_reference_invalid"' in error_source
    assert "detail=str(exc)" not in error_source
    assert "detail=str(e)" not in error_source

    private_map = gateway.index(
        'detail.get("code") == "vibevoice_reference_invalid"'
    )
    assert "VibeVoice reference audio is invalid" in gateway[
        private_map : private_map + 400
    ]


def test_worker_local_verification_cache_hashes_once_and_rechecks_changed_stat(
    tmp_path: Path, monkeypatch
) -> None:
    jobs_root = tmp_path / "jobs"
    jobs_root.mkdir()
    job_dir = jobs_root / "temp_vibevoice_cache"
    original = _wav_bytes(120)
    descriptors = stage_ordered_reference_artifacts(
        job_dir, jobs_root, (_upload(original),)
    )
    (job_dir / "job.json").write_text(
        json.dumps({"job_id": "job-cache"}), encoding="utf-8"
    )
    target = next((job_dir / "references").iterdir())
    real_hash = reference_artifacts_module._hash_reference_file
    hash_count = 0

    def counted_hash(path: Path):
        nonlocal hash_count
        hash_count += 1
        return real_hash(path)

    monkeypatch.setattr(
        reference_artifacts_module, "_hash_reference_file", counted_hash
    )
    cache = ReferenceVerificationCache(maximum_entries=2)

    first = cache.resolve(
        job_dir,
        descriptors,
        jobs_root=jobs_root,
        expected_job_id="job-cache",
    )
    second = cache.resolve(
        job_dir,
        descriptors,
        jobs_root=jobs_root,
        expected_job_id="job-cache",
    )
    assert first == second == (target.resolve(),)
    assert hash_count == 1

    tampered = bytearray(original)
    tampered[-1] ^= 1
    prior_mtime = target.stat().st_mtime_ns
    target.write_bytes(tampered)
    os.utime(target, ns=(prior_mtime + 1_000_000_000, prior_mtime + 1_000_000_000))
    with pytest.raises(ReferenceArtifactError, match="digest changed"):
        cache.resolve(
            job_dir,
            descriptors,
            jobs_root=jobs_root,
            expected_job_id="job-cache",
        )
    assert hash_count == 2

    target.write_bytes(original)
    restored_mtime = target.stat().st_mtime_ns + 1_000_000_000
    os.utime(target, ns=(restored_mtime, restored_mtime))
    restarted_cache = ReferenceVerificationCache(maximum_entries=2)
    assert restarted_cache.resolve(
        job_dir,
        descriptors,
        jobs_root=jobs_root,
        expected_job_id="job-cache",
    ) == (target.resolve(),)
    assert hash_count == 3


def test_reference_audio_metadata_avoids_short_decode_and_bounds_long_read(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source.wav"
    source.write_bytes(b"safe-source")
    destination = tmp_path / "prepared.wav"

    class ForbiddenSoundFile:
        def __init__(self, *_args, **_kwargs):
            raise AssertionError("short reference must not be decoded during preparation")

    short_module = SimpleNamespace(
        info=lambda _path: SimpleNamespace(
            samplerate=16_000, channels=1, frames=8_000
        ),
        SoundFile=ForbiddenSoundFile,
        write=lambda *_args, **_kwargs: pytest.fail("short reference was rewritten"),
    )
    monkeypatch.setitem(sys.modules, "soundfile", short_module)
    prepared, was_trimmed = prepare_vibevoice_reference_audio(
        source, destination, max_seconds=15.0
    )
    assert prepared == source.resolve()
    assert was_trimmed is False
    assert not destination.exists()

    reads: list[int] = []

    class BoundedSoundFile:
        samplerate = 16_000
        channels = 1
        frames = 16_000 * 20

        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, *, frames, dtype, always_2d):
            assert dtype == "float32"
            assert always_2d is True
            reads.append(frames)
            return [0.0] * frames

    def write_prepared(path, data, sample_rate, **options):
        assert len(data) == 16_000 * 15
        assert sample_rate == 16_000
        assert options == {"format": "WAV", "subtype": "PCM_16"}
        Path(path).write_bytes(b"prepared")

    long_module = SimpleNamespace(
        info=lambda _path: SimpleNamespace(
            samplerate=16_000, channels=1, frames=16_000 * 20
        ),
        SoundFile=BoundedSoundFile,
        write=write_prepared,
    )
    monkeypatch.setitem(sys.modules, "soundfile", long_module)
    prepared, was_trimmed = prepare_vibevoice_reference_audio(
        source, destination, max_seconds=15.0
    )
    assert was_trimmed is True
    assert prepared == destination.resolve()
    assert reads == [16_000 * 15]


def test_reference_audio_rejects_metadata_bounds_without_exposing_path(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "private-secret-reference.wav"
    source.write_bytes(b"safe-source")
    monkeypatch.setitem(
        sys.modules,
        "soundfile",
        SimpleNamespace(
            info=lambda _path: SimpleNamespace(
                samplerate=384_000, channels=1, frames=1
            )
        ),
    )

    with pytest.raises(VibeVoiceReferenceError) as captured:
        prepare_vibevoice_reference_audio(
            source, tmp_path / "prepared.wav", max_seconds=15.0
        )

    assert "private-secret-reference" not in str(captured.value)
    assert str(tmp_path) not in str(captured.value)


def test_prepared_reference_cache_reuses_invalidates_and_rolls_back_batch(
    tmp_path: Path
) -> None:
    jobs_root = tmp_path / "jobs"
    jobs_root.mkdir()
    job_dir = jobs_root / "temp_vibevoice_prepared"
    descriptors = stage_ordered_reference_artifacts(
        job_dir,
        jobs_root,
        (_upload(_wav_bytes(20)), _upload(_wav_bytes(40))),
    )
    (job_dir / "job.json").write_text(
        json.dumps({"job_id": "job-prepared"}), encoding="utf-8"
    )
    sources = resolve_job_reference_artifacts(
        job_dir,
        descriptors,
        jobs_root=jobs_root,
        expected_job_id="job-prepared",
    )
    calls: list[str] = []

    def prepare_one(source: Path, destination: Path, *, max_seconds: float):
        assert max_seconds == 15.0
        calls.append(source.name)
        destination.write_bytes(b"prepared-" + source.read_bytes()[:16])
        return destination, True

    cache = PreparedReferenceCache(maximum_entries=4)
    first = cache.prepare(
        job_dir,
        sources,
        jobs_root=jobs_root,
        expected_job_id="job-prepared",
        max_seconds=15.0,
        prepare_one=prepare_one,
    )
    second = cache.prepare(
        job_dir,
        sources,
        jobs_root=jobs_root,
        expected_job_id="job-prepared",
        max_seconds=15.0,
        prepare_one=prepare_one,
    )
    assert first == second
    assert len(calls) == 2

    prior = sources[0].stat().st_mtime_ns
    os.utime(sources[0], ns=(prior + 1_000_000_000, prior + 1_000_000_000))
    refreshed = cache.prepare(
        job_dir,
        sources,
        jobs_root=jobs_root,
        expected_job_id="job-prepared",
        max_seconds=15.0,
        prepare_one=prepare_one,
    )
    assert len(calls) == 3
    assert all(path.is_file() for path in refreshed)

    cache.clear()
    assert all(not path.exists() for path in refreshed)

    rollback_cache = PreparedReferenceCache(maximum_entries=4)
    attempt = 0

    def fail_second(source: Path, destination: Path, *, max_seconds: float):
        nonlocal attempt
        attempt += 1
        destination.write_bytes(source.read_bytes()[:8])
        if attempt == 2:
            raise RuntimeError("forced second-slot failure")
        return destination, True

    with pytest.raises(RuntimeError, match="second-slot"):
        rollback_cache.prepare(
            job_dir,
            sources,
            jobs_root=jobs_root,
            expected_job_id="job-prepared",
            max_seconds=15.0,
            prepare_one=fail_second,
        )
    prepared_root = job_dir / ".prepared-references"
    assert not list(prepared_root.rglob("*.wav"))

    def return_wrong_prepared_path(
        source: Path, destination: Path, *, max_seconds: float
    ):
        assert max_seconds == 15.0
        destination.write_bytes(b"uncommitted-prepared-audio")
        wrong = destination.parent / "wrong.wav"
        wrong.write_bytes(b"unrelated")
        return wrong, True

    with pytest.raises(ReferenceArtifactError, match="identity is inconsistent"):
        rollback_cache.prepare(
            job_dir,
            sources[:1],
            jobs_root=jobs_root,
            expected_job_id="job-prepared",
            max_seconds=15.0,
            prepare_one=return_wrong_prepared_path,
        )
    assert not list(prepared_root.rglob("prepared-*.wav"))


def test_job_deletion_failure_keeps_directory_index_and_cleanup_count(
    tmp_path: Path, monkeypatch
) -> None:
    manager = JobManager(tmp_path / "jobs")
    job = manager.create_job(
        "vibevoice",
        "Speaker 1: hello",
        ["Speaker 1: hello"],
        {},
        job_dir=manager.jobs_dir / "temp_delete_failure",
    )
    job_id = job["job_id"]
    job_dir = manager.get_job_dir(job_id)
    assert job_dir is not None

    def fail_remove(_path):
        raise OSError("forced removal failure")

    monkeypatch.setattr(job_manager_module.shutil, "rmtree", fail_remove)
    assert manager.delete_job(job_id, force=True) is False
    assert job_dir.is_dir()
    assert manager.get_job(job_id) is not None

    old = time.time() - 80 * 60 * 60
    os.utime(job_dir, (old, old))
    # Garbage collection never removes a running job's work (donor F013).
    monkeypatch.setattr(
        job_manager_module.shutil, "rmtree", lambda _path: pytest.fail("running job collected")
    )
    assert manager.cleanup_old_jobs(max_age_hours=72) == 0
    # Failure does not abandon recovery; only explicit deletion may remove it.
    manager.fail_job(job_id, "Interrupted before completion")
    os.utime(job_dir, (old, old))
    partial_called = False

    def partial_remove(path):
        nonlocal partial_called
        partial_called = True
        (Path(path) / "job.json").unlink()
        raise OSError("forced partial removal failure")

    monkeypatch.setattr(job_manager_module.shutil, "rmtree", partial_remove)
    assert manager.cleanup_old_jobs(max_age_hours=72) == 0
    assert partial_called is False
    assert manager.delete_job(job_id) is False
    assert partial_called is True
    assert job_dir.is_dir()
    assert job_id in manager._job_index


def test_job_store_root_is_never_a_deletable_job_directory(tmp_path: Path) -> None:
    manager = JobManager(tmp_path / "jobs")

    assert manager._validate_job_dir(manager.jobs_dir) is None
    assert manager._remove_job_directory(manager.jobs_dir) is False
    assert manager.jobs_dir.is_dir()
