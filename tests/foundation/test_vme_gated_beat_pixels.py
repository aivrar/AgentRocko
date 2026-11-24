"""Small real renders verify independent donor gates without lossy encoding."""
import shutil
import subprocess
import hashlib

import pytest

from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan
from agent_rocko.vme_project_store import empty_vme_project
from vme_core.manual_beat_reactors import ManualBeatReactorError, compile_manual_beat_reactor_plan


TARGETS = ['blur.strength', 'grain.strength', 'scanlines.line_opacity', 'pixelate.strength', 'glow.strength']


def project_for(target):
    project = empty_vme_project()
    project['output'].update(width=64, height=64, fps=20, threads=1)
    clip = {'id':'image', 'type':'image', 'media_id':'image', 'track':0,
            'timeline_start':0, 'duration':1, 'beat_sources':[], 'beat_reactors':[]}
    for index, offset in enumerate((0, .5)):
        identity = f'pulse-{index}'
        clip['beat_sources'].append({'id':identity,'mode':'manual_bpm','bpm':60,'offset':offset})
        clip['beat_reactors'].append({
            'id':identity,'source_id':identity,'scope':'clip',
            'response':{'attack':.05,'release':.15},
            'targets':[{'property':target,'base':0,'amount':1,'min':0,
                        'max':.65 if target == 'scanlines.line_opacity' else 1.4,
                        'mix_mode':'override'}],
        })
    project['timeline']['clips'] = [clip]
    return project


@pytest.mark.parametrize('target', TARGETS)
def test_gated_beat_pixels_follow_each_pulse_and_return_to_baseline(tmp_path, target):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        pytest.skip('FFmpeg is not installed')
    # A stable textured image exposes blur/pixelation as well as grain/grid/glow.
    pixels = bytes(channel for y in range(64) for x in range(64)
                   for channel in [80 + 48 * ((x // 4 + y // 4) % 2)] * 3)
    source = tmp_path/'source.ppm'
    source.write_bytes(b'P6\n64 64\n255\n'+pixels)
    project = project_for(target)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    project['media_bin'] = [{'media_id':'image','artifact_id':'sha256:'+digest,
                             'sha256':digest,'size_bytes':source.stat().st_size,
                             'media_type':'image/x-portable-pixmap'}]
    output = tmp_path/'gated.mp4'
    plan = compile_vme_ffmpeg_plan(project, source_paths={'image':source},
        probes={'image':VmeMediaProbe(artifact_id='sha256:'+digest, has_video=True, has_audio=False,
                                     width=64,height=64,duration_seconds=None,fps=None)},
        output_path=output,ffmpeg_executable=ffmpeg)
    # Keep production mapping, using lossless encoding so compression noise does
    # not obscure whether a gated effect is active or inactive.
    arguments = list(plan.arguments[:-1]) + ['-crf','0',str(output)]
    result = subprocess.run(arguments,capture_output=True,timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors='replace')[-2500:]
    result = subprocess.run([ffmpeg,'-hide_banner','-nostdin','-loglevel','error','-threads','1',
                             '-i',str(output),'-pix_fmt','rgb24','-f','rawvideo','pipe:1'],
                            capture_output=True,timeout=20)
    assert result.returncode == 0, result.stderr.decode(errors='replace')[-2500:]
    frame_bytes = len(pixels)
    assert len(result.stdout) == frame_bytes * 20
    def frame(index):
        return result.stdout[index*frame_bytes:(index+1)*frame_bytes]
    baseline = frame(6)
    def difference(index):
        return sum(abs(a-b) for a,b in zip(frame(index),baseline)) / frame_bytes
    assert difference(2) > .5, (target, difference(2))
    assert difference(12) > .5, (target, difference(12))
    assert difference(18) < .1, (target, difference(18))


@pytest.mark.parametrize('target', TARGETS)
def test_gated_beat_targets_reject_scalar_combination_and_preserve_exact_maximum(target):
    project = project_for(target)
    clip = project['timeline']['clips'][0]
    clip['beat_reactors'][0]['targets'][0]['max'] = .3
    plan = compile_manual_beat_reactor_plan(project['timeline'],[clip],[0.0],[1.0])
    expressions = plan.projection(0).expressions
    assert [item.maximum for item in expressions] == [.3, .65 if target == 'scanlines.line_opacity' else 1.4]
    assert expressions[0].local_enable_expression != expressions[1].local_enable_expression
    clip['beat_reactors'][0]['targets'][0]['mix_mode'] = 'add'
    with pytest.raises(ManualBeatReactorError,match='mix_mode must be override'):
        compile_manual_beat_reactor_plan(project['timeline'],[clip],[0.0],[1.0])
