"""Donor audit repairs carried into AR's shared audio core (media.audio).

TTS Server findings F094/F095/F113/F117/F118: renders preserve channels, a chain
that removes all audio fails, waveform peaks cover every sample (including a
loud tail) while streaming bounded blocks, and concurrent renders never share
a temporary file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
sf = pytest.importorskip("soundfile")

from tts_audio_core import AudioEditError, extract_peaks, render_to_file  # noqa: E402
from tts_audio_core import audio_editor  # noqa: E402


def _write(path: Path, data, rate: int = 8000) -> Path:
    sf.write(str(path), data, rate, subtype="PCM_16")
    return path


def test_render_preserves_stereo_channels(tmp_path: Path):
    left = np.linspace(-0.5, 0.5, 8000, dtype=np.float32)
    right = np.zeros(8000, dtype=np.float32)
    source = _write(tmp_path / "stereo.wav", np.stack([left, right], axis=1))
    metrics = render_to_file(source, tmp_path / "copy.wav", [], strict=True)
    rendered, rate = sf.read(str(tmp_path / "copy.wav"))
    assert rendered.shape == (8000, 2) and rate == 8000 and metrics["samples"] == 8000
    assert np.abs(rendered[:, 1]).max() == 0.0 and np.abs(rendered[:, 0]).max() > 0.4

    gained = render_to_file(source, tmp_path / "gain.wav",
                            [{"type": "gain", "params": {"db": -6}}], strict=True)
    assert sf.read(str(tmp_path / "gain.wav"))[0].shape == (8000, 2)
    assert gained["duration_sec"] == 1.0


def test_full_cut_and_unknown_edits_fail(tmp_path: Path):
    source = _write(tmp_path / "mono.wav", np.full(8000, 0.1, dtype=np.float32))
    with pytest.raises(AudioEditError):
        render_to_file(source, tmp_path / "empty.wav",
                       [{"type": "cut", "params": {"start_sec": 0, "end_sec": 1}}], strict=True)
    with pytest.raises(AudioEditError):
        render_to_file(source, tmp_path / "bad.wav", [{"type": "warp"}], strict=True)
    assert not list(tmp_path.glob(".tmp.*"))


def test_peaks_cover_the_loud_tail_and_every_sample(tmp_path: Path):
    data = np.zeros(1000 * 64 + 7, dtype=np.float32)
    data[-3:] = 0.9  # a loud remainder smaller than one bucket
    source = _write(tmp_path / "tail.wav", data)
    result = extract_peaks(source, buckets=64)
    assert result["buckets"] == 64 and len(result["peaks"]) == 64
    assert result["peaks"][-1][1] > 0.85, "the trailing partial bucket is included"
    short = extract_peaks(_write(tmp_path / "short.wav", np.full(10, 0.2, dtype=np.float32)), buckets=64)
    assert short["buckets"] == 10


def test_concurrent_renders_use_distinct_temporary_files(tmp_path: Path, monkeypatch):
    source = _write(tmp_path / "mono.wav", np.full(800, 0.1, dtype=np.float32))
    seen: list[str] = []
    real_replace = audio_editor.os.replace

    def record(src, dst):
        seen.append(Path(src).name)
        return real_replace(src, dst)

    monkeypatch.setattr(audio_editor.os, "replace", record)
    for _ in range(2):
        render_to_file(source, tmp_path / "same.wav", [], strict=True)
    assert len(set(seen)) == 2 and all(name.startswith(".tmp.") for name in seen)
