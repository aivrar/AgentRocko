"""A prior failed tool must replay identically when a later call is approved."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending, MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelUsage
from .test_mediated_context_rollover import _approve, _call, _registry, _request
from .test_mediated_tool_execution import _environment, _ScriptedProvider, _turn_runner


@pytest.mark.parametrize('native_surface', [False, True])
@pytest.mark.parametrize('with_usage', [False, True])
def test_approval_after_failed_tool_replays_original_model_requests(tmp_path, monkeypatch, native_surface, with_usage):
    environment = _environment(tmp_path)
    effects = []

    def effect(_context, arguments):
        effects.append(arguments['value'])
        if arguments['value'] == 1:
            raise RuntimeError('A bounded temporary runtime refusal')
        return {'completed': arguments['value']}

    registry = _registry(effect, effect='external_effect')
    provider = _ScriptedProvider(environment.binding.route, [
        ('', (_call(1),)), ('', (_call(2),)), ('Done.', ())])
    if with_usage:
        execute = provider.execute

        def measured(*args, **kwargs):
            return replace(execute(*args, **kwargs), usage=ModelUsage(100, 10, 110), cached_prompt_tokens=25)

        provider.execute = measured
    if native_surface:
        # Select the real runner's native-adapter schema/feedback branches,
        # while keeping provider execution scripted and entirely offline.
        monkeypatch.setattr('agent_rocko.mediated_model_tools.NativeCliModelAdapter', _ScriptedProvider)
        provider.native_tool_owner = False
        provider.bind_mediated = lambda: provider
        provider.process_group_recovery_supported = False
        provider.execute_with_process_observer = lambda request, **kwargs: provider.execute(
            request, cancellation=kwargs.get('cancellation'), on_stream_event=kwargs.get('on_stream_event'))
    runner, executor = _turn_runner(environment, provider, registry)
    request = _request('failed-tool-then-approval')
    with pytest.raises(MediatedModelToolApprovalPending) as first:
        runner.run(request)
    _approve(executor, environment, first.value, 1)
    with pytest.raises(MediatedModelToolApprovalPending) as second:
        runner.run(request)
    _approve(executor, environment, second.value, 2)
    saved = [item.as_dict() for item in provider.requests]
    resumed, _ = _turn_runner(environment, provider, registry)
    captured = []
    observed = resumed._observed_turn

    def capture(*args, **kwargs):
        captured.append(kwargs['request'].as_dict())
        return observed(*args, **kwargs)

    monkeypatch.setattr(resumed, '_observed_turn', capture)
    result = resumed.run(request)
    assert result.final_result.content == 'Done.'
    assert captured[:2] == saved
    assert effects == [1, 2]
    assert len(provider.requests) == 3
    observations = [event for event in resumed._events(request.request_id)
                    if event.event_type == 'model.usage.observed']
    assert len(observations) == (3 if with_usage else 0)
    assert all(event.payload['schema_version'] == 1 for event in observations)
    # A completed, non-approval replay has the same history validation and must
    # return its saved result without dispatching inference or tools again.
    assert resumed.run(request).final_result.content == 'Done.'
    assert len(provider.requests) == 3 and effects == [1, 2]


def test_usage_telemetry_cannot_establish_exact_execution_binding(tmp_path):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {}, effect='external_effect'))
    runner._append('telemetry-only', suffix='usage', event_type='model.usage.observed',
                   payload={'schema_version': 1, 'base_request_sha256': 'a' * 64})
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='lacks exact request binding'):
        runner._load_task_budget('telemetry-only', 'a' * 64, None)
    assert provider.requests == []


@pytest.mark.parametrize('field,value', [('schema_version', 1), ('base_request_sha256', 'b' * 64),
    ('catalog_sha256', 'b' * 64), ('routing_receipt_sha256', 'b' * 64)])
def test_usage_exception_does_not_weaken_control_record_binding(tmp_path, field, value):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {}, effect='external_effect'))
    runner._load_task_budget('bad-control', 'a' * 64, None)
    runner._append('bad-control', suffix='bad-observation', event_type='mediated_model_turn.observed',
                   payload={**runner._budget_binding('a' * 64), field: value})
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='differs from exact run'):
        runner._load_task_budget('bad-control', 'a' * 64, None)
    assert provider.requests == []


@pytest.mark.parametrize('field', ['base_request_sha256', 'catalog_sha256', 'routing_receipt_sha256'])
def test_usage_with_foreign_execution_hash_is_refused(tmp_path, field):
    environment = _environment(tmp_path)
    provider = _ScriptedProvider(environment.binding.route, [])
    runner, _ = _turn_runner(environment, provider, _registry(lambda *_: {}, effect='external_effect'))
    runner._load_task_budget('foreign-usage', 'a' * 64, None)
    runner._append('foreign-usage', suffix='usage', event_type='model.usage.observed',
                   payload={'schema_version': 1, field: 'b' * 64})
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='differs from exact run'):
        runner._load_task_budget('foreign-usage', 'a' * 64, None)
    assert provider.requests == []
