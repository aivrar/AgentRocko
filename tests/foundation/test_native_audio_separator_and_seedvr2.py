"""Foundation tests for optional native python-audio-separator and SeedVR2 VME upscaling."""

from __future__ import annotations

import io
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceError,
)
from agent_rocko.comfy_seedvr2 import (
    SEEDVR2_REQUIRED_NODES,
    check_seedvr2_readiness,
    plan_seedvr2_upscale,
    seedvr2_workflow_nodes,
)
from agent_rocko.isolated_python_runtime import _MODULES as ISOLATED_MODULES
from agent_rocko.media_audio_stem_separation import StemSeparationRuntime
from agent_rocko.media_audio_stem_worker import _match_stem_name
from agent_rocko.product_artifacts import ProductArtifactStore


def _wav_bytes(frames: int = 800, sample_rate: int = 16_000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(sample_rate)
        stream.writeframes(struct.pack("<" + "h" * frames, *([0] * frames)))
    return buf.getvalue()


def _ctx(principal_id: str = "owner-test") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id="req-test-1",
        principal=ApplicationPrincipal(
            principal_id=principal_id,
            authenticated=True,
            scopes=frozenset({"media:audio", "comfy:invoke"}),
            transport="internal",
            remote=False,
        ),
    )


def test_audio_separator_isolated_module_registered():
    assert ISOLATED_MODULES["audio-separator"] == "audio_separator"


def test_stem_separation_optional_fail_closed_when_uninstalled(tmp_path: Path, monkeypatch):
    store = ProductArtifactStore(tmp_path / "artifacts")
    src = store.put_bytes(_wav_bytes(), media_type="audio/wav", producer="test")

    import importlib.util
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None if name == "audio_separator" else object())

    rt = StemSeparationRuntime(
        artifact_store=store,
        work_root=tmp_path / "work",
        state_root=tmp_path / "state",
    )
    avail = rt.availability()
    assert avail["optional"] is True
    assert avail["downloads_on_use"] is False
    assert avail["runtime_installed"] is False
    assert avail["available"] is False

    plan = rt.plan({"source_artifact_id": src.artifact_id, "model_id": "htdemucs_ft"})
    assert plan["ready"] is False
    codes = {b["code"] for b in plan["blockers"]}
    assert "media.audio.stem_runtime_unavailable" in codes
    assert "media.audio.stem_model_missing" in codes

    with pytest.raises(ApplicationServiceError) as exc:
        rt.separate(
            _ctx(),
            {
                "source_artifact_id": src.artifact_id,
                "model_id": "htdemucs_ft",
                "operation_id": "op-uninstalled",
                "idempotency_key": "idem-uninstalled",
            },
        )
    assert exc.value.code == "media.audio.stem_runtime_unavailable"
    assert exc.value.status == 503


def test_stem_separation_end_to_end_cas_lineage_and_idempotency(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    src = store.put_bytes(_wav_bytes(1600), media_type="audio/wav", producer="test")
    models_root = tmp_path / "models" / "audio_separator"
    (models_root / "bs_roformer_vocals").mkdir(parents=True)
    (models_root / "bs_roformer_vocals" / "model_bs_roformer_ep_317_sdr_12.9755.ckpt").write_bytes(b"weights")

    calls: list[dict] = []

    def fake_worker(spec: dict, scratch_dir: Path, timeout_s: float) -> dict:
        calls.append(spec)
        out_dir = Path(spec["output_dir"])
        out_dir.mkdir(parents=True, exist_ok=True)
        voc = out_dir / "track_(Vocals).wav"
        inst = out_dir / "track_(Instrumental).wav"
        voc.write_bytes(_wav_bytes(800))
        inst.write_bytes(_wav_bytes(900))
        return {"ok": True, "stems": {"vocals": str(voc), "instrumental": str(inst)}}

    rt = StemSeparationRuntime(
        artifact_store=store,
        work_root=tmp_path / "work",
        models_root=models_root,
        worker_runner=fake_worker,
    )
    assert rt.availability()["available"] is True

    payload = {
        "source_artifact_id": src.artifact_id,
        "model_id": "bs_roformer_vocals",
        "stems": ["vocals", "instrumental"],
        "output_format": "wav",
        "device": "cuda:0",
        "operation_id": "op-stem-1",
        "idempotency_key": "idem-stem-1",
    }
    first = rt.separate(_ctx(), payload)
    replay = rt.separate(_ctx(), payload)
    assert first == replay
    assert len(calls) == 1
    assert first["state"] == "completed"
    assert [s["stem"] for s in first["stems"]] == ["vocals", "instrumental"]
    for stem_entry in first["stems"]:
        art = store.verify(stem_entry["artifact"]["artifact_id"])
        assert art.parent_artifact_ids == (src.artifact_id,)
        assert "relative_path" not in stem_entry["artifact"]

    # Conflicting replay on same operation_id rejects cleanly with 409.
    with pytest.raises(ApplicationServiceError) as conflict:
        rt.separate(_ctx(), {**payload, "idempotency_key": "different-key"})
    assert conflict.value.status == 409

    # Worker stem filename matching helper handles UVR naming variants.
    assert _match_stem_name("song_(Vocals)_htdemucs.wav", ["vocals", "drums"]) == "vocals"
    assert _match_stem_name("song_no_vocals.wav", ["vocals", "instrumental"]) == "instrumental"


def test_seedvr2_vme_video_and_image_plans_and_fail_closed_readiness(tmp_path: Path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    vid = store.put_bytes(b"\x00\x00\x00\x18ftypmp42", media_type="video/mp4", producer="test")
    img = store.put_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16, media_type="image/png", producer="test")

    # 1. Fail-closed when ComfyUI instance is not running
    unready = plan_seedvr2_upscale(
        {"source_artifact_id": vid.artifact_id, "media_kind": "video", "model": "3b"},
        artifact_store=store,
        instance_available=False,
    )
    assert unready["ready"] is False
    assert unready["blockers"][0]["code"] == "comfy.seedvr2_instance_unavailable"
    assert unready["output_estimate"]["preserves_audio"] is True
    assert unready["output_estimate"]["preserves_fps"] is True
    assert seedvr2_workflow_nodes(unready["workflow"]) == tuple(sorted(SEEDVR2_REQUIRED_NODES))
    # Verify audio + fps pass-through from GetVideoComponents -> CreateVideo
    wf = unready["workflow"]
    assert wf["4"]["class_type"] == "GetVideoComponents"
    assert wf["6"]["class_type"] == "CreateVideo"
    assert wf["6"]["inputs"]["audio"] == ["4", 1]
    assert wf["6"]["inputs"]["fps"] == ["4", 2]

    # 2. Fail-closed when nodes present but local weights absent (prevents silent auto-download)
    no_weights = plan_seedvr2_upscale(
        {"source_artifact_id": vid.artifact_id, "media_kind": "video", "model": "7b", "target_short_edge": 2160, "batch_size": 9},
        artifact_store=store,
        available_nodes=SEEDVR2_REQUIRED_NODES,
        available_weights=(),
        instance_id="comfy-0",
        instance_available=True,
    )
    assert no_weights["ready"] is False
    assert no_weights["blockers"][0]["code"] == "comfy.seedvr2_weights_missing"

    # 3. Ready when both SeedVR2 nodes and local DiT+VAE weights are present
    ready = plan_seedvr2_upscale(
        {"source_artifact_id": img.artifact_id, "media_kind": "image", "model": "3b", "target_short_edge": 1440},
        artifact_store=store,
        available_nodes=SEEDVR2_REQUIRED_NODES,
        available_weights=("seedvr2_ema_3b_fp8_e4m3fn.safetensors", "ema_vae_fp16.safetensors"),
        instance_id="comfy-0",
        instance_available=True,
    )
    assert ready["ready"] is True
    assert ready["blockers"] == []
    assert ready["workflow"]["3"]["class_type"] == "LoadImage"
    assert ready["workflow"]["7"]["class_type"] == "SaveImage"

    # 4. Frame cap and 4n+1 batch_size validation
    with pytest.raises(ValueError, match="max_frames"):
        plan_seedvr2_upscale(
            {"source_artifact_id": vid.artifact_id, "media_kind": "video", "max_frames": 500},
            artifact_store=store,
        )
    with pytest.raises(ValueError, match="4n\\+1"):
        plan_seedvr2_upscale(
            {"source_artifact_id": vid.artifact_id, "media_kind": "video", "batch_size": 6},
            artifact_store=store,
        )


def test_comfy_workflows_seedvr2_plan_and_fail_closed_submit_guard(tmp_path: Path):
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict, ComfyWorkflowRuntime
    from agent_rocko.job_document_store import DurableJobDocumentStore

    store = ProductArtifactStore(tmp_path / "artifacts")
    vid = store.put_bytes(b"\x00\x00\x00\x18ftypmp42", media_type="video/mp4", producer="test")

    class _NoInstances:
        def instances(self):
            return ()

        def resolve(self, instance_id=None):
            raise ComfyWorkflowConflict("ComfyUI instance is not ready")

    runtime = ComfyWorkflowRuntime(
        DurableJobDocumentStore(tmp_path / "comfy-jobs.sqlite3"),
        store,
        _NoInstances(),
    )
    bindings = {b.capability_id: b for b in build_comfy_application_service_bindings(runtime)}
    workflows_handler = bindings["comfy.workflows"].handler

    planned = workflows_handler(
        _ctx(),
        {
            "action": "seedvr2_plan",
            "source_artifact_id": vid.artifact_id,
            "media_kind": "video",
            "model": "3b",
        },
    )
    assert planned["ready"] is False
    assert planned["blockers"][0]["code"] == "comfy.seedvr2_instance_unavailable"

    with pytest.raises(ApplicationServiceError) as exc:
        workflows_handler(
            _ctx(),
            {
                "action": "submit",
                "operation_id": "op-seedvr2-unready",
                "idempotency_key": "idem-seedvr2-unready",
                "workflow": planned["workflow"],
            },
        )
    assert exc.value.code == "comfy.seedvr2_not_ready"
    assert exc.value.status == 409


def test_media_audio_binding_exposes_optional_stem_capabilities(tmp_path: Path, monkeypatch):
    from agent_rocko.job_document_store import DurableJobDocumentStore
    from agent_rocko.media_audio_application_services import (
        MediaAudioRuntime,
        build_media_audio_application_service_binding,
    )

    store = ProductArtifactStore(tmp_path / "artifacts")
    src = store.put_bytes(_wav_bytes(), media_type="audio/wav", producer="test")
    import importlib.util
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: None if name == "audio_separator" else object(),
    )

    runtime = MediaAudioRuntime(store, DurableJobDocumentStore(tmp_path / "audio-jobs.sqlite3"))
    stem_rt = StemSeparationRuntime(
        artifact_store=store,
        work_root=tmp_path / "work",
        state_root=tmp_path / "state",
    )
    binding = build_media_audio_application_service_binding(runtime, stem_runtime=stem_rt)
    caps = binding.handler(_ctx(), {"action": "stem_capabilities"})
    assert caps["optional"] is True
    assert caps["package"] == "audio-separator"
    assert caps["downloads_on_use"] is False
    assert caps["available"] is False

    dry = binding.handler(
        _ctx(),
        {"action": "stem_dry_run", "source_artifact_id": src.artifact_id, "model_id": "htdemucs_ft"},
    )
    assert dry["plan"]["ready"] is False
    assert dry["executes"] is False
