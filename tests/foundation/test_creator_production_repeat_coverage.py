"""Short visual repeats cover a scene without weakening narration boundaries."""
from copy import deepcopy

import pytest

from agent_rocko.creator_production import _narration_timing_warnings, _subtitle_readability_warnings
from .test_creator_production import production, finish, act


def _scene():
    prepared = {'script_ids': ['voice-source'], 'plan': {'production': {'shots': [
        {'id': 'scene', 'narration': 'A boat crosses the pond.'},
        {'id': 'next-scene', 'narration': ''},
    ]}}}
    visual = {'id': 'scene', 'type': 'video', 'track': 0, 'timeline_start': 0,
              'duration': 1, 'in_time': 0, 'out_time': 1}
    clips = [visual, {**visual, 'id': 'arbitrary-copy-name', 'timeline_start': 1},
             {**visual, 'id': 'next-scene', 'timeline_start': 2},
             {'id': 'voice', 'type': 'audio', 'track': 1, 'source': 'tts',
              'source_clip_id': 'voice-source', 'timeline_start': 0, 'duration': 2}]
    return {'timeline': {'clips': clips}}, prepared


def test_short_repeat_is_full_scene_coverage_without_name_inference():
    project, prepared = _scene()
    assert _narration_timing_warnings(project, prepared) == []


@pytest.mark.parametrize('range_fields, nominal, expected_fast', [
    ({'in_time': 0, 'out_time': 1}, 0.1, False),
    ({'start': 0, 'end': 0.1}, 10, True),
    ({'end': 1}, None, False),
])
def test_subtitle_readability_uses_rendered_range_not_nominal_duration(range_fields, nominal, expected_fast):
    caption = {'id': 'caption', 'type': 'text', 'source': 'subtitle',
               'text': 'Fifteen letters', **range_fields}
    if nominal is not None:
        caption['duration'] = nominal
    warnings = _subtitle_readability_warnings({'timeline': {'clips': [caption]}})
    assert bool(warnings) is expected_fast
    if expected_fast:
        assert '150.00 characters/s' in warnings[0]
        assert 'does not verify transcription accuracy or speech alignment' in warnings[0]


@pytest.mark.parametrize('range_fields', [
    {'start': 0.5, 'out_time': 1, 'duration': 1},
    {'in_time': 0.5, 'end': 1, 'duration': 1},
    {'start': 0.5, 'end': 1, 'duration': 1},
])
def test_legacy_trim_aliases_cannot_overstate_visual_coverage(range_fields):
    project, prepared = _scene()
    piece = project['timeline']['clips'][1]
    for field in ('in_time', 'out_time', 'duration'):
        piece.pop(field, None)
    piece.update(range_fields)
    assert any('exceeds its scene' in w for w in _narration_timing_warnings(project, prepared))


def test_end_only_repeat_uses_actual_range_without_duration_key():
    project, prepared = _scene()
    piece = project['timeline']['clips'][1]
    for field in ('in_time', 'out_time', 'duration'):
        piece.pop(field)
    piece.update(start=0, end=1)
    assert _narration_timing_warnings(project, prepared) == []


def test_trimmed_narration_and_caption_bounds_match_rendered_lengths():
    project, prepared = _scene()
    audio = project['timeline']['clips'][-1]
    audio.update(out_time=2.5)
    assert any('exceeds its scene' in w for w in _narration_timing_warnings(project, prepared))
    audio.update(duration=10, start=1, end=3)
    audio.pop('out_time')
    assert _narration_timing_warnings(project, prepared) == []
    caption = {'id': 'caption', 'type': 'text', 'source': 'subtitle',
               'source_clip_id': 'voice-source', 'timeline_start': 1.8, 'duration': 0.1, 'end': 1}
    project['timeline']['clips'].append(caption)
    assert any('caption' in w for w in _narration_timing_warnings(project, prepared))
    caption.update(duration=100, end=0.1)
    assert _narration_timing_warnings(project, prepared) == []


@pytest.mark.parametrize('change', ['gap', 'other-track', 'next-scene', 'trimmed-source', 'caption'])
def test_repeats_do_not_hide_gaps_other_tracks_next_scenes_or_caption_overruns(change):
    project, prepared = _scene()
    clips = project['timeline']['clips']
    if change == 'gap':
        clips[1]['timeline_start'] = 1.1
    elif change == 'other-track':
        clips[1]['track'] = 3
    elif change == 'next-scene':
        clips[-1]['duration'] = 2.5
    elif change == 'trimmed-source':
        clips[1]['out_time'] = 0.5  # stale duration cannot overstate actual coverage
    else:
        clips.append({'id': 'caption', 'type': 'text', 'source': 'subtitle',
                      'source_clip_id': 'voice-source', 'timeline_start': 1.8, 'duration': 1})
    warnings = _narration_timing_warnings(project, prepared)
    assert any(('caption' if change == 'caption' else 'exceeds its scene') in w for w in warnings)


def test_saved_repeat_project_resume_and_approval_reuse_audio(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    try:
        runtime.start(context, request)
        initial = finish(runtime, context)
        current = runtime.authority.load(initial['project'])
        clips = current['project']['timeline']['clips']
        commands = []
        for name in ['shot-01', 'shot-02']:
            original = next(c for c in clips if c['id'] == name)
            repeat = deepcopy(original)
            repeat.update(id=name+'-copy', timeline_start=original['timeline_start']+0.1,
                          duration=original['duration']-0.1, in_time=0, out_time=original['duration']-0.1)
            commands.extend([{'type': 'update_clip', 'clip_id': name, 'patch': {'duration': 0.1, 'out_time': 0.1}},
                             {'type': 'add_clip', 'clip': repeat}])
        runtime.speech.timeline.handler(context, {'action': 'apply', 'project': initial['project'],
            'expected_revision': current['revision'], 'command_id': 'short-copies',
            'idempotency_key': 'short-copies', 'command': {'type': 'compound', 'commands': commands}})
        act(runtime, context, 'resume')
        fresh = finish(runtime, context)
        assert fresh['review_token'] != initial['review_token']
        assert not any('Narration timing' in w for w in fresh['review']['warnings'])
        act(runtime, context, 'approve', expected_review_token=fresh['review_token'])
        assert finish(runtime, context)['state'] == 'completed'
        assert len(provider.jobs) == 2 and len(render.calls) == 1
        assert manager.workers == {manager.shared}
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
