"""A discoverable native short-copy repair reaches revision-safe editor commands."""
from copy import deepcopy
import hashlib
import json

import pytest

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceError
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_execution_authorization import TaskExecutionAuthorization, _context_text, _POLICY_VERSION
from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, VmeSourceDurationError, compile_vme_ffmpeg_plan
from .test_orchestration_workflow import _Scenario
from .test_vme_application_services import _insert_audio_clip, _runtime
from .test_vme_layers import _apply


@pytest.mark.parametrize('version', [13, 14])
def test_preexisting_full_auto_recipes_remain_byte_exact(version):
    assert hashlib.sha256(_context_text(32, version).encode()).hexdigest() == (
        '95621193236a5f2d289ad3823f480b7d2378b53a60070ebc96a6abbf6f4b4c20')


def test_new_grant_explains_native_copy_commands_and_host_satisfied_approval(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    authority = TaskExecutionAuthorization(runtime)
    user = ApplicationPrincipal.internal('user', ('orchestrators:chat',))
    arguments = dict(capsule_id='rocko', request_id='copy-scene', prompt='Finish my saved story.',
                     options={'mode': 'full_auto', 'max_effects': 3})
    original = authority.grant(user, **arguments)
    assert authority.grant(user, **arguments) == original
    capsule = scenario.fabric._chat_capsule('rocko')
    assert authority._records(capsule, 'copy-scene')[0].payload['policy_version'] == _POLICY_VERSION
    text = authority.context_suffix(capsule, 'copy-scene')
    assert text == _context_text(3, _POLICY_VERSION)
    # Source189: a new grant carries the pointer; these recipes are in the guide read.
    from agent_rocko.task_execution_authorization import creative_recipe_guide
    guide = creative_recipe_guide()
    assert '{"action":"guide","guide_id":"creative-recipes"}' in text
    assert 'vme-timeline-short-source-repeat' in guide
    assert 'vme-timeline-transition-pair-repair' in guide
    assert 'matching eligible finite Full auto grant can satisfy' in guide
    assert 'changed checkpoints' in guide
    assert 'an awaiting-review checkpoint is not a promised model continuation' not in text
    assert len((scenario.fabric._capsule_system_context(capsule) + text).encode()) <= 32 * 1024


def test_short_source_example_preserves_other_media_compiles_and_undoes_exactly(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _insert_audio_clip(projects, artifacts, bindings, context)
    payload = deepcopy(next(e['payload'] for e in load_api_examples()['examples']
                            if e['id'] == 'vme-timeline-short-source-repeat'))
    assert len(json.dumps(payload, separators=(',', ':'))) < 4096
    template = deepcopy(payload['command']['commands'][1]['clip'])
    template.update(id='scene-1', timeline_start=0.0, duration=2.5, in_time=0.0, out_time=2.5)
    template['keyframes'] = [{'property': 'transform.scale', 'points': [
        {'time': 0.0, 'value': 1.0, 'ease': 'linear'},
        {'time': 2.5, 'value': 1.1, 'ease': 'linear'}]}]
    visual = artifacts.put_bytes(b'controlled-video-fixture', media_type='video/mp4', producer='test')
    _apply(projects, bindings, context, {'type': 'insert_artifact_clip', 'artifact_id': visual.artifact_id,
        'media_id': 'short-boat-media', 'clip': template}, 'saved-short-video')
    _apply(projects, bindings, context, {'type': 'add_clip', 'clip': {
        'id': 'spoken-caption', 'type': 'text', 'track': 2, 'timeline_start': 0.25,
        'duration': 2.0, 'text': 'A small boat crosses the pond.'}}, 'saved-caption')
    before = projects.load_current()
    sources, probes = {}, {}
    for media in before['project']['media_bin']:
        manifest, path = artifacts.resolve_verified_path(media['artifact_id'])
        audio = media['media_id'] == 'beat-audio-media'
        sources[media['media_id']] = path
        probes[media['media_id']] = VmeMediaProbe(manifest.artifact_id, not audio, audio,
            0 if audio else 32, 0 if audio else 32, 4.0 if audio else 1.0, None if audio else 16.0)
    with pytest.raises(VmeSourceDurationError):
        compile_vme_ffmpeg_plan(before['project'], source_paths=sources, probes=probes,
                               output_path=tmp_path / 'not-rendered.mp4')
    payload.pop('expected_revision')
    payload.update(project={'kind': 'current'}, expected_change_token=before['change_token'])
    preview = bindings['vme.timeline'].handler(context, {**payload, 'action': 'preview'})
    assert preview['affected_entity_ids'] == ['scene-1', 'scene-1-repeat-2', 'scene-1-repeat-3']
    assert projects.load_current() == before
    result = bindings['vme.timeline'].handler(context, payload)
    assert bindings['vme.timeline'].handler(context, payload) == result
    after = projects.load_current()['project']
    videos = [c for c in after['timeline']['clips'] if c['type'] == 'video']
    assert [(c['timeline_start'], c['out_time'] - c['in_time']) for c in videos] == [
        (0.0, 1.0), (1.0, 1.0), (2.0, 0.5)]
    for clip in videos:
        assert clip['effects'] == template['effects']
        assert clip['transform'] == template['transform']
    assert [c for c in after['timeline']['clips'] if c['type'] != 'video'] == [
        c for c in before['project']['timeline']['clips'] if c['type'] != 'video']
    assert after['media_bin'] == before['project']['media_bin']
    plan = compile_vme_ffmpeg_plan(after, source_paths=sources, probes=probes,
                                 output_path=tmp_path / 'not-rendered.mp4')
    assert plan.duration_seconds >= 2.5
    with pytest.raises(ApplicationServiceError):
        bindings['vme.timeline'].handler(context, {**payload, 'command_id': 'stale-next-edit',
            'idempotency_key': 'stale-next-edit'})
    _apply(projects, bindings, context, result['inverse'], 'undo-short-copies')
    restored = projects.load_current()['project']
    assert restored['timeline'] == before['project']['timeline']
    assert restored['media_bin'] == before['project']['media_bin']
