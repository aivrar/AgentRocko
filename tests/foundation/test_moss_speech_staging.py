"""Speech retains its returned audio, not duplicate native scratch files."""
import ast
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("failure", [None, "inference", "encode", "retime", "missing_result"])
def test_speech_reclaims_exact_native_scratch_on_success_and_failure(tmp_path, monkeypatch, failure):
    source = Path("engines/omni/server/moss_tts_loaders.py")
    node = next(item for item in ast.parse(source.read_text(encoding="utf-8")).body
                if isinstance(item, ast.FunctionDef) and item.name == "infer_moss_tts")
    owned = tmp_path / "worker/offload"
    legacy = tmp_path / "output/omni/moss_tts_streaming"
    legacy.mkdir(parents=True)
    neighbor = legacy / "keep.wav"
    neighbor.write_bytes(b"existing output")
    monkeypatch.setenv("AR_OMNI_OFFLOAD_DIR", str(owned))
    runs = []

    def synthesize(runtime, request, *, output_dir):
        run = Path(output_dir) / "native-run"
        run.mkdir(parents=True)
        runs.append(run)
        (run / "generated.wav").write_bytes(b"temporary audio")
        (run / "audio_tokens.pt").write_bytes(b"temporary tokens")
        if failure == "inference":
            raise RuntimeError("inference failed")
        if failure == "missing_result":
            return
        yield SimpleNamespace(type="result", data={
            "waveform": b"waveform", "sample_rate": 48000,
            "metadata": {"generated_frames": 40, "duration_seconds": 2.0, "audio_path": str(run / "generated.wav"),
                         "tokens_path": str(run / "audio_tokens.pt"), "prompt_audio_path": None},
        })

    def encode(waveform, sample_rate):
        assert waveform == b"waveform" and sample_rate == 48000
        if failure == "encode":
            raise RuntimeError("encode failed")
        return "verified audio"

    def retime(audio, speed):
        if failure == "retime":
            raise RuntimeError("retime failed")
        return audio

    monkeypatch.setitem(sys.modules, "streaming", SimpleNamespace(
        StreamingRequest=lambda **kwargs: kwargs, synthesize_stream=synthesize))
    namespace = dict(Path=Path, os=os, tempfile=tempfile, OUTPUT_DIR=tmp_path / "output",
                     _audio_to_wav_base64=encode, _retime_moss_wav=retime)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), namespace)
    def invoke():
        return namespace["infer_moss_tts"](
            {"runtime": SimpleNamespace(sample_rate=48000)}, {"text": "Welcome aboard", "speed": 2})
    if failure:
        with pytest.raises(RuntimeError):
            invoke()
    else:
        result = invoke()
        assert result["audio_base64"] == "verified audio"
        assert result["metadata"] == {"generated_frames": 40}
    assert len(runs) == 1 and not runs[0].exists()
    assert runs[0].is_relative_to(owned)
    assert neighbor.read_bytes() == b"existing output"
    assert not list(owned.rglob("generated.wav"))
    assert not list(owned.rglob("audio_tokens.pt"))


@pytest.mark.parametrize("fails", [False, True])
def test_speed_conversion_uses_the_worker_owned_reclaimable_root(tmp_path, monkeypatch, fails):
    import base64
    import subprocess
    from .test_omni_moss_controls import retimer, tone

    owned = tmp_path / "worker-owned"
    monkeypatch.setenv("AR_OMNI_OFFLOAD_DIR", str(owned))
    monkeypatch.setenv("IMAGEIO_FFMPEG_EXE", str(Path(__file__).resolve()))
    paths = []
    original = tone()

    def convert(command, **kwargs):
        source, target = Path(command[command.index("-i") + 1]), Path(command[-1])
        paths.extend((source, target))
        assert source.read_bytes() == base64.b64decode(original)
        target.write_bytes(source.read_bytes())
        if fails:
            raise subprocess.TimeoutExpired(command, 120)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(subprocess, "run", convert)
    if fails:
        with pytest.raises(subprocess.TimeoutExpired):
            retimer(tmp_path / "legacy")(original, 2)
    else:
        assert retimer(tmp_path / "legacy")(original, 2) == original
    assert len(paths) == 2
    assert all(path.is_relative_to(owned) for path in paths)
    assert all(not path.exists() for path in paths)
