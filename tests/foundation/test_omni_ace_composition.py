"""ACE workflow boundaries without model downloads or GPU inference."""
import ast
import base64
import math
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_rocko.omni_generic_generation import (
    prepare_generic_omni_invocation, prepare_audio_lab_ranked_request,
    generic_omni_public_schema, validate_generic_omni_schema_coverage, import_generic_omni_result,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from .test_omni_ace_ranked import system
from .test_omni_application_services import _context, _wav_bytes
from .test_omni_ace_advanced_controls import overrides


def loader_functions():
    path = Path("engines/omni/server/ace_step_loaders.py")
    names = {"_generate_common", "_merge_simple_sample", "infer_simple"}
    nodes = [node for node in ast.parse(path.read_text(encoding="utf-8")).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = {"math": math, "_AceStepState": object}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
    return namespace


def test_batch_is_sequential_seeded_bounded_and_stops_on_cancel():
    ns = loader_functions()
    state = SimpleNamespace(cancel_event=threading.Event(), model_sample_rate=48_000, model_pipe=object())
    calls = []
    def generate(state, req, **kwargs):
        calls.append(dict(req))
        return {"audio_base64": "wave", "seed": req.get("seed")}
    ns.update(_require_model_loaded=lambda _: None, _is_native_ace_handler=lambda _: True,
              _generate_v15_common=generate)
    result = ns["_generate_common"](state, {"batch_size": 3, "duration_s": 30, "seed": 2147483647}, mode="generate")
    assert [c["seed"] for c in calls] == [2147483647, 0, 1]
    assert all(c["batch_size"] == 1 for c in calls)
    assert len(result["audios"]) == 3 and "audio_base64" not in result
    calls.clear()
    with pytest.raises(ValueError, match="transport"):
        ns["_generate_common"](state, {"batch_size": 8, "duration_s": 60}, mode="generate")
    assert not calls
    def cancel_after_first(state, req, **kwargs):
        result = generate(state, req)
        state.cancel_event.set()
        return result
    ns["_generate_v15_common"] = cancel_after_first
    with pytest.raises(RuntimeError, match="Cancelled"):
        ns["_generate_common"](state, {"batch_size": 3, "duration_s": 30}, mode="generate")
    assert len(calls) == 1


def test_simple_mode_respects_overrides_and_cancellation_and_rejects_bad_plan():
    ns = loader_functions()
    state = SimpleNamespace(cancel_event=threading.Event(), model_sample_rate=48_000)
    plan = dict(caption="Model caption", lyrics="Model lyrics", bpm=90, duration_s=40,
                keyscale="C major", vocal_language="en", unrelated="ignore")
    calls = []
    ns.update(infer_create_sample=lambda *_: plan,
              infer_generate=lambda _, req: calls.append(req) or {"audio_base64": "wave"})
    result = ns["infer_simple"](state, {"query": "Jazz", "prompt": "User caption", "lyrics": "User lyrics", "duration_s": 60, "bpm": 100})
    assert calls[0]["prompt"] == "User caption" and calls[0]["lyrics"] == "User lyrics"
    assert calls[0]["duration_s"] == 60 and calls[0]["bpm"] == 100
    assert not {"query", "instrumental", "unrelated"} & calls[0].keys()
    assert result["sample"]["prompt"] == "User caption"
    ns["infer_simple"](state, {"query": "Jazz", "instrumental": True})
    assert calls[-1]["duration_s"] == 40 and calls[-1]["lyrics"] == "[Instrumental]"
    plan["duration_s"] = float("nan")
    with pytest.raises(ValueError, match="duration_s"):
        ns["infer_simple"](state, {"query": "Jazz"})
    assert len(calls) == 2
    def cancelled(*_):
        state.cancel_event.set()
        return plan
    ns["infer_create_sample"] = cancelled
    with pytest.raises(RuntimeError, match="after ACE planning"):
        ns["infer_simple"](state, {"query": "Jazz"})
    assert len(calls) == 2


def test_reference_finishing_and_transport_bounds_before_generation(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    audio = store.put_bytes(_wav_bytes(), media_type="audio/wav", producer="test")
    request = dict(prompt="Music", reference_audio_artifact_id=audio.artifact_id, reference_sample_rate=16000,
                   duration_s=20, batch_size=2, enable_normalization=False, normalization_db=0,
                   fade_in_s=0.5, fade_out_s=0, audio_codes="codes", timesteps=[1.0, 0.5, 0.0],
                   audio_cover_strength=0, cover_noise_strength=0.5, velocity_norm_threshold=1,
                   velocity_ema_factor=0.1)
    validate_generic_omni_schema_coverage()
    assert "query" in generic_omni_public_schema("ace_step", "simple")["required"]
    def prepare(values):
        return prepare_generic_omni_invocation(engine_id="ace_step", mode="generate", request=values,
                                              artifact_store=store, materialize_artifacts=True)
    prepared = prepare(request)
    assert prepared.input_artifact_ids == (audio.artifact_id,)
    assert base64.b64decode(prepared.worker_payload["reference_audio_base64"]) == _wav_bytes()
    assert "reference_audio_artifact_id" not in prepared.worker_payload
    assert prepared.worker_payload["enable_normalization"] is False
    effective = overrides()(SimpleNamespace(model_variant="ace-1.5", model_default_cfg=1, model_profile={}), prepared.worker_payload)
    assert effective["fade_in_duration"] == 0.5 and effective["fade_out_duration"] == 0
    assert effective["normalization_db"] == 0 and effective["enable_normalization"] is False
    assert effective["timesteps"] == [1.0, 0.5, 0.0] and effective["audio_codes"] == "codes"
    for changes in ({"duration_s": 121}, {"batch_size": 9}, {"timesteps": [1.0] * 65}, {"normalization_db": 1}):
        with pytest.raises(ValueError):
            prepare({**request, **changes})
    with pytest.raises(ValueError):
        prepare_audio_lab_ranked_request({**request, "score_worker_id": "omni.audio_lab.score"}, "ace_step")


def test_ranked_reference_is_private_and_retained_in_artifact_lineage(tmp_path):
    registry, manager, body = system(tmp_path)
    store = ProductArtifactStore(tmp_path / "artifacts")
    source = store.put_bytes(_wav_bytes(), media_type="audio/wav", producer="test")
    body["request"]["reference_audio_artifact_id"] = source.artifact_id
    result = registry.invoke("omni.generate", _context(), body)
    assert result.ok, result.error_message
    requests = [p for mode, p, _ in manager.calls if mode == "generate"]
    assert len(requests) == 3
    assert all(base64.b64decode(p["reference_audio_base64"]) == _wav_bytes() for p in requests)
    for candidate in result.result["candidates"]:
        assert store.verify(candidate["artifact"]["artifact_id"]).parent_artifact_ids == (source.artifact_id,)


def test_simple_durable_operation_replay_and_lost_response_recovery(tmp_path):
    registry, manager, body = system(tmp_path)
    body.update(mode="simple", request={"query": "Jazz"})
    original_invoke = manager.invoke
    def lose_response(worker_id, **kwargs):
        original_invoke(worker_id, **kwargs)
        raise RuntimeError("lost completed response")
    manager.invoke = lose_response
    failed = registry.invoke("omni.generate", _context(), body)
    assert failed.status == 503
    replay = registry.invoke("omni.generate", _context(), body)
    assert replay.status == 409 and manager.invoke_count == 1
    recovered = registry.invoke("omni.generate", _context(), {"action":"recover", "operation_id":body["operation_id"]})
    assert recovered.ok, recovered.error_message
    assert manager.invoke_count == 1


def test_batch_import_keeps_each_take_once(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    result = import_generic_omni_result(
        artifact_store=store, private_result={"batch_size": 2, "audios": [
            {"audio_base64": base64.b64encode(_wav_bytes(n)).decode(), "seed": n} for n in (160, 320)]},
        operation_id="batch-test", job_id="batch-job", engine_id="ace_step", worker_id="omni.ace_step.a",
        mode="generate", input_artifact_ids=(), created_at_ns=1)
    assert len(result["artifacts"]) == len(result["artifact_references"]) == len(result["output"]["audios"]) == 2
    assert "audio_artifact_id" not in result["output"]
