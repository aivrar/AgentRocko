"""Equal native output bytes preserve CAS provenance and current processing proof."""
import json
import shutil
import subprocess

import pytest

from agent_rocko.finished_media_contracts import FinishedMediaPlan
from .test_finished_media_contracts import _runtime


pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg tools are not installed",
)


def _videos(tmp_path, artifacts):
    sources = []
    for color in ("red", "blue"):
        path = tmp_path / (color + ".mkv")
        subprocess.run([
            shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"color=c={color}:s=32x32:r=2:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=1",
            "-c:v", "mpeg4", "-c:a", "pcm_s16le", "-threads", "1", str(path),
        ], check=True, timeout=15, capture_output=True)
        sources.append(artifacts.put_file(path, media_type="video/x-matroska", producer="fixture"))
    assert sources[0].artifact_id != sources[1].artifact_id
    return sources


def _extract(runtime, source, identity):
    plan = FinishedMediaPlan.from_dict({
        "schema_version": 1, "mode": "extract_audio",
        "input_artifact_id": source.artifact_id, "secondary_audio_artifact_id": None,
        "trim": {}, "video": {}, "audio": {},
        "output": {"container": "wav", "audio_codec": "pcm_s16le", "video_codec": None,
                   "sample_rate_hz": 16000, "channels": 1, "pixel_format": None},
        "execution": {"threads": 1, "timeout_seconds": 30,
                      "overwrite_audio_duration_policy": "shortest"},
    })
    return runtime.submit(plan, operation_id=identity, owner_id="user", idempotency_key=identity)


def test_identical_audio_from_distinct_videos_reuses_bytes_with_separate_current_receipts(tmp_path):
    runtime, artifacts, broker = _runtime(tmp_path)
    sources = _videos(tmp_path, artifacts)
    first = _extract(runtime, sources[0], "extract-first")
    assert first.state == "completed"
    output_id, receipt_id = first.jobs[0].output_artifact_ids
    original = artifacts.verify(output_id)
    first_receipt = json.loads(b"".join(artifacts.iter_range(receipt_id)))
    second = _extract(runtime, sources[1], "extract-second")
    assert second.state == "completed", second.as_dict()
    assert second.jobs[0].output_artifact_ids[0] == output_id
    assert artifacts.verify(output_id) == original
    assert original.parent_artifact_ids == (sources[0].artifact_id,)
    second_receipt_id = second.jobs[0].output_artifact_ids[1]
    assert second_receipt_id != receipt_id
    second_manifest = artifacts.verify(second_receipt_id)
    assert second_manifest.operation_id == "extract-second"
    assert second_manifest.parent_artifact_ids == (sources[1].artifact_id, output_id)
    second_receipt = json.loads(b"".join(artifacts.iter_range(second_receipt_id)))
    assert first_receipt["inputs"][0]["artifact_id"] == sources[0].artifact_id
    assert second_receipt["inputs"][0]["artifact_id"] == sources[1].artifact_id
    assert second_receipt["binary_content_reused"] is True
    assert {ref.owner_id for ref in artifacts.references(output_id)} == {"extract-first", "extract-second"}
    assert broker.snapshot()["active_count"] == 0
    assert runtime.submit(FinishedMediaPlan.from_dict(second_receipt["plan"]),
                          operation_id="extract-second", owner_id="user",
                          idempotency_key="extract-second").as_dict() == second.as_dict()


@pytest.mark.parametrize("damage", ["blob", "media_type"])
def test_duplicate_output_never_heals_corrupt_blob_or_reuses_incompatible_type(tmp_path, damage):
    runtime, artifacts, broker = _runtime(tmp_path)
    sources = _videos(tmp_path, artifacts)
    first = _extract(runtime, sources[0], "extract-first")
    assert first.state == "completed"
    output = artifacts.require(first.jobs[0].output_artifact_ids[0])
    if damage == "blob":
        path = artifacts.root / output.relative_path
        raw = path.read_bytes()
        path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
        damaged = path.read_bytes()
    else:
        # Isolated store corruption must not turn incompatible metadata into success.
        import sqlite3
        with sqlite3.connect(artifacts.database_path) as connection:
            row = connection.execute("SELECT manifest_json FROM product_artifacts WHERE artifact_id=?",
                                     (output.artifact_id,)).fetchone()
            manifest = json.loads(row[0])
            manifest["media_type"] = "application/octet-stream"
            connection.execute("UPDATE product_artifacts SET manifest_json=? WHERE artifact_id=?",
                               (json.dumps(manifest), output.artifact_id))
    second = _extract(runtime, sources[1], "extract-second")
    assert second.state == "failed"
    assert not second.jobs[0].output_artifact_ids
    assert broker.snapshot()["active_count"] == 0
    assert {ref.owner_id for ref in artifacts.references(output.artifact_id)} == {"extract-first"}
    if damage == "blob":
        assert path.read_bytes() == damaged
