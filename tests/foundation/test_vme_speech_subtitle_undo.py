"""Generated caption lineage/layout survive import and its durable inverse."""
from copy import deepcopy

import pytest

from agent_rocko.vme_subtitles import build_subtitle_clips, normalize_subtitle_cues, normalize_subtitle_clip, VmeSubtitleError
from tests.foundation.test_vme_subtitles import _runtime, _payload


def apply(projects, binding, context, command, identity):
    return binding.handler(context, dict(action='apply', project={'kind':'current'},
        expected_change_token=projects.load_current()['change_token'], command_id=identity,
        idempotency_key=identity, command=command))


@pytest.mark.parametrize('replace', [False, True], ids=['append', 'replace'])
def test_generated_subtitle_import_and_undo_preserve_full_metadata_order_and_line_breaks(tmp_path, replace):
    projects, authority, binding, context = _runtime(tmp_path)
    captions = build_subtitle_clips(normalize_subtitle_cues([
        {'start':0, 'end':2, 'text':'First caption.'},
        {'start':3, 'end':5, 'text':'Second caption.'}]),
        track=2, start_offset_seconds=0, text_style={}, identity_namespace='a'*16)
    for index, caption in enumerate(captions):
        clip = dict(caption, source_clip_id=f'production-script-{index}', speech_batch_id='production-speech-test')
        clip['text'] = clip['text'].replace(' ', '\n')
        apply(projects, binding, context, {'type':'add_clip','clip':clip}, f'add-speech-{index}')
        if index == 0:
            apply(projects, binding, context, {'type':'add_clip','clip':{
                'id':'unrelated-title','type':'text','track':2,'timeline_start':6,'duration':2,'text':'Keep me'}}, 'add-title')
    original = deepcopy(authority.load({'kind':'current'})['project'])
    result = binding.handler(context, _payload(projects, command_id='import-after-speech',
        cues=[{'start':8,'end':9,'text':'Appended caption.'}], replace_existing=replace))
    edited = authority.load({'kind':'current'})['project']
    if not replace:
        assert edited['timeline']['clips'][-1]['text'] == 'Appended caption.'
        retained = {c['id']:c for c in edited['timeline']['clips']}
        assert all(retained[c['id']] == c for c in original['timeline']['clips'])
    else:
        assert [c['text'] for c in edited['timeline']['clips']] == ['Keep me','Appended caption.']
    apply(projects, binding, context, result['inverse'], 'undo-import')
    restored = authority.load({'kind':'current'})['project']
    assert restored == original


@pytest.mark.parametrize('patch', [
    {'source_clip_id':'../private'}, {'speech_batch_id':False},
    {'source_clip_id':'x'*97}, {'speech_batch_id':'x'*161}, {'private_path':'/private'},
])
def test_subtitle_lineage_is_bounded_metadata_not_a_path(patch):
    clip = dict(build_subtitle_clips(normalize_subtitle_cues([{'start':0,'end':1,'text':'Word'}]),
        track=2, start_offset_seconds=0, text_style={}, identity_namespace='b'*16)[0], **patch)
    with pytest.raises(VmeSubtitleError):
        normalize_subtitle_clip(clip, track=2, index=0)
