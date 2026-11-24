"""Pixel-level key-color qualification through the production layer compositor."""

from __future__ import annotations

import shutil
import subprocess
import pytest

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_ffmpeg_compiler import (
    VmeFfmpegCompileError,
    VmeMediaProbe,
    compile_vme_ffmpeg_plan,
)
from agent_rocko.vme_project_store import empty_vme_project


SIZE = 32


def _project(tmp_path, effect, *, key=(0, 255, 0), subject=(255, 0, 0),
             opacity=1.0, blend_mode='normal'):
    store = ProductArtifactStore(tmp_path / 'artifacts')
    manifests = []
    for foreground in (False, True):
        pixels = bytearray()
        for y in range(SIZE):
            for x in range(SIZE):
                pixels.extend(
                    subject if foreground and 8 <= x < 24 and 8 <= y < 24
                    else key if foreground else (0, 0, 255)
                )
        manifests.append(store.put_bytes(
            f'P6\n{SIZE} {SIZE}\n255\n'.encode() + pixels,
            media_type='image/x-portable-pixmap', producer='key-color-pixel-fixture',
        ))
    project = empty_vme_project()
    project['output'].update(width=SIZE, height=SIZE, fps=1, threads=1)
    project['timeline']['background'].update(color='#000000', opacity=1.0)
    paths, probes = {}, {}
    project['media_bin'] = []
    project['timeline']['clips'] = []
    for index, manifest in enumerate(manifests):
        media_id = ('background', 'foreground')[index]
        project['media_bin'].append({
            'media_id': media_id, 'artifact_id': manifest.artifact_id,
            'sha256': manifest.sha256, 'size_bytes': manifest.size_bytes,
            'media_type': manifest.media_type, 'created_at_ns': manifest.created_at_ns,
            'status': 'ready',
        })
        project['timeline']['clips'].append({
            'id': media_id, 'type': 'image', 'media_id': media_id,
            'track': 1 - index, 'timeline_start': 0.0, 'duration': 1.0,
            'blend_mode': blend_mode if index else 'normal', 'effects': [],
            'track_effects': [effect] if index else [],
            'opacity': opacity if index else 1.0,
        })
        paths[media_id] = store.root / manifest.relative_path
        probes[media_id] = VmeMediaProbe(
            artifact_id=manifest.artifact_id, has_video=True, has_audio=False,
            width=SIZE, height=SIZE, duration_seconds=None, fps=None,
        )
    return project, paths, probes


@pytest.fixture
def ffmpeg():
    executable = shutil.which('ffmpeg')
    if executable is None:
        pytest.skip('FFmpeg is not installed')
    return executable


def _render(tmp_path, ffmpeg, effect, **kwargs):
    project, paths, probes = _project(tmp_path, effect, **kwargs)
    output = tmp_path / 'keyed.mp4'
    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes, output_path=output,
        ffmpeg_executable=ffmpeg,
    )
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors='replace')[-2000:]
    decoded = subprocess.run([
        ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-i', str(output),
        '-frames:v', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1',
    ], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors='replace')[-2000:]
    assert len(decoded.stdout) == SIZE * SIZE * 3
    return decoded.stdout


def _pixel(frame, x, y):
    offset = (y * SIZE + x) * 3
    return tuple(frame[offset:offset + 3])


def _near(actual, expected, tolerance=8):
    assert all(abs(a - b) <= tolerance for a, b in zip(actual, expected, strict=True)), (
        actual, expected,
    )


@pytest.mark.parametrize('mode,opacity,subject', [
    ('screen', 1.0, (255, 0, 255)),
    ('multiply', 1.0, (0, 0, 0)),
    ('screen', 0.5, (128, 0, 255)),
    ('multiply', 0.5, (0, 0, 128)),
])
def test_keyed_blend_preserves_transparent_background_and_clip_opacity(
    tmp_path, ffmpeg, mode, opacity, subject,
):
    frame = _render(tmp_path, ffmpeg, {
        'type': 'key_color', 'similarity': 0.05, 'blend': 0,
    }, blend_mode=mode, opacity=opacity)
    _near(_pixel(frame, 3, 3), (0, 0, 255))
    _near(_pixel(frame, 16, 16), subject, tolerance=20)


def test_keyed_blend_respects_later_clip_start(tmp_path, ffmpeg):
    project, paths, probes = _project(tmp_path, {
        'type': 'key_color', 'similarity': 0.05, 'blend': 0,
    }, blend_mode='screen')
    project['timeline']['clips'][0]['duration'] = 2
    project['timeline']['clips'][1]['timeline_start'] = 1
    output = tmp_path / 'late-key.mp4'
    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes, output_path=output,
        ffmpeg_executable=ffmpeg,
    )
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors='replace')[-2000:]
    decoded = subprocess.run([
        ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-i', str(output),
        '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1',
    ], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors='replace')[-2000:]
    frame_bytes = SIZE * SIZE * 3
    assert len(decoded.stdout) == 2 * frame_bytes
    first, second = decoded.stdout[:frame_bytes], decoded.stdout[frame_bytes:]
    _near(_pixel(first, 16, 16), (0, 0, 255))
    _near(_pixel(second, 3, 3), (0, 0, 255))
    _near(_pixel(second, 16, 16), (255, 0, 255), tolerance=20)


@pytest.mark.parametrize('mode,key_pixel,subject_pixel', [
    ('transparent', (0, 0, 255), (128, 0, 128)),
    ('invert', (0, 128, 128), (0, 0, 255)),
    ('matte', (0, 0, 128), (128, 128, 255)),
    ('inverse_matte', (128, 128, 255), (0, 0, 128)),
])
def test_key_modes_preserve_layers_and_apply_opacity_after_mask(
    tmp_path, ffmpeg, mode, key_pixel, subject_pixel,
):
    frame = _render(tmp_path, ffmpeg, {
        'type': 'key_color', 'key_mode': mode, 'similarity': 0.05, 'blend': 0.0,
    }, opacity=0.5)
    _near(_pixel(frame, 3, 3), key_pixel)
    _near(_pixel(frame, 16, 16), subject_pixel)


@pytest.mark.parametrize('color,key,subject,channel', [
    ('#00ff00', (0, 255, 0), (30, 80, 30), 1),
    ('#ff0000', (255, 0, 0), (80, 30, 30), 0),
    ('#0000ff', (0, 0, 255), (30, 30, 80), 2),
])
def test_spill_reduces_only_dominant_key_channel_without_losing_alpha(
    tmp_path, ffmpeg, color, key, subject, channel,
):
    frames = [
        _render(tmp_path / str(amount), ffmpeg, {
            'type': 'key_color', 'color': color, 'similarity': 0.05,
            'blend': 0.0, 'spill_suppression': amount,
        }, key=key, subject=subject)
        for amount in (0, 1)
    ]
    before, after = (_pixel(frame, 16, 16) for frame in frames)
    assert after[channel] < before[channel] - 5, (before, after)
    for index in set(range(3)) - {channel}:
        assert abs(before[index] - after[index]) <= 6, (before, after)
    for frame in frames:
        _near(_pixel(frame, 3, 3), (0, 0, 255))


@pytest.mark.parametrize('mode', ['matte', 'inverse_matte'])
def test_spill_does_not_color_or_change_the_matte(tmp_path, ffmpeg, mode):
    frames = [
        _render(tmp_path / str(amount), ffmpeg, {
            'type': 'key_color', 'key_mode': mode, 'spill_suppression': amount,
        })
        for amount in (0, 1)
    ]
    assert frames[0] == frames[1]


@pytest.mark.parametrize('spill', [True, float('nan'), float('inf'), 'evil(t)'])
def test_spill_rejects_nonfinite_and_caller_filter_grammar(tmp_path, spill):
    project, paths, probes = _project(tmp_path, {
        'type': 'key_color', 'spill_suppression': spill,
    })
    with pytest.raises(VmeFfmpegCompileError, match='finite numeric'):
        compile_vme_ffmpeg_plan(
            project, source_paths=paths, probes=probes, output_path=tmp_path / 'invalid.mp4',
        )


@pytest.mark.parametrize('mode,key_pixel,subject_pixel', [
    ('transparent', (0, 0, 255), (128, 0, 128)),
    ('invert', (0, 128, 128), (0, 0, 255)),
    ('matte', (0, 0, 128), (128, 128, 255)),
    ('inverse_matte', (128, 128, 255), (0, 0, 128)),
])
def test_keyed_clip_position_and_two_opacity_curves_preserve_mask_pixels(
    tmp_path, ffmpeg, mode, key_pixel, subject_pixel,
):
    project, paths, probes = _project(tmp_path, {
        'type': 'key_color', 'key_mode': mode, 'similarity': 0.05, 'blend': 0,
    })
    project['output']['fps'] = 4
    clip = project['timeline']['clips'][1]
    values = {
        'opacity': [1, 0.5, 1, 1],
        'transform.opacity': [0, 1, 0.5, 0.5],
        'transform.x': [0.5, 0.5, 0.75, 0.75],
        'transform.y': [0.5, 0.5, 0.5, 0.75],
    }
    clip['keyframes'] = [{'property': name, 'points': [
        {'time': index / 4, 'value': value, 'ease': 'hold'}
        for index, value in enumerate(points)
    ]} for name, points in values.items()]
    output = tmp_path / 'moving-key.mp4'
    plan = compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
        output_path=output, ffmpeg_executable=ffmpeg)
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors='replace')[-2000:]
    decoded = subprocess.run([ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error',
        '-threads', '1', '-i', str(output), '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1'],
        capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors='replace')[-2000:]
    frame_bytes = SIZE * SIZE * 3
    assert len(decoded.stdout) == 4 * frame_bytes
    frames = [decoded.stdout[index * frame_bytes:(index + 1) * frame_bytes] for index in range(4)]
    _near(_pixel(frames[0], 16, 16), (0, 0, 255))
    for index, x, y in [(1, 16, 16), (2, 24, 16), (3, 24, 24)]:
        _near(_pixel(frames[index], x, y), subject_pixel)
        _near(_pixel(frames[index], x - 13, y - 13), key_pixel)
    _near(_pixel(frames[2], 3, 16), (0, 0, 255))
    _near(_pixel(frames[3], 24, 3), (0, 0, 255))


def test_keyed_clip_beat_opacity_preserves_mask_and_rejects_geometry(tmp_path, ffmpeg):
    project, paths, probes = _project(tmp_path, {
        'type': 'key_color', 'similarity': 0.05, 'blend': 0,
    })
    project['output']['fps'] = 4
    clip = project['timeline']['clips'][1]
    clip['beat_sources'] = [
        {'id': 'keyed-pulse', 'mode': 'manual_bpm', 'bpm': 60, 'offset': 0.25},
    ]
    clip['beat_reactors'] = [{
        'id': 'keyed-opacity', 'source_id': 'keyed-pulse', 'scope': 'clip',
        'response': {'attack': 0.05, 'release': 0.5, 'intensity': 1},
        'targets': [
            {'property': 'opacity', 'base': 0, 'amount': 1,
             'min': 0, 'max': 1, 'mix_mode': 'override'},
            {'property': 'transform.x', 'base': 0.5, 'amount': 0.25,
             'min': -2, 'max': 3, 'mix_mode': 'override'},
        ],
    }]
    output = tmp_path / 'keyed-beat.mp4'
    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes,
        output_path=output, ffmpeg_executable=ffmpeg,
    )
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors='replace')[-2000:]
    decoded = subprocess.run([
        ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-threads', '1',
        '-i', str(output), '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1',
    ], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors='replace')[-2000:]
    frame_bytes = SIZE * SIZE * 3
    assert len(decoded.stdout) == 4 * frame_bytes
    frames = [decoded.stdout[index * frame_bytes:(index + 1) * frame_bytes]
              for index in range(4)]
    _near(_pixel(frames[0], 16, 16), (0, 0, 255))
    assert _pixel(frames[2], 24, 16)[0] > 40
    _near(_pixel(frames[2], 3, 3), (0, 0, 255))

    clip['beat_reactors'][0]['targets'] = [{
        'property': 'transform.scale', 'base': 1, 'amount': 0.2,
        'min': 0.5, 'max': 1.8, 'mix_mode': 'override',
    }]
    with pytest.raises(VmeFfmpegCompileError, match='opacity and position beat targets'):
        compile_vme_ffmpeg_plan(
            project, source_paths=paths, probes=probes,
            output_path=tmp_path / 'rejected.mp4', ffmpeg_executable=ffmpeg,
        )


@pytest.mark.parametrize('endpoint,color,edge,settled', [
    ('intro', 'fadeblack', (0, 0, 0), (255, 0, 0)),
    ('intro', 'fadewhite', (255, 255, 255), (255, 0, 0)),
    ('outro', 'fadeblack', (128, 0, 0), (255, 0, 0)),
    ('outro', 'fadewhite', (255, 128, 128), (255, 0, 0)),
])
def test_keyed_color_fades_change_subject_without_covering_lower_track(
    tmp_path, ffmpeg, endpoint, color, edge, settled,
):
    project, paths, probes = _project(tmp_path, {
        'type': 'key_color', 'similarity': 0.05, 'blend': 0,
    })
    project['output']['fps'] = 4
    clip = project['timeline']['clips'][1]
    clip[endpoint] = {'type': color, 'duration': 0.5}
    output = tmp_path / 'keyed-color-fade.mp4'
    plan = compile_vme_ffmpeg_plan(
        project, source_paths=paths, probes=probes,
        output_path=output, ffmpeg_executable=ffmpeg,
    )
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors='replace')[-2000:]
    decoded = subprocess.run([
        ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-threads', '1',
        '-i', str(output), '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1',
    ], capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors='replace')[-2000:]
    frame_bytes = SIZE * SIZE * 3
    assert len(decoded.stdout) == 4 * frame_bytes
    frames = [decoded.stdout[index * frame_bytes:(index + 1) * frame_bytes]
              for index in range(4)]
    for frame in frames:
        _near(_pixel(frame, 3, 3), (0, 0, 255))
    if endpoint == 'intro':
        _near(_pixel(frames[0], 16, 16), edge, tolerance=25)
        _near(_pixel(frames[3], 16, 16), settled, tolerance=25)
    else:
        _near(_pixel(frames[0], 16, 16), settled, tolerance=25)
        _near(_pixel(frames[3], 16, 16), edge, tolerance=25)


@pytest.mark.parametrize('property_name', ['key_color.similarity', 'transform.rotation', 'transform.scale'])
def test_keyed_clips_keep_unqualified_effect_and_geometry_curves_rejected(tmp_path, property_name):
    project, paths, probes = _project(tmp_path, {'type': 'key_color'})
    project['timeline']['clips'][1]['keyframes'] = [{'property': property_name, 'points': [{'time': 0, 'value': 1}]}]
    with pytest.raises(VmeFfmpegCompileError, match='key_color supports only'):
        compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes, output_path=tmp_path / 'invalid.mp4')
