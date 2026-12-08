import io
import json
import shutil
import wave

import pytest

from agent_rocko.audio_composition import composition_duration
from agent_rocko.finished_media_contracts import FinishedMediaPlan, compile_finished_media_arguments
from agent_rocko.product_artifacts import ProductArtifactConflict
from .test_finished_media_contracts import _runtime, _plan


def _tone(level):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as output:
        output.setnchannels(1); output.setsampwidth(2); output.setframerate(48000)
        output.writeframes(int(level).to_bytes(2, 'little', signed=True)*48000)
    return buffer.getvalue()


def _composition(first, second):
    raw = _plan(first).as_dict()
    raw.update(mode='audio_compose', trim={}, audio={}, composition={
        'crossfade_seconds':0.1, 'title':'Ordered test', 'segments':[
            {'artifact_id':first}, {'artifact_id':second,'start_seconds':0.25,'end_seconds':0.75,'gain_db':-6},
            {'artifact_id':first}]})
    return FinishedMediaPlan.from_dict(raw)


def test_composition_contract_keeps_order_but_deduplicates_parent_ownership():
    first, second = 'sha256:'+'a'*64, 'sha256:'+'b'*64
    plan = _composition(first, second)
    assert plan.parent_artifact_ids == (first, second)
    assert FinishedMediaPlan.from_dict(plan.as_dict()).plan_sha256 == plan.plan_sha256
    sources = {first:{'path':'first.wav','duration_seconds':1}, second:{'path':'second.wav','duration_seconds':1}}
    assert composition_duration(plan.composition, sources) == pytest.approx(2.3)
    arguments = compile_finished_media_arguments(plan, ffmpeg_executable='ffmpeg',input_path='first.wav',output_path='out.wav',
        input_duration_seconds=1,input_has_audio=True,input_has_video=False,composition_sources=sources)
    assert arguments.count('-i') == 3
    assert 'acrossfade=' in arguments[arguments.index('-filter_complex')+1]
    with pytest.raises(TypeError):
        plan.composition['segments'][0]['gain_db'] = 6
    invalid = plan.as_dict(); invalid['composition']['segments'][0]['artifact_id'] = second
    with pytest.raises(ValueError, match='first composition'):
        FinishedMediaPlan.from_dict(invalid)
    for changes in [{'crossfade_seconds':float('nan')}, {'segments':[{'artifact_id':first}]}, {'segments':[{'artifact_id':first,'path':'../file'},{'artifact_id':second}]}]:
        invalid = plan.as_dict(); invalid['composition'].update(changes)
        with pytest.raises(ValueError):
            FinishedMediaPlan.from_dict(invalid)
    sources[second]['duration_seconds'] = 0.6
    with pytest.raises(ValueError, match='trim exceeds'):
        composition_duration(plan.composition, sources)


def test_composition_retains_every_input_before_probe_even_on_failure(tmp_path):
    runtime, artifacts, _broker = _runtime(tmp_path)
    first = artifacts.put_bytes(_tone(4000), media_type='audio/wav', producer='composition-test')
    second = artifacts.put_bytes(_tone(12000), media_type='audio/wav', producer='composition-test')
    plan = _composition(first.artifact_id, second.artifact_id)
    def stop_at_probe(*_args, **_kwargs):
        for identity in plan.parent_artifact_ids:
            with pytest.raises(ProductArtifactConflict, match='referenced'):
                artifacts.delete(identity, confirmation=f'delete:{identity}')
        raise RuntimeError('controlled probe failure')
    runtime._probe = stop_at_probe
    # The probe is replaced, so FFmpeg never runs: stand-in files keep the analysis ready on hosts without it.
    for name in ('ffmpeg', 'ffprobe'):
        (tmp_path / name).write_bytes(b'stand-in')
        setattr(runtime, f'{name}_executable', str(tmp_path / name))
    failed = runtime.submit(plan,operation_id='compose-retention',owner_id='owner',idempotency_key='retention')
    assert failed.state == 'failed'
    for identity in plan.parent_artifact_ids:
        assert any(r.purpose=='finished_media_input' for r in artifacts.references(identity))


@pytest.mark.skipif(not shutil.which('ffmpeg') or not shutil.which('ffprobe'), reason='FFmpeg unavailable')
def test_real_composition_preserves_order_gain_duration_lineage_and_replays_without_work(tmp_path):
    runtime, artifacts, broker = _runtime(tmp_path)
    first = artifacts.put_bytes(_tone(4000), media_type='audio/wav', producer='composition-test')
    second = artifacts.put_bytes(_tone(12000), media_type='audio/wav', producer='composition-test')
    plan = _composition(first.artifact_id, second.artifact_id)
    analysis = runtime.analyze(plan)
    assert len(analysis['inputs']) == 2 and analysis['execution_ready']
    done = runtime.submit(plan, operation_id='compose-real',owner_id='owner',idempotency_key='compose')
    assert done.state == 'completed', done.as_dict()
    output_id, receipt_id = done.jobs[0].output_artifact_ids
    output = artifacts.verify(output_id)
    assert set(output.parent_artifact_ids) == {first.artifact_id, second.artifact_id}
    with wave.open(io.BytesIO(b''.join(artifacts.iter_range(output_id))), 'rb') as stream:
        assert stream.getnframes()/stream.getframerate() == pytest.approx(2.3,abs=0.01)
        assert stream.getnchannels() == plan.output['channels'] and stream.getsampwidth() == 2
        for seconds, expected in [(0.4,4000),(1.15,12000*10**(-6/20)),(1.8,4000)]:
            stream.setpos(int(seconds*stream.getframerate()))
            sample = int.from_bytes(stream.readframes(1)[:2], 'little', signed=True)
            assert sample == pytest.approx(expected, abs=8)
    receipt = json.loads(b''.join(artifacts.iter_range(receipt_id)))
    assert receipt['validation']['valid'] and len(receipt['inputs']) == 2
    assert len(receipt['composition_probes']) == 2 and len(receipt['probe_processes']) == 3
    assert broker.snapshot()['active_count'] == 0
    for identity in (first.artifact_id, second.artifact_id):
        assert any(r.purpose == 'finished_media_input' and r.owner_id == 'compose-real' for r in artifacts.references(identity))
    assert runtime.submit(plan,operation_id='compose-real',owner_id='owner',idempotency_key='compose').as_dict() == done.as_dict()
    assert artifacts.verify(first.artifact_id).sha256 == first.sha256
