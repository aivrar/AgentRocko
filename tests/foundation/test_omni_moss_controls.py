"""Typed MOSS requests and real pitch-preserving WAV speed conversion."""
import ast
import base64
import io
import math
import os
import shutil
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

import pytest

from agent_rocko.omni_generic_generation import generic_omni_public_schema, prepare_generic_omni_invocation
from agent_rocko.product_artifacts import ProductArtifactStore


def prepare(tmp_path, engine, request):
    return prepare_generic_omni_invocation(engine_id=engine, mode="sound_effect" if engine == "moss_sfx" else "speech",
        request=request, artifact_store=ProductArtifactStore(tmp_path / "artifacts"), materialize_artifacts=False)


def test_moss_controls_reach_worker_and_reject_unknown_or_out_of_range(tmp_path):
    controls = dict(language="Spanish", seed=-1, max_new_frames=2048, temperature=1.7, top_p=0.8,
                    top_k=0, repetition_penalty=1, codec_chunk_frames=0)
    result = prepare(tmp_path, "moss_tts", {"text":"Hola", "speed":0.5, "model_params":controls})
    assert result.worker_payload["model_params"] == controls
    for engine, controls in (("moss_tts", {"temperature":3.1}), ("moss_tts", {"max_new_frames":7501}),
                             ("moss_tts", {"max_new_frames":True}), ("moss_tts", {"unwired":1}),
                             ("moss_sfx", {"cfg_scale":21}), ("moss_sfx", {"sigma_shift":-1}),
                             ("moss_sfx", {"seconds":5,"duration_s":5})):
        with pytest.raises((ValueError,TypeError)):
            prepare(tmp_path, engine, {"text":"sound", "model_params":controls})
    result = prepare(tmp_path, "moss_sfx", {"text":"rain", "model_params":{"seconds":0.1,"steps":1,"cfg_scale":0,"sigma_shift":0}})
    assert result.worker_payload["model_params"]["sigma_shift"] == 0
    schema = generic_omni_public_schema("moss_tts","speech")
    assert schema["properties"]["model_params"]["additionalProperties"] is False
    assert schema["properties"]["model_params"]["properties"]["temperature"]["maximum"] == 3
    with pytest.raises(ValueError):
        prepare(tmp_path,"minicpm_o",{"text":"speech","speed":2})
    with pytest.raises(ValueError):
        prepare(tmp_path,"moss_tts",{"text":"speech","response_format":"mp3"})


def retimer(tmp_path):
    path = Path("engines/omni/server/moss_tts_loaders.py")
    node = next(n for n in ast.parse(path.read_text(encoding="utf-8")).body if isinstance(n,ast.FunctionDef) and n.name == "_retime_moss_wav")
    namespace = dict(math=math,base64=base64,io=io,wave=wave,os=os,Path=Path,shutil=shutil,
                     tempfile=tempfile,subprocess=subprocess,OUTPUT_DIR=tmp_path)
    exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),"exec"),namespace)
    return namespace["_retime_moss_wav"]


def tone():
    output = io.BytesIO()
    with wave.open(output,"wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"".join(struct.pack("<h",int(8000*math.sin(2*math.pi*440*i/16000))) for i in range(32000)))
    return base64.b64encode(output.getvalue()).decode("ascii")


@pytest.mark.parametrize("speed",[0.25,0.5,2.0,4.0])
def test_real_ffmpeg_speed_preserves_rate_and_expected_duration(tmp_path,speed):
    if not shutil.which("ffmpeg"):
        pytest.skip("FFmpeg is not installed on this test host")
    converted = retimer(tmp_path)(tone(),speed)
    with wave.open(io.BytesIO(base64.b64decode(converted)),"rb") as wav:
        assert wav.getframerate() == 16000
        assert wav.getnframes()/wav.getframerate() == pytest.approx(2/speed,rel=0.1)
    assert not list((tmp_path / "omni/moss_speed_scratch").iterdir())


def test_retime_normal_speed_is_noop_and_timeout_cleans_owned_scratch(tmp_path,monkeypatch):
    original = tone()
    def fail(*args,**kwargs):
        raise subprocess.TimeoutExpired("ffmpeg",120)
    monkeypatch.setattr(subprocess,"run",fail)
    monkeypatch.setattr(shutil,"which",lambda _name:"/usr/bin/ffmpeg")
    transform = retimer(tmp_path)
    assert transform(original,1) == original
    with pytest.raises(subprocess.TimeoutExpired):
        transform(original,2)
    assert not list((tmp_path / "omni/moss_speed_scratch").iterdir())
