"""Recipe recovery retains completed media and requires an exact fresh review."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceError
from agent_rocko.creator_production import CreatorProductionRuntime
from .test_creator_production import production, finish, act
from .test_tts_application_services import _wav_bytes


@pytest.mark.parametrize('terminal', ['failed', 'cancelled', 'indeterminate'])
def test_terminal_render_only_retries_confirmed_failure_on_explicit_request(tmp_path, terminal):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    try:
        runtime.start(context, request)
        first = finish(runtime, context)
        render.hold = True
        act(runtime, context, 'approve', expected_review_token=first['review_token'])
        assert render.entered.wait(10)
        summary = act(runtime, context, 'status', summary=True)
        assert summary['render_operation_id'] == render.calls[0]['operation_id']
        act(runtime, context, 'cancel')
        finish(runtime, context)
        operation = render.operations[render.calls[0]['operation_id']]
        operation['state'] = terminal
        act(runtime, context, 'resume')
        assert finish(runtime, context)['state'] == 'paused'
        assert len(render.calls) == 1
        render.hold = False
        act(runtime, context, 'resume', retry_failed=True)
        final = finish(runtime, context)
        if terminal == 'indeterminate':
            assert final['state'] == 'paused' and len(render.calls) == 1
        else:
            assert final['state'] == 'completed' and len(render.calls) == 2
            assert render.calls[0]['operation_id'] != render.calls[1]['operation_id']
            attempts = final['receipts']['render_attempts']
            assert len(attempts) == 2 and attempts[0]['state'] == terminal
            assert attempts[1]['state'] == 'completed'
        assert len(provider.jobs) == 2 and manager.workers == {manager.shared}
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_render_retry_limit_retains_all_failed_attempts(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    original = render.render

    def failed(selector, **kwargs):
        result = original(selector, **kwargs)
        result['state'] = 'failed'
        return result

    render.render = failed
    try:
        runtime.start(context, request)
        first = finish(runtime, context)
        act(runtime, context, 'approve', expected_review_token=first['review_token'])
        assert finish(runtime, context)['state'] == 'paused'
        for _ in range(4):
            act(runtime, context, 'resume', retry_failed=True)
            final = finish(runtime, context)
            assert final['state'] == 'paused'
        assert len(render.calls) == 4 and len(provider.jobs) == 2
        assert len(final['receipts']['render_attempts']) == 4
        assert 'limit' in final['failure'].lower()
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_lost_render_response_reuses_admitted_id_without_rendering_again(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    original = render.render

    def lose_response(selector, **kwargs):
        original(selector, **kwargs)
        raise ApplicationServiceError('vme.response_lost', 'Response lost after admission')

    render.render = lose_response
    try:
        runtime.start(context, request)
        first = finish(runtime, context)
        act(runtime, context, 'approve', expected_review_token=first['review_token'])
        assert finish(runtime, context)['state'] == 'paused'
        saved = runtime.store.load('production:production-one').document['receipts']['render_attempts'][0]
        assert saved['operation_id'] == render.calls[0]['operation_id']
        act(runtime, context, 'resume', retry_failed=True)
        assert finish(runtime, context)['state'] == 'completed'
        assert len(render.calls) == 1 and len(provider.jobs) == 2
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_edit_between_approval_and_admission_refreshes_review_without_speech(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    original = render.render
    changed = False

    def edit_before_admission(selector, **kwargs):
        nonlocal changed
        current = runtime.authority.load(selector)
        if not changed:
            runtime.speech.timeline.handler(context, {'action': 'apply', 'project': selector,
                'expected_revision': current['revision'], 'command_id': 'late-editor-change',
                'idempotency_key': 'late-editor-change', 'command': {'type': 'add_track',
                    'track': {'track': 80, 'type': 'audio', 'name': 'Manual edit'}}})
            changed = True
        current = runtime.authority.load(selector)
        if kwargs['expected_revision'] != current['revision']:
            raise ApplicationServiceError('vme.project_conflict', 'Project changed', status=409)
        return original(selector, **kwargs)

    render.render = edit_before_admission
    try:
        runtime.start(context, request)
        first = finish(runtime, context)
        act(runtime, context, 'approve', expected_review_token=first['review_token'])
        assert finish(runtime, context)['state'] == 'paused'
        act(runtime, context, 'resume')
        fresh = finish(runtime, context)
        assert fresh['state'] == 'awaiting_review'
        assert fresh['review_token'] != first['review_token']
        assert fresh['review']['revision'] == runtime.authority.load(fresh['project'])['revision']
        assert not render.calls and len(provider.jobs) == 2
        act(runtime, context, 'approve', expected_review_token=fresh['review_token'])
        assert finish(runtime, context)['state'] == 'completed'
        assert len(render.calls) == 1 and len(provider.jobs) == 2
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_long_recipe_narration_blocks_approval_but_intentional_music_is_allowed(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    provider.audio = runtime.authority.artifacts.put_bytes(_wav_bytes(5 * 16000),
        media_type='audio/wav', producer='agent-rocko.tts')
    provider.srt = runtime.authority.artifacts.put_bytes(b'1\n00:00:00,000 --> 00:00:00,900\nLong narration\n',
        media_type='application/x-subrip', producer='agent-rocko.tts', metadata={'artifact_kind': 'captions'},
        parent_artifact_ids=(provider.audio.artifact_id,))
    provider.timing = runtime.authority.artifacts.put_bytes(b'{"words": []}\n', media_type='application/json',
        producer='agent-rocko.tts', metadata={'artifact_kind': 'timing'}, parent_artifact_ids=(provider.audio.artifact_id,))
    try:
        runtime.start(context, request)
        first = finish(runtime, context)
        assert first['state'] == 'awaiting_review'
        assert any('narration' in warning.lower() for warning in first['review']['warnings'])
        with pytest.raises(ApplicationServiceError, match='timing'):
            act(runtime, context, 'approve', expected_review_token=first['review_token'])
        assert not render.calls and len(provider.jobs) == 2
        current = runtime.authority.load(first['project'])
        clips = current['project']['timeline']['clips']
        audio = [clip for clip in clips if clip.get('source') == 'tts']
        commands = [
            {'type': 'add_clip', 'clip': {'id': 'intentional-music', 'type': 'audio', 'track': 1,
                'media_id': audio[0]['media_id'], 'timeline_start': 0, 'duration': 8, 'source': 'other'}},
            {'type': 'update_clip', 'clip_id': 'shot-01', 'patch': {'duration': 5, 'out_time': 5}},
            {'type': 'update_clip', 'clip_id': 'shot-02', 'patch': {'timeline_start': 5, 'duration': 5, 'out_time': 5}},
            {'type': 'update_clip', 'clip_id': audio[1]['id'], 'patch': {'timeline_start': 5}},
        ]
        for clip in clips:
            if clip.get('source') == 'subtitle' and clip.get('source_clip_id') == audio[1]['source_clip_id']:
                commands.append({'type': 'update_clip', 'clip_id': clip['id'],
                    'patch': {'timeline_start': clip['timeline_start'] + 2}})
        runtime.speech.timeline.handler(context, {'action': 'apply', 'project': first['project'],
            'expected_revision': current['revision'], 'command_id': 'repair-narration-timing',
            'idempotency_key': 'repair-narration-timing', 'command': {'type': 'compound', 'commands': commands}})
        act(runtime, context, 'resume')
        fresh = finish(runtime, context)
        assert not any('narration' in warning.lower() for warning in fresh['review']['warnings'])
        act(runtime, context, 'approve', expected_review_token=fresh['review_token'])
        assert finish(runtime, context)['state'] == 'completed' and len(provider.jobs) == 2
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_producer_persists_origin_and_enrolls_internal_render_after_restart(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    context = replace(context, principal=ApplicationPrincipal.internal('capsule/rocko', context.principal.scopes))

    class Delivery:
        def __init__(self):
            self.origins = []
            self.tracked = []

        def origin(self, ctx):
            self.origins.append(ctx.request_id)
            return {'capsule_id': 'rocko', 'request_id': 'original-user-request',
                'stream_id': 'original-session', 'event_id': 'original-event', 'event_hash': 'a' * 64}

        def track(self, operation_id):
            self.tracked.append(operation_id)

    delivery = Delivery()
    runtime.completion_delivery = delivery
    restarted = None
    try:
        runtime.start(context, request)
        first = finish(runtime, context)
        origin = dict(runtime.store.load('production:production-one').document['chat_delivery_origin'])
        runtime.shutdown()
        restarted = CreatorProductionRuntime(runtime.authority, runtime.speech, render, runtime.store)
        restarted.bind(runtime.manage, completion_delivery=delivery)
        act(restarted, context, 'approve', expected_review_token=first['review_token'])
        assert finish(restarted, context)['state'] == 'completed'
        assert render.calls[0]['chat_delivery_origin'] == origin
        assert delivery.tracked == [render.calls[0]['operation_id']]
        assert len(delivery.origins) == 1, 'Never enroll replay/approval in a different user turn'
        assert len(provider.jobs) == 2
    finally:
        (restarted or runtime).shutdown()
        runtime.speech.shutdown()
