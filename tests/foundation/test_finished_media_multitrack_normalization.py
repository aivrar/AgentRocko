"""Governed normalization must retain and independently measure every audio track."""
import array
import json
import shutil
import subprocess
import threading
import time

import pytest

from agent_rocko.finished_media_contracts import FinishedMediaPlan
from agent_rocko.media_inspection import read_loudness_summary
from .test_finished_media_contracts import _runtime

pytestmark = pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),
                              reason='requires installed native media tools')


def run(args):
    result = subprocess.run(args, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr[-2000:]
    return result


def fixture(tmp_path, store):
    source = tmp_path / 'two-audio-tracks.mp4'
    run(['ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i', 'color=blue:s=64x64:r=5:d=3',
         '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=3',
         '-f', 'lavfi', '-i', 'sine=frequency=880:sample_rate=48000:duration=3',
         '-filter:a:0', 'volume=0.07', '-filter:a:1', 'volume=0.3',
         '-map', '0:v:0', '-map', '1:a:0', '-map', '2:a:0',
         '-c:v', 'mpeg4', '-c:a', 'aac', '-threads', '1', str(source)])
    saved = store.put_file(source, media_type='video/mp4', producer='test')
    plan = FinishedMediaPlan.from_dict(dict(
        schema_version=1, mode='video_finish', input_artifact_id=saved.artifact_id,
        secondary_audio_artifact_id=None, trim={}, video={},
        audio={'target_lufs': -16, 'true_peak_db': -1.5, 'loudness_range_lu': 11},
        output=dict(container='mp4', video_codec='copy', audio_codec='aac',
                    sample_rate_hz=48000, channels=1, pixel_format=None),
        execution=dict(threads=1, timeout_seconds=30, overwrite_audio_duration_policy='preserve_video')))
    return source, plan


def test_normalized_video_retains_and_measures_both_audio_tracks(tmp_path, monkeypatch):
    runtime, store, broker = _runtime(tmp_path)
    source, plan = fixture(tmp_path, store)
    calls = []
    original = runtime.process_runner.run

    def process(request, argv, **kwargs):
        calls.append(request.workload_id)
        return original(request, argv, **kwargs)

    monkeypatch.setattr(runtime.process_runner, 'run', process)
    result = runtime.submit(plan, operation_id='two-track-normalization', owner_id='test', idempotency_key='exact')
    assert result.state == 'completed', result.failure
    _, output = store.resolve_verified_path(result.final_receipt['output_artifact_id'])
    probe = json.loads(run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(output)]).stdout)
    assert sum(row['codec_type'] == 'audio' for row in probe['streams']) == 2
    # Source238: the receipt carries what the host measured, from a real ffprobe of the real output.
    facts = result.final_receipt['output_facts']
    video = next(row for row in probe['streams'] if row['codec_type'] == 'video')
    assert (facts['audio_stream_count'], facts['video_stream_count']) == (2, 1)
    assert (facts['width'], facts['height']) == (video['width'], video['height'])
    assert facts['duration_seconds'] > 0 and facts['size_bytes'] == output.stat().st_size
    assert facts['audio_silence'] == 'not_measured'
    verdict = result.final_receipt['loudness_normalization']
    assert verdict['audio_stream_count'] == 2
    for index, frequency in enumerate((440, 880)):
        track = verdict['tracks'][index]
        assert track['audio_stream_index'] == index
        measured = run(['ffmpeg', '-hide_banner', '-nostats', '-nostdin', '-threads', '1', '-ss', '0',
                        '-i', str(output), '-map', f'0:a:{index}', '-vn', '-sn', '-dn', '-af',
                        'asetpts=PTS-STARTPTS,ebur128=peak=true:framelog=verbose',
                        '-threads', '1', '-filter_threads', '1', '-f', 'null', '-'])
        log = tmp_path / f'independent-track-{index}.txt'
        log.write_bytes(measured.stderr)
        assert track['encoded_output_measurement'] == dict(read_loudness_summary(log), audio_stream_index=index)
        assert abs(track['encoded_output_measurement']['integrated_lufs'] + 16) <= 1
        # Codec overshoot is possible; a saved output must report it rather
        # than claiming success from the first track or calibration alone.
        assert track['true_peak_target_met'] is (track['encoded_output_measurement']['true_peak_dbtp'] <= -1.5)
        assert track['all_targets_met'] is (track['integrated_target_met'] and track['true_peak_target_met'])
        pcm = run(['ffmpeg', '-v', 'error', '-i', str(output), '-map', f'0:a:{index}',
                   '-ss', '0.5', '-t', '1', '-f', 's16le', '-ac', '1', '-ar', '48000', '-']).stdout
        samples = array.array('h', pcm)
        upward = sum(left < 0 <= right for left, right in zip(samples, samples[1:]))
        assert upward == pytest.approx(frequency, abs=3)
    assert verdict['all_targets_met'] is all(track['all_targets_met'] for track in verdict['tracks'])
    assert ('media.true_peak_target_not_met' in result.final_receipt['warnings']) is (not verdict['true_peak_target_met'])
    picture_hashes = [run(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:v:0', '-c', 'copy',
                          '-f', 'hash', '-hash', 'sha256', '-']).stdout for path in (source, output)]
    assert picture_hashes[0] == picture_hashes[1]
    before = list(calls)
    assert runtime.submit(plan, operation_id='two-track-normalization', owner_id='test',
                          idempotency_key='exact').as_dict() == result.as_dict()
    assert before == calls
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('boundary', ['cancel', 'deadline'])
@pytest.mark.parametrize('stage', ['loudness-calibration-1', 'verify-loudness'])
def test_multitrack_interruption_keeps_original_deadline_and_never_publishes(tmp_path, monkeypatch, boundary, stage):
    runtime, store, broker = _runtime(tmp_path)
    _, plan = fixture(tmp_path, store)
    cancellation = threading.Event()
    original = runtime.process_runner.run
    triggered = False

    def process(request, argv, **kwargs):
        nonlocal triggered
        result = original(request, argv, **kwargs)
        if not triggered and stage in request.workload_id:
            triggered = True
            if boundary == 'cancel':
                cancellation.set()
            else:
                kwargs['cancellation'].deadline_monotonic_ns = time.monotonic_ns() - 1
        return result

    monkeypatch.setattr(runtime.process_runner, 'run', process)
    result = runtime.submit(plan, operation_id='interrupted-two-track', owner_id='test',
                            idempotency_key='exact', request_cancellation=cancellation)
    assert triggered
    assert result.state == 'cancelled', result.failure
    assert not result.jobs[0].output_artifact_ids
    assert broker.snapshot()['active_count'] == 0
