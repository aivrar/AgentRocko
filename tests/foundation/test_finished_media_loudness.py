"""Actual encoded loudness, truthful targets and bounded native cancellation."""
import io
import json
import math
import shutil
import threading
import time
import wave

import pytest

from agent_rocko.finished_media_contracts import FinishedMediaPlan, compile_finished_media_arguments
from agent_rocko.finished_media_loudness import (
    normalization_arguments, normalization_validation, read_normalization_statistics,
)
from .test_finished_media_contracts import _plan, _runtime


def plan(identity=None):
    value=_plan(identity).as_dict()
    value['trim']={}
    value['audio']={'target_lufs':-16, 'true_peak_db':-1.5, 'loudness_range_lu':11}
    value['output'].update(sample_rate_hz=48000,channels=1)
    return FinishedMediaPlan.from_dict(value)


def arguments(value):
    return compile_finished_media_arguments(value,ffmpeg_executable='ffmpeg',input_path='/managed/input',
        output_path='/managed/output.wav',input_duration_seconds=8,input_has_audio=True,input_has_video=False)


def wav(silent=False, amplitude=4000):
    buf=io.BytesIO()
    with wave.open(buf,'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(b''.join(int(0 if silent else amplitude*math.sin(2*math.pi*440*i/16000)).to_bytes(
            2,'little',signed=True) for i in range(128000)))
    return buf.getvalue()


def test_master_target_is_after_gain_tempo_and_eq():
    value=plan().as_dict()
    value['audio'].update(tempo=1.2,pitch_policy='preserve_pitch',
        equalizer=[dict(frequency_hz=440,width_q=1,gain_db=6)])
    argv=arguments(FinishedMediaPlan.from_dict(value))
    filters=argv[argv.index('-af')+1]
    assert filters.rsplit(',',1)[-1].startswith('loudnorm=')


def test_report_handles_silence_without_claiming_normalization(tmp_path):
    p=tmp_path/'silence.log'
    p.write_text(json.dumps(dict(input_i='-inf',input_tp='-inf',input_lra='0.00',
        input_thresh='-70.00',target_offset='inf')))
    assert read_normalization_statistics(p) is None
    verdict=normalization_validation(plan().audio,dict(integrated_lufs=None,true_peak_dbtp=None),1)
    assert verdict['all_targets_met'] is False


@pytest.mark.parametrize('bad', ['0:anull', float('nan'), True])
def test_native_measurement_cannot_be_filter_syntax(bad):
    stats=dict(input_i=bad,input_tp=-2,input_lra=11,input_thresh=-30)
    with pytest.raises(ValueError,match='measurement'):
        normalization_arguments(arguments(plan()),stats,offset=0)


def test_bounded_report_rejects_missing_duplicate_and_oversized_data(tmp_path):
    p=tmp_path/'log'
    for body in ('no report','{"input_i":"-16"}\n{"input_i":"-16"}', 'x'*(1024*1024+1)):
        p.write_text(body)
        with pytest.raises(ValueError):
            read_normalization_statistics(p)


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='requires installed native media tools')
@pytest.mark.parametrize('silent',[False,True])
def test_real_normalization_measures_encoded_bytes_and_exact_replay(tmp_path,silent):
    runtime,store,broker=_runtime(tmp_path)
    source=store.put_bytes(wav(silent),media_type='audio/wav',producer='test',operation_id='source',job_id='source',provenance={})
    value=plan(source.artifact_id)
    result=runtime.submit(value,operation_id='normalized',owner_id='test-owner',idempotency_key='exact')
    assert result.state=='completed',result.failure
    verdict=result.final_receipt['loudness_normalization']
    measured=verdict['encoded_output_measurement']
    assert verdict['integrated_target_met'] is (not silent)
    if not silent:
        assert abs(measured['integrated_lufs']+16)<=1
        assert measured['true_peak_dbtp']<=-1.5
        assert verdict['calibration_passes']==2
    else:
        # EBU R128 represents the gated silence floor as -70; peak is unknown.
        assert measured['integrated_lufs'] <= -69.9
        assert measured['true_peak_dbtp'] is None
    assert runtime.submit(value,operation_id='normalized',owner_id='test-owner',idempotency_key='exact').as_dict()==result.as_dict()
    assert broker.snapshot()['active_count']==0


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='requires installed native media tools')
@pytest.mark.parametrize('boundary',['cancel','deadline'])
def test_calibration_cancellation_or_deadline_cannot_start_encode(tmp_path,monkeypatch,boundary):
    runtime,store,broker=_runtime(tmp_path)
    source=store.put_bytes(wav(),media_type='audio/wav',producer='test',operation_id='source',job_id='source',provenance={})
    cancel=threading.Event()
    original=runtime.process_runner.run
    stages=[]
    def run(request,argv,**kwargs):
        stages.append(request.workload_id)
        result=original(request,argv,**kwargs)
        if 'loudness-calibration-0' in request.workload_id:
            if boundary=='cancel':
                cancel.set()
            else:
                kwargs['cancellation'].deadline_monotonic_ns=time.monotonic_ns()-1
        return result
    monkeypatch.setattr(runtime.process_runner,'run',run)
    result=runtime.submit(plan(source.artifact_id),operation_id='cancelled-normalization',
        owner_id='test-owner',idempotency_key='exact',request_cancellation=cancel)
    assert result.state=='cancelled',result.failure
    assert not any('/transcode/' in stage for stage in stages)
    assert not result.jobs[0].output_artifact_ids
    assert broker.snapshot()['active_count']==0


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'),reason='requires installed native media tools')
def test_negative_limiter_ceiling_has_no_makeup_gain_or_timing_shift(tmp_path):
    runtime,store,broker=_runtime(tmp_path)
    source=store.put_bytes(wav(amplitude=30000),media_type='audio/wav',producer='test')
    value=plan(source.artifact_id).as_dict()
    value['audio']={'limiter_db':-6}
    result=runtime.submit(FinishedMediaPlan.from_dict(value),operation_id='limited',
        owner_id='test-owner',idempotency_key='limited')
    assert result.state=='completed',result.failure
    _,path=store.resolve_verified_path(result.final_receipt['output_artifact_id'])
    with wave.open(str(path),'rb') as stream:
        assert stream.getnframes()/stream.getframerate()==pytest.approx(8,abs=0.01)
        samples=stream.readframes(stream.getnframes())
    peak=max(abs(int.from_bytes(samples[i:i+2],'little',signed=True)) for i in range(0,len(samples),2))
    assert peak/32768 <= 10**(-6/20)+0.002
    assert broker.snapshot()['active_count']==0
