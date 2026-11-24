"""Bounded donor temporal effects preserve timing and predictable pixel energy."""
import shutil
import subprocess

import pytest

from agent_rocko.vme_ffmpeg_compiler import _effect_filters, vme_ffmpeg_compiler_capabilities


def render(effect, frames):
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        pytest.skip('FFmpeg is not installed')
    filters = _effect_filters({'effects': [effect], 'duration': len(frames) / 20})
    result = subprocess.run([
        ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-filter_threads', '1',
        '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', '16x16', '-r', '20', '-i', 'pipe:0',
        '-vf', ','.join(filters) or 'null', '-pix_fmt', 'rgba', '-f', 'rawvideo', 'pipe:1',
    ], input=b''.join(frames), capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr.decode(errors='replace')[-2000:]
    assert len(result.stdout) == len(frames) * 1024
    return [result.stdout[n:n + 1024] for n in range(0, len(result.stdout), 1024)]


@pytest.mark.parametrize('mode', ['mix', 'ghost', 'darken'])
def test_echo_modes_preserve_frame_count_and_avoid_unintended_gain(mode):
    original = bytes([96, 96, 96, 255]) * 256
    frames = render({'type': 'echo_trails', 'trail_mode': mode, 'frames': 5,
                     'mix': 0.75, 'decay': 0.65}, [original] * 12)
    # The donor's scale=sum(weights) blows a constant frame out to white.
    for frame in frames:
        assert 90 <= frame[0] < 220
        assert frame[0] == frame[1] == frame[2]
        assert frame[3] == 255
    if mode != 'ghost':
        assert all(abs(frame[0] - 96) <= 2 for frame in frames)


def test_echo_blends_recent_frames_without_extending_the_clip():
    low = bytes([16, 16, 16, 255]) * 256
    high = bytes([160, 160, 160, 255]) * 256
    frames = render({'type': 'echo_trails', 'frames': 3, 'decay': 0.75, 'mix': 1}, [low] * 3 + [high] * 5)
    values = [frame[0] for frame in frames]
    assert 14 <= values[0] <= 18 and 158 <= values[-1] <= 162
    assert values[2] < values[3] < values[4] < values[5]


@pytest.mark.parametrize('wrap', [0, 1])
def test_rgb_jitter_has_real_bounded_on_and_off_windows(wrap):
    original = bytes(channel for y in range(16) for x in range(16)
                     for channel in (x * 12, y * 12, (15 - x) * 12, 255))
    frames = render({'type': 'rgb_jitter', 'split_amount': 3, 'jitter_rate': 2,
                     'burst_width': 0.2, 'edge_wrap': wrap}, [original] * 20)
    assert frames[0] != original and frames[10] == frames[0]
    assert frames[3] == frames[8] == frames[13] == original
    assert all(frame[3::4] == original[3::4] for frame in frames)


def test_temporal_effects_ignore_caller_expressions_and_disable_cleanly():
    for name in ('echo_trails', 'rgb_jitter'):
        assert name in vme_ffmpeg_compiler_capabilities()['effect_types']
        assert _effect_filters({'effects': [{'type': name, 'enabled': False}]}) == []
        assert _effect_filters({'effects': [{'type': name, 'strength': 0}]}) == []
        filters = _effect_filters({'effects': [{'type': name, 'frames': 999, 'decay': 'nan',
            'jitter_rate': 'evil(t)', 'split_amount': float('inf'), '_beat_enable_expr': 'evil(t)'}]})
        assert not any('evil' in value or 'nan' in value or 'inf' in value for value in filters)
        if name == 'echo_trails':
            assert 'tmix=frames=12:' in filters[0]


def test_temporal_effects_render_through_the_project_compositor(tmp_path):
    from agent_rocko.product_artifacts import ProductArtifactStore
    from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan
    from agent_rocko.vme_project_store import empty_vme_project

    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        pytest.skip('FFmpeg is not installed')
    store = ProductArtifactStore(tmp_path / 'artifacts')
    source = store.put_bytes(b'P6\n32 32\n255\n' + bytes([96, 128, 160]) * 1024,
                             media_type='image/x-portable-pixmap', producer='temporal-fixture')
    project = empty_vme_project()
    project['output'].update(width=32, height=32, fps=20, threads=1)
    project['media_bin'] = [{'media_id': 'image', 'artifact_id': source.artifact_id,
        'sha256': source.sha256, 'size_bytes': source.size_bytes, 'media_type': source.media_type,
        'created_at_ns': source.created_at_ns, 'status': 'ready'}]
    project['timeline']['clips'] = [{'id': 'image', 'type': 'image', 'media_id': 'image', 'track': 0,
        'timeline_start': 0, 'duration': 1, 'effects': [{'type': 'scanlines', 'scroll_speed': -20},
            {'type': 'rgb_jitter', 'split_amount': 2}, {'type': 'echo_trails', 'trail_mode': 'ghost'},
            {'type': 'strobe', 'high_brightness': .1}, {'type': 'glitch', 'strength': .2},
            {'type': 'vhs_damage', 'strength': .2}, {'type': 'camera_pan_right', 'smear': .2},
            {'type': 'zoom_blur', 'radius': 1, 'pulse': .5}]}]
    output = tmp_path / 'temporal.mp4'
    plan = compile_vme_ffmpeg_plan(project, source_paths={'image': store.root / source.relative_path},
        probes={'image': VmeMediaProbe(artifact_id=source.artifact_id, has_video=True, has_audio=False,
            width=32, height=32, duration_seconds=None, fps=None)}, output_path=output, ffmpeg_executable=ffmpeg)
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors='replace')[-2000:]
    decoded = subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-i', str(output),
        '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1'], capture_output=True, timeout=15)
    assert decoded.returncode == 0, decoded.stderr.decode(errors='replace')[-2000:]
    assert len(decoded.stdout) == 20 * 32 * 32 * 3
    assert min(decoded.stdout) < max(decoded.stdout)


def test_echo_retained_buffers_are_reserved_before_native_process_admission():
    from agent_rocko.vme_ffmpeg_compiler import vme_temporal_buffer_bytes
    from agent_rocko.vme_render_runtime import VmeProjectRenderRuntime

    project = {'output': {'width': 3840, 'height': 2160}, 'timeline': {'clips': [
        {'type': 'video', 'effects': [{'type': 'echo_trails', 'frames': 12, 'trail_mode': 'ghost'},
                                    {'type': 'echo_trails', 'frames': 12, 'enabled': False}]},
        {'type': 'image', 'track_effects': [{'type': 'echo_trails', 'frames': 4}],
         'effects': [{'type': 'echo_trails', 'mix': 0}]}]}}
    expected = (12 + 4 + 4 + 2) * 3840 * 2160 * 4
    assert vme_temporal_buffer_bytes(project) == expected
    # This is the real request factory; no native process or allocator is needed.
    runtime = object.__new__(VmeProjectRenderRuntime)
    runtime.owner_instance_id = 'temporal-budget-check'
    arguments = dict(operation_id='temporal-budget', stage='ffmpeg', attempt=1,
                     threads=2, timeout_seconds=60, probe=False)
    base = runtime._resource_request(**arguments)
    request = runtime._resource_request(**arguments, temporal_buffer_bytes=expected)
    assert request.requested.ram_bytes == base.requested.ram_bytes + expected
    assert runtime._resource_request(**{**arguments, 'probe': True}, temporal_buffer_bytes=expected).requested.ram_bytes == 64 * 1024**2
    assert vme_temporal_buffer_bytes({'timeline': {'clips': []}}) == 0


@pytest.mark.parametrize('clip_type', ['audio', 'text'])
@pytest.mark.parametrize('effect_type', ['echo_trails', 'rgb_jitter', 'strobe', 'glitch', 'vhs_damage',
                                        'blur', 'grain', 'gamma', 'mirror', 'light_flash'])
def test_temporal_effects_cannot_be_silently_ignored_on_nonvisual_clips(clip_type, effect_type):
    from agent_rocko.vme_ffmpeg_compiler import VmeFfmpegCompileError, _validate_features
    from agent_rocko.vme_project_store import empty_vme_project

    clip = {'id': 'nonvisual', 'type': clip_type, 'effects': [{'type': effect_type}]}
    with pytest.raises(VmeFfmpegCompileError, match='requires a visual clip'):
        _validate_features(empty_vme_project(), [clip])


def test_inherited_visual_effects_reject_audio_but_disabled_metadata_is_preserved():
    from agent_rocko.vme_ffmpeg_compiler import VmeFfmpegCompileError, _validate_features
    from agent_rocko.vme_project_store import empty_vme_project

    effect = {'type': 'cinematic', 'enabled': False, 'strength': 1.5}
    clip = {'id': 'audio', 'type': 'audio', 'track_effects': [effect]}
    _validate_features(empty_vme_project(), [clip])
    assert effect == {'type': 'cinematic', 'enabled': False, 'strength': 1.5}
    effect['enabled'] = True
    with pytest.raises(VmeFfmpegCompileError, match='cinematic requires a visual clip'):
        _validate_features(empty_vme_project(), [clip])


@pytest.mark.parametrize('mode', ['white', 'black', 'color', 'invert'])
def test_strobe_pulses_change_only_the_active_frames(mode):
    original = bytes([64, 96, 128, 137]) * 256
    frames = render({'type': 'strobe', 'flash_mode': mode, 'flash_color': '#ff0000',
                     'rate': 2, 'duty': 0.2}, [original] * 20)
    assert frames[0] != frames[5] and frames[0] == frames[10]
    # YUV conversion may round RGB by a few levels; off frames must stay stable.
    assert frames[5] == frames[8] == frames[15]
    assert max(abs(a - b) for a, b in zip(frames[5], original)) <= 4
    assert all(max(abs(value - 137) for value in frame[3::4]) <= 2 for frame in frames)
    if mode == 'white': assert frames[0][0] > frames[5][0]
    if mode == 'black': assert frames[0][0] < frames[5][0]


@pytest.mark.parametrize('speed', [-20, 20])
def test_vhs_lines_move_in_both_directions(speed):
    original = bytes([128, 128, 128, 137]) * 256
    frames = render({'type': 'vhs_damage', 'noise': 0, 'line_opacity': 0.5,
                     'roll_speed': speed, 'chroma_smear': 0, 'tracking_bars': 0}, [original] * 8)
    rows = [[frame[y * 16 * 4] for y in range(16)] for frame in frames]
    assert rows[0] != rows[1] and rows[0] == rows[4]
    expected = 1 if speed > 0 else 3
    assert rows[1][expected] == min(rows[1]) and rows[1][0] > min(rows[1])
    assert all(max(abs(value - 137) for value in frame[3::4]) <= 2 for frame in frames)


def test_glitch_bands_move_and_noise_is_seeded():
    original = bytes([64, 64, 64, 137]) * 256
    effect = {'type': 'glitch', 'rate': 2, 'line_tears': .4, 'block_shift': 2,
              'chroma_shift': 0, 'dropout': 0, 'seed': 17}
    frames = render(effect, [original] * 20)
    assert frames[0] != frames[1] and frames[0] != original
    assert frames[5] == frames[8]
    assert max(abs(a - b) for a, b in zip(frames[5], original)) <= 1
    noisy = {**effect, 'dropout': .5}
    first = render(noisy, [original] * 20)
    assert first == render(noisy, [original] * 20)
    assert all(max(abs(value - 137) for value in frame[3::4]) <= 2 for frame in first)


@pytest.mark.parametrize('kind,channel,sign', [
    ('camera_pan_left', 0, -1), ('camera_pan_right', 0, 1),
    ('camera_pan_up', 1, -1), ('camera_pan_down', 1, 1),
    ('camera_push_in', 0, 1), ('camera_push_out', 0, -1)])
def test_camera_motion_advances_in_the_expected_direction_and_moves_alpha(kind, channel, sign):
    original = bytes(v for y in range(16) for x in range(16)
                     for v in (x * 10 + 40, y * 10 + 40, 40, x * 10 + 40))
    frames = render({'type': kind, 'zoom': .5, 'easing': 'ease_in_out'}, [original] * 20)
    at = (2 * 16 + 2) * 4
    assert (frames[-1][at + channel] - frames[0][at + channel]) * sign > 8
    # Alpha has the same spatial ramp as red and must travel with it.
    assert all(max(abs(a-b) for a,b in zip(frame[0::4],frame[3::4])) <= 2 for frame in frames)


def test_shake_smear_preserves_constant_energy_and_has_a_real_ram_reservation():
    from agent_rocko.vme_ffmpeg_compiler import vme_temporal_buffer_bytes
    effect = {'type': 'camera_shake', 'smear': 1, 'strength': 1, 'amplitude': 2}
    original = bytes([96, 96, 96, 137]) * 256
    frames = render(effect, [original] * 20)
    assert all(94 <= frame[0] <= 98 and 135 <= frame[3] <= 139 for frame in frames)
    project = {'output': {'width': 3840, 'height': 2160}, 'timeline': {'clips': [
        {'type': 'video', 'effects': [effect, {**effect, 'enabled': False}]}]}}
    assert vme_temporal_buffer_bytes(project) == 7 * 3840 * 2160 * 4


def test_zoom_blur_pulse_changes_the_image_without_changing_frame_count():
    original = bytes(v for y in range(16) for x in range(16)
                     for v in (x * 12, y * 12, (15-x) * 12, 137))
    frames = render({'type': 'zoom_blur', 'zoom': .3, 'radius': 3,
                     'pulse': 1, 'pulse_rate': 2}, [original] * 20)
    assert frames[0] != frames[3] and frames[0] == frames[10]
    assert all(135 <= frame[3] <= 139 for frame in frames)


def test_shake_moves_real_pixels_and_keeps_transparency():
    original = bytes(v for y in range(16) for x in range(16)
                     for v in (x * 12, y * 12, 80, 137))
    frames = render({'type': 'camera_shake', 'amplitude': 2, 'rate': 2}, [original] * 20)
    assert frames[0] != frames[3] != frames[7]
    assert all(135 <= frame[3] <= 139 for frame in frames)
