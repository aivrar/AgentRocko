"""Compact status delivers only a completed saved video, with normal isolation."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceError
from .test_creator_production import production, finish, act


def test_summary_preserves_review_and_requires_completed_render(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    try:
        runtime.start(context, request)
        first = finish(runtime, context)
        summary = act(runtime, context, 'status', summary=True)
        assert summary['state'] == 'awaiting_review'
        assert summary['review_token'] == first['review_token']
        assert summary['review']['revision'] == first['review']['revision']
        assert summary['output_artifact'] is None and 'receipts' not in summary
        assert 'perceptual' in summary['checks']
        output = runtime.authority.artifacts.put_bytes(b'fixture-video', media_type='video/mp4', producer='test')
        original = render.render

        def saved_render(selector, **kwargs):
            result = original(selector, **kwargs)
            result['result'] = {'output_artifact': output.as_dict()}
            return result

        render.render = saved_render
        act(runtime, context, 'approve', expected_review_token=first['review_token'])
        complete = finish(runtime, context)
        summary = act(runtime, context, 'status', summary=True)
        assert summary['state'] == 'completed'
        assert summary['output_artifact'] == complete['receipts']['render']['result']['output_artifact']
        assert summary['render_operation_id'] == complete['receipts']['render']['operation_id']
        assert act(runtime, context, 'status') == complete, 'old full status stays identical'
        assert len(render.calls) == 1 and len(provider.jobs) == 2
        for state in ('paused', 'running', 'failed'):
            row = runtime.store.load('production:production-one')
            runtime._save(row, receipts={**complete['receipts'],
                'render': {**complete['receipts']['render'], 'state': state}})
            assert act(runtime, context, 'status', summary=True)['output_artifact'] is None
        other = replace(context, principal=ApplicationPrincipal.internal('other', context.principal.scopes))
        with pytest.raises(ApplicationServiceError, match='not found'):
            act(runtime, other, 'status', summary=True)
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


@pytest.mark.parametrize('invalid', [1, 'yes', None])
def test_summary_rejects_non_boolean_without_effects(tmp_path, invalid):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    try:
        with pytest.raises(ApplicationServiceError, match='summary must be a boolean'):
            act(runtime, context, 'status', summary=invalid)
        assert not render.calls and not provider.jobs
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


@pytest.mark.parametrize('render_state,attempt_only', [('reserved', False), ('failed', False), ('cancelled', False), ('failed', True)])
def test_summary_handles_null_render_result_without_effects(tmp_path, render_state, attempt_only):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    try:
        runtime.start(context, request)
        finished = finish(runtime, context)
        operation = {'operation_id': 'null-render', 'state': render_state, 'result': None}
        render.operations['null-render'] = operation
        receipts = dict(finished['receipts'])
        receipts['render_attempts'] = [{'operation_id': 'null-render', 'state': render_state}]
        if not attempt_only:
            receipts['render'] = operation
        row = runtime.store.load('production:production-one')
        runtime._save(row, state='paused', stage='render', receipts=receipts)
        before = act(runtime, context, 'status')
        summary = act(runtime, context, 'status', summary=True)
        assert summary['render_operation_id'] == 'null-render'
        assert summary['render_state'] == render_state
        assert summary['output_artifact'] is None
        assert act(runtime, context, 'status') == before
        assert not render.calls and len(provider.jobs) == 2
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
