"""Pre-render review exposes fast subtitles without rewriting speech or captions."""
import pytest

from .test_creator_production import act, finish, production


@pytest.mark.parametrize('text,expect_warning', [('x'*30, True), ('x'*18, False), ('Hello', False)])
def test_subtitle_speed_is_reported_in_full_and_compact_review(tmp_path, text, expect_warning):
    runtime, provider, _, render, _, context, request = production(tmp_path)
    provider.srt = runtime.authority.artifacts.put_bytes(
        ('1\n00:00:00,000 --> 00:00:00,900\n'+text+'\n').encode(),
        media_type='application/x-subrip', producer='agent-rocko.tts',
        metadata={'artifact_kind': 'captions'}, parent_artifact_ids=(provider.audio.artifact_id,))
    try:
        runtime.start(context, request)
        result = finish(runtime, context)
        assert result['state'] == 'awaiting_review'
        warnings = result['review']['warnings']
        matches = [w for w in warnings if 'characters/s' in w]
        assert bool(matches) is expect_warning
        if expect_warning:
            assert '20 characters/s' in matches[0] and '33.33' in matches[0]
            assert 'transcription accuracy' in matches[0]
        assert act(runtime, context, 'status', summary=True)['review']['warnings'] == warnings
        clips = runtime.authority.load(result['project'])['project']['timeline']['clips']
        subtitles = [c for c in clips if c.get('source') == 'subtitle']
        assert len(subtitles) == 2
        assert [(c['text'], c['duration']) for c in subtitles] == [(text, .9)]*2
        assert [c['timeline_start'] for c in subtitles] == [0, 3]
        assert not render.calls and len(provider.jobs) == 2
        assert runtime.start(context, request)['review_token'] == result['review_token']
        assert len(provider.jobs) == 2, 'Review warnings never regenerate speech'
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
