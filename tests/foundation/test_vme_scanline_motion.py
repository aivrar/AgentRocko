"""Verify moving scanlines on actual frames, including negative wrapping and alpha."""
import shutil
import subprocess

import pytest

from agent_rocko.vme_ffmpeg_compiler import _effect_filters


@pytest.mark.parametrize('speed,flicker', [(20, 0), (-20, 0), (20, 1)])
def test_scroll_advances_on_frame_time_and_preserves_alpha(speed, flicker):
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        pytest.skip('FFmpeg is not installed')
    filters = _effect_filters({'effects': [{'type': 'scanlines', 'spacing': 8,
        'thickness': 1, 'line_opacity': 0.5, 'scroll_speed': speed, 'flicker': flicker}]})
    rendered = subprocess.run([
        ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-filter_threads', '1',
        '-f', 'lavfi', '-i', 'color=c=0xc08040@0.5:s=16x16:r=20:d=0.4,format=rgba',
        '-vf', ','.join(filters), '-pix_fmt', 'rgba', '-f', 'rawvideo', 'pipe:1',
    ], capture_output=True, timeout=15)
    assert rendered.returncode == 0, rendered.stderr.decode(errors='replace')[-2000:]
    frames = rendered.stdout
    assert len(frames) == 8 * 16 * 16 * 4

    def pixel(frame, y):
        offset = (frame * 16 * 16 + y * 16 + 8) * 4
        return tuple(frames[offset:offset + 4])

    bright = pixel(0, 4)
    dark_y = 1 if speed > 0 else 7
    dark = pixel(1, dark_y)
    assert all(abs(dark[c] * 2 - bright[c]) <= 2 for c in range(3))
    assert pixel(1, 0) == bright  # The old row is no longer shaded.
    assert set(frames[3::4]) == {bright[3]}  # Opacity belongs to the clip.
    if flicker:
        assert pixel(0, 0) == bright
        assert all(pixel(2, y) == bright for y in range(16))
    else:
        assert pixel(0, 0) == dark
        next_y = 2 if speed > 0 else 6
        assert pixel(2, next_y) == dark
