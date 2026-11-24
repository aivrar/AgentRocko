"""Source215 (auditor 004117 §2.1): vision.describe reads this owner's own finished-media frames, nobody else's."""
import shutil
import subprocess

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.browser_control import build_browser_control_application_service_binding
from agent_rocko.finished_media_contracts import FinishedMediaPlan
from .test_browser_control import _context
from .test_browser_vision import _setup
from .test_finished_media_contracts import _runtime as _media_runtime
from .test_media_inspection import inspection

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg unavailable")


def own_frame(tmp_path, media, owner="alice", operation_id="frame-own"):
    """A real media-extract-frame job (FFmpeg) that the owner completed; returns (frame, receipt, source) ids."""
    video = tmp_path / (operation_id + ".mkv")
    subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pixel_format",
                    "rgb24", "-video_size", "32x32", "-framerate", "1", "-i", "pipe:0", "-c:v", "ffv1", "-threads", "1",
                    str(video)], input=bytes([255, 0, 0]) * 1024 + bytes([0, 255, 0]) * 1024,
                   capture_output=True, timeout=60, check=True)  # A first FFmpeg start can load cold from a busy disk.
    source = media.artifact_store.put_file(video, media_type="video/x-matroska", producer="frame-source-test")
    raw = inspection("extract_frame", source.artifact_id).as_dict()
    raw["trim"] = {"start_seconds": 1.0}
    done = media.submit(FinishedMediaPlan.from_dict(raw), operation_id=operation_id, owner_id=owner,
                        idempotency_key=operation_id)
    assert done.state == "completed", done.as_dict()
    frame, receipt = done.jobs[0].output_artifact_ids
    return frame, receipt, source.artifact_id


def test_only_the_owners_own_completed_frame_counts(tmp_path):
    media, artifacts, _broker = _media_runtime(tmp_path / "media")
    frame, receipt, source = own_frame(tmp_path, media)
    assert media.owned_completed_image("alice", frame)
    assert not media.owned_completed_image("bob", frame)  # Another owner's frame.
    assert not media.owned_completed_image("alice", receipt)  # The job's own receipt is not an image output.
    assert not media.owned_completed_image("alice", source)  # The source video was never this job's output.
    assert not media.owned_completed_image("alice", "sha256:" + "0" * 64)  # Unknown.
    loose = artifacts.put_bytes(b"".join(artifacts.iter_range(frame)) + b"\0", media_type="image/jpeg",
                                producer="agent-rocko-media-finish")  # Media-finish name, but no job.
    assert not media.owned_completed_image("alice", loose.artifact_id)
    named = artifacts.put_bytes(b"".join(artifacts.iter_range(frame)) + b"named", media_type="image/jpeg",
                                producer="agent-rocko-media-finish", operation_id="frame-own", job_id="media:frame-own")
    assert not media.owned_completed_image("alice", named.artifact_id)  # Names alice's job, but is not its output.


def test_describe_reads_my_frame_refuses_bobs_request_and_loose_images(tmp_path):
    runtime, _handle, _locate, capture, clicked, calls, replies, fleet = _setup(tmp_path)
    try:
        media, _artifacts, _broker = _media_runtime(tmp_path / "media", artifacts=runtime.artifact_store)
        handle = build_browser_control_application_service_binding(
            runtime, model_fleet=fleet, finished_media=media).handler
        frame, _receipt, _source = own_frame(tmp_path, media)
        replies.append("A green square.")
        payload = {"action": "vision.describe", "route_ref": "local.vision", "prompt": "Describe it",
                   "artifact_id": frame}
        result = handle(_context(), payload)
        assert result["artifact_id"] == frame and result["content"] == "A green square." and not clicked
        assert calls[-1].messages[-1].image_artifact_ids == (frame,)
        with pytest.raises(ApplicationServiceError, match="media-extract-frame"):
            handle(_context("bob"), payload)  # Same id, other owner: refused before any model call.
        loose = runtime.artifact_store.put_bytes(capture["png"], media_type="image/png", producer="rendered-frame-test")
        with pytest.raises(ApplicationServiceError, match="unavailable"):
            handle(_context(), {**payload, "artifact_id": loose.artifact_id})
        assert len(calls) == 1
        without = build_browser_control_application_service_binding(runtime, model_fleet=fleet).handler
        with pytest.raises(ApplicationServiceError, match="unavailable"):
            without(_context(), payload)  # No finished-media runtime wired: the captured-image rule alone.
    finally:
        runtime.stop_all()
