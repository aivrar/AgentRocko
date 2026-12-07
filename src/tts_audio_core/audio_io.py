"""Bounded audio decoding shared by references and the editor.

Transferred from TTS Server server/audio_io.py (donor audit F084/F112).
"""

from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import tempfile

import soundfile as sf

# Installation-owned scratch folder; used when a caller passes no temp_dir.
TEMP_DIR_ENV = "AR_TEMP_DIR"


def _decode_parent(temp_dir=None):
    """Explicit temp_dir, else $AR_TEMP_DIR, else the process temp folder."""
    chosen = temp_dir or os.environ.get(TEMP_DIR_ENV) or None
    if chosen is None:
        return None
    parent = Path(chosen)
    parent.mkdir(parents=True, exist_ok=True)
    return str(parent)


@contextmanager
def open_audio(path, max_seconds=None, *, temp_dir=None):
    """Open SoundFile audio, using an on-disk FFmpeg decode for M4A."""
    path = Path(path)
    if path.suffix.lower() != ".m4a":
        with sf.SoundFile(str(path)) as stream:
            yield stream
        return
    with tempfile.TemporaryDirectory(prefix="tts_decode_", dir=_decode_parent(temp_dir)) as directory:
        decoded = Path(directory) / "decoded.wav"
        command = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path)]
        if max_seconds is not None:
            command += ["-t", str(max_seconds)]
        command += ["-vn", "-c:a", "pcm_f32le", str(decoded)]
        subprocess.run(command, check=True, capture_output=True, timeout=600)
        with sf.SoundFile(str(decoded)) as stream:
            yield stream


def read_audio(path, max_seconds=None, *, temp_dir=None):
    with open_audio(path, max_seconds, temp_dir=temp_dir) as stream:
        frames = -1 if max_seconds is None else max(1, int(stream.samplerate * max_seconds))
        return stream.read(frames=frames, dtype="float32"), stream.samplerate
