import io
import json
import math
import shutil
import subprocess
import wave
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.finished_media_contracts import FinishedMediaPlan, compile_finished_media_arguments
from agent_rocko.media_inspection import read_loudness_summary
from .test_finished_media_contracts import _plan, _runtime

ROOT = Path(__file__).resolve().parents[2]


def inspection(mode, identity="sha256:" + "a" * 64):
    value = _plan(identity).as_dict()
    value.update(mode=mode, trim={}, audio={}, video={"width": 128} if mode == "extract_frame" else {},
                 output={"container": "jpg" if mode == "extract_frame" else "json", "audio_codec": None,
                         "video_codec": "mjpeg" if mode == "extract_frame" else None})
    return FinishedMediaPlan.from_dict(value)


def test_inspections_reject_transforms_and_compile_only_typed_stream_time_and_size():
    schema = json.loads((ROOT / "contracts/product/finished-media-plan.schema.json").read_text(encoding="utf-8"))
    for mode in ("extract_frame", "measure_loudness"):
        plan = inspection(mode)
        Draft202012Validator(schema).validate(plan.as_dict())
        raw = plan.as_dict(); raw["audio"]["gain_db"] = -1
        with pytest.raises(ValueError): FinishedMediaPlan.from_dict(raw)
        raw = plan.as_dict(); raw["mode"] = "video_finish"
        with pytest.raises(ValueError): FinishedMediaPlan.from_dict(raw)
    frame = inspection("extract_frame").as_dict(); frame["trim"] = {"start_seconds": 3}
    argv = compile_finished_media_arguments(FinishedMediaPlan.from_dict(frame), ffmpeg_executable="ffmpeg",
        input_path="managed-input", output_path="managed.jpg", input_duration_seconds=4, input_has_audio=True, input_has_video=True)
    assert argv[argv.index("-ss") + 1] == "3.0" and argv[argv.index("-frames:v") + 1] == "1"
    assert "4096:force_original_aspect_ratio=decrease" in argv[argv.index("-vf") + 1]
    frame["trim"]["start_seconds"] = 4
    with pytest.raises(ValueError, match="before the end"):
        compile_finished_media_arguments(FinishedMediaPlan.from_dict(frame), ffmpeg_executable="ffmpeg", input_path="managed-input",
            output_path="managed.jpg", input_duration_seconds=4, input_has_audio=True, input_has_video=True)


def test_loudness_summary_is_bounded_handles_silence_and_rejects_missing_metrics(tmp_path):
    log = tmp_path / "log.txt"
    log.write_text("Summary:\n I: -70.0 LUFS\n LRA: 0.0 LU\n LRA low: 0.0 LUFS\n LRA high: 0.0 LUFS\n Peak: -inf dBFS\n", encoding="utf-8")
    result = read_loudness_summary(log)
    assert result["true_peak_dbtp"] is None and result["clipping"] is None and not result["measurable_peak"]
    log.write_text("Summary:\n I: -18 LUFS\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing"): read_loudness_summary(log)
    log.write_bytes(b"x" * (1024 * 1024 + 1))
    with pytest.raises(ValueError, match="bounded"): read_loudness_summary(log)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg unavailable")
def test_real_loudness_measures_the_selected_interval_without_altering_source_and_replays(tmp_path):
    runtime, artifacts, broker = _runtime(tmp_path)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(48000)
        samples = bytearray()
        for i in range(4 * 48000):
            peak = 16000 if i < 2 * 48000 else 1600
            samples.extend(int(peak * math.sin(2 * math.pi * 1000 * i / 48000)).to_bytes(2, "little", signed=True))
        output.writeframes(samples)
    source = artifacts.put_bytes(buffer.getvalue(), media_type="audio/wav", producer="inspection-test")
    raw = inspection("measure_loudness", source.artifact_id).as_dict(); raw["trim"] = {"start_seconds": 2, "duration_seconds": 2}
    plan = FinishedMediaPlan.from_dict(raw)
    done = runtime.submit(plan, operation_id="inspect-audio", owner_id="test", idempotency_key="audio")
    assert done.state == "completed", done.as_dict()
    output_id, receipt_id = done.jobs[0].output_artifact_ids
    report = json.loads(b"".join(artifacts.iter_range(output_id)))
    assert report["true_peak_dbtp"] == pytest.approx(20 * math.log10(1600 / 32768), abs=.2)
    assert report["integrated_lufs"] < -25 and report["trim"] == plan.as_dict()["trim"]
    assert report["measured_duration_seconds"] == 2 and report["source_duration_seconds"] == 4
    assert done.final_receipt["measurement"] == report
    receipt = json.loads(b"".join(artifacts.iter_range(receipt_id)))
    assert receipt["output_probe"] is None and receipt["validation"]["technical_validation"] == "ebur128_summary_verified"
    assert receipt["output"]["parent_artifact_ids"] == [source.artifact_id]
    assert artifacts.verify(source.artifact_id).sha256 == source.sha256
    assert broker.snapshot()["active_count"] == 0
    def no_work(*_args, **_kwargs): raise AssertionError("replay must not execute")
    runtime.process_runner.run = no_work
    assert runtime.submit(plan, operation_id="inspect-audio", owner_id="test", idempotency_key="audio").as_dict() == done.as_dict()


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg unavailable")
def test_real_jpeg_extracts_selected_frame_and_preserves_source_lineage(tmp_path):
    from PIL import Image
    video = tmp_path / "source.mkv"
    subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pixel_format", "rgb24",
                    "-video_size", "32x32", "-framerate", "1", "-i", "pipe:0", "-c:v", "ffv1", "-threads", "1", str(video)],
                   input=bytes([255, 0, 0]) * 1024 + bytes([0, 255, 0]) * 1024, capture_output=True, timeout=10, check=True)
    runtime, artifacts, broker = _runtime(tmp_path / "runtime")
    source = artifacts.put_file(video, media_type="video/x-matroska", producer="inspection-test")
    raw = inspection("extract_frame", source.artifact_id).as_dict(); raw["trim"] = {"start_seconds": 1.0}
    done = runtime.submit(FinishedMediaPlan.from_dict(raw), operation_id="inspect-frame", owner_id="test", idempotency_key="frame")
    assert done.state == "completed", done.as_dict()
    image_id = done.jobs[0].output_artifact_ids[0]
    manifest = artifacts.verify(image_id)
    assert manifest.media_type == "image/jpeg" and manifest.parent_artifact_ids == (source.artifact_id,)
    with Image.open(io.BytesIO(b"".join(artifacts.iter_range(image_id)))) as image:
        assert image.size == (128, 128)
        red, green, blue = image.convert("RGB").getpixel((64, 64))
        assert green > 245 and red < 10 and blue < 10
    assert broker.snapshot()["active_count"] == 0 and artifacts.verify(source.artifact_id).sha256 == source.sha256
