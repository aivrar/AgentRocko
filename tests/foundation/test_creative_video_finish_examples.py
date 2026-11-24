"""Published creative workflow and mix examples reach real admission/rendering."""
from copy import deepcopy

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan
from .test_orchestration_workflow import _Scenario
from .test_vme_application_services import _insert_audio_clip, _runtime
from .test_vme_layers import _apply, _image


def example(name):
    return deepcopy(next(e['payload'] for e in load_api_examples()['examples'] if e['id'] == name))


def test_music_video_review_example_preflights_without_granting_project_tools(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    payload = example('vme-music-video-review-workflow')
    for row in payload['workloads']:
        row['capsule_id'] = 'workflow-wa' if row['role'] == 'worker' else 'workflow-ra'
    preview = scenario.controller.preview_context(owner_capsule_id='rocko',
        workloads=payload['workloads'], policy=payload['policy'])
    assert preview['provider_called'] is preview['workflow_created'] is False
    assert scenario.worker.requests == scenario.reviewer.requests == []
    assert 'Independently load' not in payload['workloads'][1]['prompt']
    assert 'native_project.record' in payload['workloads'][0]['prompt']
    assert 'native_project.record' in payload['workloads'][1]['prompt']
    assert 'native_project.reference.artifact.sha256' in payload['workloads'][1]['prompt']
    assert payload['project_evidence']['revision'] >= 1
    assert payload['project_evidence']['project']
    created = scenario.controller.create(workflow_id='example-review', owner_capsule_id='rocko',
        workloads=payload['workloads'], policy=payload['policy'], command_id='example-review-create')
    assert not created['has_run_request']
    assert scenario.worker.requests == scenario.reviewer.requests == []


def test_music_mix_example_is_previewable_idempotent_and_compiles_native_normalization(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _insert_audio_clip(projects, artifacts, bindings, context)
    _image(artifacts, projects, bindings, context, 'still', 0)
    before = projects.load_current()
    payload = example('vme-timeline-normalize-music')
    payload.pop('expected_revision')
    payload.update(project={'kind':'current'}, expected_change_token=before['change_token'])
    commands = payload['command']['commands']
    commands[0]['clip_id'] = 'beat-audio-clip'
    commands[1]['track'] = 1
    bindings['vme.timeline'].handler(context, {**payload, 'action':'preview'})
    assert projects.load_current() == before
    result = bindings['vme.timeline'].handler(context, payload)
    assert bindings['vme.timeline'].handler(context, payload) == result
    after = projects.load_current()['project']
    track = next(t for t in after['timeline']['tracks'] if t['track']==1)
    assert track['normalize'] is True and track['normalize_target']==-16
    assert next(c for c in after['timeline']['clips'] if c['id']=='beat-audio-clip')['volume']==1
    assert after['media_bin'] == before['project']['media_bin']
    sources, probes = {}, {}
    for media in after['media_bin']:
        manifest, path = artifacts.resolve_verified_path(media['artifact_id'])
        audio = media['media_id']=='beat-audio-media'
        sources[media['media_id']] = path
        probes[media['media_id']] = VmeMediaProbe(manifest.artifact_id, not audio, audio,
            0 if audio else 32, 0 if audio else 32, 4.0 if audio else None, None)
    plan = compile_vme_ffmpeg_plan(after, source_paths=sources, probes=probes,
        output_path=tmp_path/'not-rendered.mp4')
    assert 'loudnorm=I=-16.00:TP=-1.5:LRA=11' in plan.filter_complex
    _apply(projects, bindings, context, result['inverse'], 'undo-normalization')
    restored = projects.load_current()['project']
    assert restored['timeline'] == before['project']['timeline']
    assert restored['media_bin'] == before['project']['media_bin']
