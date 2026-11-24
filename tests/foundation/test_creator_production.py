"""Production recovery composes real project and Speech authorities."""
from dataclasses import replace
import threading
import json

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceBinding, ApplicationServiceError
from agent_rocko.creator_production import CreatorProductionRuntime
from agent_rocko.job_document_store import DurableJobDocumentStore
from .test_vme_speech_batch import setup
from .test_tts_application_services import _Runtime, _TtsHandler, tts_server  # noqa: F401
from agent_rocko.tts_application_services import build_tts_application_service_bindings


class Management:
    def __init__(self):
        self.shared = 'speecht5-'+'a'*32
        self.workers = {self.shared}
        self.calls = []
        self.operations = {}
        self.fail_stop = False

    def __call__(self, context, payload):
        self.calls.append(dict(payload))
        action = payload['action']
        if payload.get('dry_run'):
            return {'status': 'planned'}
        if action == 'workers':
            return {'upstream': {'workers': [{'worker_id': ident} for ident in sorted(self.workers)]}}
        operation = payload['operation_id']
        if operation in self.operations:
            return self.operations[operation]
        if action == 'worker_spawn':
            ident = 'speecht5-'+f'{len(self.operations)+1:032x}'
            self.workers.add(ident)
            result = {'upstream': {'worker_id': ident}}
        else:
            if self.fail_stop:
                raise ApplicationServiceError('tts.busy', 'Worker is busy', status=409)
            assert payload['worker_id'] != self.shared
            self.workers.remove(payload['worker_id'])
            result = {'upstream': {'status': 'stopped'}}
        self.operations[operation] = result
        return result


class Render:
    def __init__(self):
        self.operations = {}
        self.calls = []
        self.hold = False
        self.entered = threading.Event()

    def render(self, selector, **kwargs):
        self.calls.append(kwargs)
        result = {'operation_id': kwargs['operation_id'], 'state': 'running' if self.hold else 'completed'}
        self.operations[result['operation_id']] = result
        self.entered.set()
        return result

    def operation(self, ident, owner):
        return self.operations[ident]

    def cancel(self, ident, owner):
        self.operations[ident]['state'] = 'cancelled'


def production(tmp_path):
    speech, provider, projects, context, _ = setup(tmp_path)
    context = replace(context, principal=ApplicationPrincipal.internal('vme-owner',
        ('tts:invoke', 'tts:manage', 'vme:projects', 'vme:render', 'vme:timeline')))
    manager, render = Management(), Render()
    runtime = CreatorProductionRuntime(speech.authority, speech, render, DurableJobDocumentStore(tmp_path/'production.sqlite3'))
    runtime.bind(ApplicationServiceBinding('tts.manage', manager, lambda: None))
    image = speech.authority.artifacts.put_bytes(b'fixture-image', media_type='image/png', producer='test')
    request = {'action': 'start', 'production_id': 'production-one', 'plan': {
        'project_name': 'Narrated film', 'production': {'schema': 'agent-rocko.vme.production/1', 'title': 'Film',
            'shots': [{'artifact_id': image.artifact_id, 'duration': 3, 'narration': 'First line'},
                      {'artifact_id': image.artifact_id, 'duration': 3, 'narration': 'Second line'}]},
        'speech': {'model': 'speecht5', 'request': {}}, 'setup': {'mode': 'dedicated'}}}
    return runtime, provider, manager, render, projects, context, request


def finish(runtime, context):
    runtime._thread.join(12)
    assert not runtime._thread.is_alive()
    return runtime.status('production-one', context.principal.principal_id)


def act(runtime, context, action, **kwargs):
    return runtime.binding().handler(context, {'action': action, 'production_id': 'production-one', **kwargs})


def test_review_before_render_exact_worker_cleanup_and_no_repeat_on_restart(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    preview = runtime.binding().handler(context, {'action': 'preview', 'plan': request['plan']})
    assert preview['provider_calls'] is False and not provider.jobs and not render.calls
    runtime.start(context, request)
    result = finish(runtime, context)
    assert result['state'] == 'awaiting_review', result
    assert len(provider.jobs) == 2 and not render.calls
    assert manager.workers == {manager.shared}
    project = runtime.authority.load(result['project'])['project']
    assert sum(clip['type'] == 'audio' for clip in project['timeline']['clips']) == 2
    assert not any(clip['id'].startswith('production-script-') for clip in project['timeline']['clips'])
    runtime.shutdown()
    restarted = CreatorProductionRuntime(runtime.authority, runtime.speech, render, runtime.store)
    restarted.bind(runtime.manage)
    act(restarted, context, 'approve', expected_review_token=result['review_token'], notes='Listened to narration and checked captions.')
    complete = finish(restarted, context)
    assert complete['state'] == 'completed', complete
    assert len(render.calls) == 1 and len(provider.jobs) == 2
    assert restarted.start(context, request)['state'] == 'completed'
    assert act(restarted, context, 'forget', confirmation='forget:production-one')['media_deleted'] is False
    assert runtime.authority.load(result['project'])['project']['timeline']['clips']
    restarted.shutdown()
    runtime.speech.shutdown()


def test_failed_retry_reuses_audio_and_new_capacity_does_not_change_job_inputs(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    provider.fail = {'Second line'}
    runtime.start(context, request)
    result = finish(runtime, context)
    assert result['state'] == 'speech_paused', result
    assert manager.workers == {manager.shared}
    provider.fail.clear()
    act(runtime, context, 'resume', retry_failed=True)
    result = finish(runtime, context)
    assert result['state'] == 'awaiting_review', result
    assert len(provider.jobs) == 3 and manager.workers == {manager.shared}
    assert len([c for c in provider.calls if c['action'] == 'submit' and c['request']['text'] == 'First line']) == 1
    runtime.shutdown()
    runtime.speech.shutdown()


def test_changed_project_requires_fresh_review_and_owner_isolation(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    runtime.start(context, request)
    first = finish(runtime, context)
    current = runtime.authority.load(first['project'])
    runtime.speech.timeline.handler(context, {'action': 'apply', 'project': first['project'], 'expected_revision': current['revision'],
        'command_id': 'review-edit', 'idempotency_key': 'review-edit', 'command': {'type': 'add_track', 'track': {'track': 80, 'type': 'audio', 'name': 'Review'}}})
    with pytest.raises(ApplicationServiceError, match='changed since review'):
        act(runtime, context, 'approve', expected_review_token=first['review_token'])
    act(runtime, context, 'resume')
    fresh = finish(runtime, context)
    assert fresh['review_token'] != first['review_token'] and len(provider.jobs) == 2
    other = replace(context, principal=ApplicationPrincipal.internal('other', context.principal.scopes))
    with pytest.raises(ApplicationServiceError, match='not found'):
        act(runtime, other, 'status')
    assert not render.calls
    runtime.shutdown()
    runtime.speech.shutdown()


def test_cancel_stops_child_and_releases_only_owned_worker(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    provider.hold = True
    runtime.start(context, request)
    assert provider.entered.wait(10)
    act(runtime, context, 'cancel')
    result = finish(runtime, context)
    assert result['state'] == 'paused', result
    assert not runtime.speech.status(result['receipts']['speech_request']['batch_id'], 'vme-owner')['active']
    assert manager.workers == {manager.shared}
    assert act(runtime, context, 'forget', confirmation='forget:production-one')['forgotten']
    runtime.shutdown()
    runtime.speech.shutdown()


def test_cleanup_failure_is_visible_and_can_recover_without_regeneration(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    manager.fail_stop = True
    runtime.start(context, request)
    result = finish(runtime, context)
    assert result['state'] == 'cleanup_required', result
    stopped = runtime.shutdown()
    assert stopped['clean'] and stopped['cleanup_required_count'] == 1
    restarted = CreatorProductionRuntime(runtime.authority, runtime.speech, render, runtime.store)
    restarted.bind(runtime.manage)
    # A new process owns no running production, but must still show the backlog.
    assert restarted.shutdown() == {'clean': True, 'worker_alive': False, 'cleanup_required_count': 1}
    restarted = CreatorProductionRuntime(runtime.authority, runtime.speech, render, runtime.store)
    restarted.bind(runtime.manage)
    manager.fail_stop = False
    act(restarted, context, 'resume')
    result = finish(restarted, context)
    assert result['state'] == 'awaiting_review' and len(provider.jobs) == 2
    assert manager.workers == {manager.shared}
    restarted.shutdown()
    runtime.speech.shutdown()


def test_render_cancel_resumes_original_operation_without_new_render(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    runtime.start(context, request)
    first = finish(runtime, context)
    render.hold = True
    act(runtime, context, 'approve', expected_review_token=first['review_token'])
    assert render.entered.wait(10)
    act(runtime, context, 'cancel')
    assert finish(runtime, context)['state'] == 'paused'
    act(runtime, context, 'resume')
    assert finish(runtime, context)['state'] == 'paused'
    assert len(render.calls) == 1
    runtime.shutdown()
    runtime.speech.shutdown()


def test_public_extra_worker_uses_real_private_route_and_exact_effect_replay(tmp_path, tts_server, monkeypatch):  # noqa: F811
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    seen = []
    original = _TtsHandler.do_POST
    def post(handler):
        if handler.path != '/api/workers/spawn':
            return original(handler)
        assert handler._authorized()
        seen.append(json.loads(handler._read()))
        return handler._json(200, {'status': 'spawned', 'worker_id': 'speecht5-'+'b'*32, 'model': 'speecht5', 'device': 'cpu', 'precision': 'auto'})
    monkeypatch.setattr(_TtsHandler, 'do_POST', post)
    management = next(binding for binding in build_tts_application_service_bindings(_Runtime(tts_server.server_port), runtime.authority.artifacts,
        DurableJobDocumentStore(tmp_path/'real-tts.sqlite3')) if binding.capability_id == 'tts.manage')
    payload = {'action': 'worker_spawn', 'model': 'speecht5', 'device': 'cpu', 'precision': 'auto', 'dry_run': True}
    assert management.handler(context, payload)['starts_process'] is False and not seen
    payload.update(dry_run=False, operation_id='spawn-one', idempotency_key='spawn-one')
    first = management.handler(context, payload)
    second = management.handler(context, payload)
    assert first['upstream']['worker_id'] == second['upstream']['worker_id'] == 'speecht5-'+'b'*32
    assert seen == [{'model': 'speecht5', 'device': 'cpu', 'precision': 'auto'}]
    runtime.shutdown()
    runtime.speech.shutdown()


@pytest.mark.parametrize("captions,narration", [(True, True), (False, True), (True, False)])
def test_scene_labels_leave_the_spoken_subtitle_lane_clear(tmp_path, captions, narration):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    request["plan"]["captions"] = captions
    for shot in request["plan"]["production"]["shots"]:
        shot["caption"] = "A shining yellow dome"
        if not narration:
            shot.pop("narration")
    preview = runtime.preview(context, request)
    labels = [c for c in preview["document"]["timeline"]["clips"] if c["id"].startswith("caption-")]
    assert labels
    positions = [point["value"] for c in labels for track in c["keyframes"]
                 if track["property"] == "text.y" for point in track["points"]]
    if captions and narration:
        assert all(0.08 <= y <= 0.2 for y in positions)
    else:
        assert all(y == 0.83 for y in positions)
    assert not provider.jobs and not render.calls
    runtime.shutdown()
    runtime.speech.shutdown()


@pytest.mark.parametrize("setup_device,request_device", [("cuda:1", None), (None, "cuda:1"), (" CUDA ", "cuda:0")])
def test_explicit_production_device_aligns_capacity_and_saved_speech(tmp_path, setup_device, request_device):
    runtime, provider, manager, _render, _projects, context, request = production(tmp_path)
    request['plan']['setup']['device'] = setup_device
    if request_device is not None:
        request['plan']['speech']['request']['device'] = request_device
    original = json.loads(json.dumps(request['plan']))
    prepared = runtime.preview(context, request)
    expected = 'cuda:0' if setup_device == ' CUDA ' else 'cuda:1'
    assert prepared['setup']['device'] == expected
    assert prepared['speech_options']['speech']['request']['device'] == expected
    assert request['plan'] == original, 'Preview must not mutate the caller plan'
    assert all(call['request']['device'] == expected for call in provider.calls)
    assert manager.calls[-1]['device'] == expected


@pytest.mark.parametrize("request_device", ["cuda:0", "cpu"])
def test_conflicting_production_devices_refuse_before_admission(tmp_path, request_device):
    runtime, provider, manager, _render, projects, context, request = production(tmp_path)
    request['plan']['setup']['device'] = 'cuda:1'
    request['plan']['speech']['request']['device'] = request_device
    with pytest.raises(ValueError, match='device.*conflict'):
        runtime.start(context, request)
    assert provider.calls == [] and manager.calls == []
    assert runtime.store.enumerate_current(document_schema='agent-rocko.creator-production', limit=100) == ()
    with pytest.raises(FileNotFoundError):
        projects.load_named('Narrated film')


def test_saved_production_device_survives_worker_replacement(tmp_path):
    from engines.tts_server.server.worker_registry import WorkerInfo, WorkerRegistry

    runtime, provider, _manager, _render, _projects, context, request = production(tmp_path)
    request['plan']['setup']['device'] = 'cuda:1'
    runtime.start(context, request)
    result = finish(runtime, context)
    assert result['state'] == 'awaiting_review'
    row = runtime.store.load('production:production-one')
    options = row.document['receipts']['speech_request']['options']['speech']['request']
    assert options['device'] == 'cuda:1' and 'worker_id' not in options
    submits = [call for call in provider.calls if call['action'] == 'submit']
    assert len(submits) == 2 and all(call['request']['device'] == 'cuda:1' for call in submits)
    registry = WorkerRegistry()
    registry.register(WorkerInfo('speecht5-other', 'speecht5', 19101, 'cuda:0', status='ready'))
    registry.register(WorkerInfo('speecht5-original', 'speecht5', 19102, 'cuda:1', status='ready'))
    chosen = registry.atomic_pick_and_mark_busy('speecht5', 'first', device=options['device'])
    assert chosen.worker_id == 'speecht5-original'
    registry.unregister(chosen.worker_id)
    registry.register(WorkerInfo('speecht5-restarted', 'speecht5', 19103, 'cuda:1', status='ready'))
    chosen = registry.atomic_pick_and_mark_busy('speecht5', 'recovered', device=options['device'])
    assert chosen.worker_id == 'speecht5-restarted'
    assert registry.get('speecht5-other').status == 'ready'
