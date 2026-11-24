"""Published color-card setup/compile/submit examples reach the real services."""
import copy

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.product_application_services import build_core_product_application_services
from agent_rocko.product_artifacts import ProductArtifactStore

from .test_comfy_api import _server
from .test_comfy_workflow_runtime import _runtime


def test_published_color_card_examples_plan_compile_and_submit_exactly_once(tmp_path, monkeypatch):
    examples = {row['id']: row['payload'] for row in load_api_examples()['examples']}
    schemas = {
        'EmptyImage': {
            'input': {'required': {
                'width': ['INT', {'min':16, 'max':16384}],
                'height': ['INT', {'min':16, 'max':16384}],
                'batch_size': ['INT', {'min':1, 'max':4096}],
                'color': ['INT', {'min':0, 'max':0xFFFFFF}]}},
            'output': ['IMAGE'], 'output_name': ['IMAGE']},
        'SaveImage': {
            'input': {'required': {'images':['IMAGE', {}], 'filename_prefix':['STRING', {}]}},
            'output': [], 'output_node': True},
    }
    monkeypatch.setattr(ComfyPrivateApiClient, 'object_info', lambda _self: copy.deepcopy(schemas))
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        context = ApplicationServiceContext('color-cards', ApplicationPrincipal.internal(
            'operator-one', ('comfy:manage', 'comfy:invoke')))
        setup = copy.deepcopy(examples['comfy-private-start'])
        setup['dry_run'] = True
        planned = registry.invoke('comfy.manage', context, setup)
        assert planned.ok, planned.as_dict()
        assert planned.result['starts_process'] is False
        assert planned.result['requires_h2'] is False
        compiled = registry.invoke('comfy.workflows', context, examples['comfy-symbolic-compile'])
        assert compiled.ok, compiled.as_dict()
        assert state.prompt_count == 0, 'planning and compilation never submit work'
        request = copy.deepcopy(examples['comfy-workflow-submit'])
        assert request['plan'] == examples['comfy-symbolic-compile']['plan']
        request['instance_id'] = runtime.instances.instance.instance_id
        state.expected_prompt = copy.deepcopy(compiled.as_dict()['result']['workflow'])
        first = registry.invoke('comfy.workflows', context, request)
        assert first.ok, first.as_dict()
        repeat = registry.invoke('comfy.workflows', context, request)
        assert repeat.as_dict()['result'] == first.as_dict()['result']
        assert state.prompt_count == 1
        # A live completion must be collected through the published status action,
        # without resubmitting the compiled graph or generating a second image.
        state.history['prompt-runtime'] = {
            'status': {'completed': True, 'status_str': 'success', 'messages': []},
            'outputs': {'2': {'images': [{'filename': 'fixture.png', 'subfolder': '', 'type': 'output'}]}},
        }
        collection = copy.deepcopy(examples['comfy-workflow-status'])
        collection['operation_id'] = request['operation_id']
        collected = registry.invoke('comfy.workflows', context, collection)
        assert collected.ok, collected.as_dict()
        operation = collected.as_dict()['result']['operation']
        assert operation['state'] == 'completed'
        assert operation['jobs'][0]['output_artifact_ids']
        assert registry.invoke('comfy.workflows', context, collection).ok
        assert state.prompt_count == 1


def test_library_example_finds_media_without_private_curation_or_effects(tmp_path):
    store = ProductArtifactStore(tmp_path / 'media')
    image = store.put_bytes(b'card', media_type='image/png', producer='agent-rocko.comfy')
    music = store.put_bytes(b'music', media_type='audio/wav', producer='agent-rocko.music')
    registry = build_core_product_application_services(lambda: {'status': 'ready'}, artifact_store=store)
    context = ApplicationServiceContext('media-discovery', ApplicationPrincipal.internal(
        'capsule/rocko', ('artifacts:read',)))
    before = registry.invoke('artifacts.read', context, {'limit': 12}).as_dict()['result']
    assert before['entries'] == []
    example = next(row for row in load_api_examples()['examples'] if row['id'] == 'artifact-media-page')
    payload = dict(example['query'], limit=int(example['query']['limit']))
    listed = registry.invoke('artifacts.read', context, payload)
    assert listed.ok, listed.as_dict()
    assert [row['artifact_id'] for row in listed.as_dict()['result']['artifacts']] == [music.artifact_id]
    assert image.artifact_id != music.artifact_id
    assert registry.invoke('artifacts.read', context, {'limit': 12}).as_dict()['result'] == before


def test_timeline_repair_example_previews_replays_and_undoes_one_revision(tmp_path):
    from .test_vme_application_services import _runtime

    projects, _artifacts, authority, bindings, context = _runtime(tmp_path)
    document = projects.load_current()['project']
    document['timeline']['clips'] = [
        {'id': 'scene-1', 'type': 'text', 'track': 2, 'text': 'Scene',
         'timeline_start': 0, 'duration': 5},
        {'id': 'speech-2', 'type': 'text', 'track': 2, 'text': 'Script',
         'timeline_start': 5, 'duration': 2},
        {'id': 'subtitle-2', 'type': 'text', 'track': 2, 'text': 'Caption',
         'timeline_start': 5, 'duration': 2},
    ]
    authority.create_named(owner_id=context.principal.principal_id, payload={
        'project': {'kind': 'named', 'name': 'Example Production'}, 'document': document,
        'command_id': 'example-create', 'idempotency_key': 'example-create'})
    registry = build_application_service_registry(tuple(bindings.values()))
    example = next(row for row in load_api_examples()['examples'] if row['id'] == 'vme-timeline-repair')
    request = copy.deepcopy(example['payload'])
    selector = request['project']
    original = authority.load(selector)
    preview_example = next(row for row in load_api_examples()['examples']
                          if row['id'] == 'vme-timeline-preview')
    preview_request = copy.deepcopy(preview_example['payload'])
    assert preview_request['command'] == request['command']
    preview = registry.invoke('vme.timeline', context, preview_request)
    assert preview.ok, preview.as_dict()
    assert authority.load(selector) == original
    result = registry.invoke('vme.timeline', context, request)
    assert result.ok, result.as_dict()
    changed = authority.load(selector)
    clips = changed['project']['timeline']['clips']
    assert changed['revision'] == original['revision'] + 1
    assert clips[0]['duration'] == 6 and clips[1]['timeline_start'] == clips[2]['timeline_start'] == 6
    repeat = registry.invoke('vme.timeline', context, request)
    assert repeat.ok and authority.load(selector) == changed
    stale = registry.invoke('vme.timeline', context, dict(request,
        command_id='stale-repair', idempotency_key='stale-repair'))
    assert not stale.ok and stale.status == 409
    assert authority.load(selector) == changed
    undone = registry.invoke('vme.timeline', context, dict(request,
        expected_revision=changed['revision'], command_id='undo-repair', idempotency_key='undo-repair',
        command=result.as_dict()['result']['inverse']))
    assert undone.ok, undone.as_dict()
    assert authority.load(selector)['project']['timeline']['clips'] == original['project']['timeline']['clips']


def test_production_resume_example_refreshes_review_without_regeneration(tmp_path):
    from .test_creator_production import act, finish, production

    runtime, provider, _manager, render, _projects, context, request = production(tmp_path)
    try:
        runtime.start(context, request)
        first = finish(runtime, context)
        assert first['state'] == 'awaiting_review'
        current = runtime.authority.load(first['project'])
        runtime.speech.timeline.handler(context, {
            'action': 'apply', 'project': first['project'], 'expected_revision': current['revision'],
            'command_id': 'review-repair', 'idempotency_key': 'review-repair',
            'command': {'type': 'add_track', 'track': {'track': 80, 'type': 'audio', 'name': 'Review'}}})
        example = next(row for row in load_api_examples()['examples'] if row['id'] == 'vme-creator-resume')
        registry = build_application_service_registry((runtime.binding(),))
        resumed = registry.invoke('vme.production', context, dict(example['payload'],
            production_id=request['production_id']))
        assert resumed.ok, resumed.as_dict()
        fresh = finish(runtime, context)
        assert fresh['review_token'] != first['review_token']
        assert fresh['review']['revision'] == runtime.authority.load(first['project'])['revision']
        assert len(provider.jobs) == 2 and not render.calls
        act(runtime, context, 'approve', expected_review_token=fresh['review_token'],
            notes='Structural review only; playback follows render.')
        assert finish(runtime, context)['state'] == 'completed'
        assert len(provider.jobs) == 2 and len(render.calls) == 1
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_comfy_stop_example_uses_returned_id_and_all_linked_ids_are_canonical():
    examples = {row['id']: row for row in load_api_examples()['examples']}
    start = examples['comfy-private-start']['payload']
    stop = examples['comfy-private-stop']
    submit = examples['comfy-workflow-submit']['payload']
    assert stop['capability_id'] == 'comfy.manage'
    assert stop['path'] == '/api/v1/comfy/actions'
    assert stop['payload'] == {'action': 'stop', 'instance_id': submit['instance_id']}
    assert submit['instance_id'] == 'comfyui.' + start['configuration']['instance_id']
    assert 'unknown' in stop['notes'] and 'approval' in stop['notes']
    for name in ('comfy-live-node-search', 'comfy-workflow-free-memory',
                 'comfy-sd15-symbolic-image', 'comfy-wan22-symbolic-video'):
        assert examples[name]['payload']['instance_id'].startswith('comfyui.')
