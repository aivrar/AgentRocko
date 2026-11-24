"""Endpoint accounting restores reply space without losing exact evidence/replay."""
from dataclasses import replace
import json
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_context_rollover import POLICY_EVENT
from agent_rocko.mediated_model_tools import MediatedModelToolTurnIndeterminate
from agent_rocko.model_provider import ModelProviderError
from agent_rocko.lm_studio_lifecycle import _OwnedExecutor, LMStudioLifecycleBusy
from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver, ModelRouteExecutionUnavailable
from .test_fresh_result_reply_budget import setup
from .test_mediated_tool_execution import _turn_runner


def measured_setup(tmp_path, count=7000, *, old=False):
    env, registry, provider, runner, request, effects, bodies = setup(tmp_path)
    provider.supports_prompt_token_count = True
    counted = []
    def measure(sent, **kwargs):
        assert kwargs['timeout_seconds'] == 5
        counted.append(sent)
        return count
    provider.measure_prompt_tokens = measure
    reply_only(runner, old=old)
    return env, registry, provider, runner, request, effects, bodies, counted


def reply_only(runner, *, old=False):
    # Source337a triage: this file measures the reply budget alone. The counted packing budget (context v35) counts
    # its own candidates on the same counter and has its own tests (test_counted_context_admission).
    append = runner._append
    def policy_append(*args, **kwargs):
        if kwargs.get('event_type') == POLICY_EVENT:
            kwargs['payload'].pop('counted_context_budget', None)
            if old:
                kwargs['payload'].pop('rendered_prompt_reply_budget', None)
        return append(*args, **kwargs)
    runner._append = policy_append
    return runner


@pytest.mark.parametrize('count,expected', [(7000, 8192), (11000, 4872), (None, None)])
def test_measured_reply_fits_complete_selected_request_and_requested_ceiling(tmp_path, count, expected):
    _env, _registry, provider, runner, request, effects, bodies, counted = measured_setup(tmp_path, count)
    runner.run(request)
    assert effects == [1, 2] and len(counted) == 1
    actual = provider.requests[-1]
    assert actual.messages == counted[0].messages and actual.tools == counted[0].tools
    assert [json.loads(m.content)['result']['content'] for m in actual.messages if m.role == 'tool'] == list(bodies.values())
    assert actual.max_output_tokens == (expected if expected is not None else counted[0].max_output_tokens)
    if count is not None:
        assert count + actual.max_output_tokens + 512 <= 16384
    assert runner.last_tool_visibility['endpoint_prompt_tokens'] == count
    assert runner.last_tool_visibility['final_answer_reserve_tokens'] == actual.max_output_tokens
    assert runner.run(request).replayed and len(counted) == 1 and len(provider.requests) == 2


def test_older_policy_never_queries_endpoint_or_changes_its_reply(tmp_path):
    _env, _registry, provider, runner, request, _effects, _bodies, counted = measured_setup(tmp_path, old=True)
    runner.run(request)
    assert counted == [] and provider.requests[-1].max_output_tokens < 8192


def test_interrupted_observed_reply_reuses_durable_count_without_contact_or_effects(tmp_path):
    env, registry, provider, runner, request, effects, _bodies, counted = measured_setup(tmp_path)
    observed = runner._observed_turn
    class Crash(BaseException):
        pass
    def crash(*args, **kwargs):
        result = observed(*args, **kwargs)
        if kwargs['turn'] == 2:
            raise Crash()
        return result
    runner._observed_turn = crash
    with pytest.raises(Crash):
        runner.run(request)
    def unavailable(*args, **kwargs):
        raise AssertionError('Replay must not contact the tokenizer')
    provider.measure_prompt_tokens = unavailable
    restarted, _ = _turn_runner(env, provider, registry)
    assert restarted.run(request).final_result.content == 'Exact evidence received.'
    assert len(counted) == 1 and len(provider.requests) == 2 and effects == [1, 2]


@pytest.mark.parametrize('count,code', [(True, 'invalid_token_count'), (-1, 'invalid_token_count'),
                                      (2_097_153, 'invalid_token_count'), (15500, 'context_budget_exhausted')])
def test_invalid_or_too_large_count_never_dispatches_second_model_call(tmp_path, count, code):
    _env, _registry, provider, runner, request, _effects, _bodies, counted = measured_setup(tmp_path, count)
    with pytest.raises(ModelProviderError) as error:
        runner.run(request)
    assert error.value.code == code and len(counted) == 1 and len(provider.requests) == 1


def test_saved_budget_is_bound_to_exact_request(tmp_path):
    _env, _registry, _provider, runner, request, _effects, _bodies, counted = measured_setup(tmp_path)
    runner.run(request)
    events = runner._events(request.request_id)
    row = next(e for e in events if e.event_type == 'mediated_model_turn.prompt_budget_measured')
    changed = replace(counted[0], temperature=0.45)
    with pytest.raises(MediatedModelToolTurnIndeterminate, match='differs'):
        runner._measured_reply_request(request.request_id, row.payload['base_request_sha256'],
                                      2, changed, request.max_output_tokens, None)


def owned(adapter):
    adapter.instance_id = 'owned-local'
    owner = SimpleNamespace(_state=threading.RLock(), _closing=False, _stop=threading.Event(),
                            _get=lambda instance: {'state': 'ready'}, _active={},
                            _last_activity={}, request_timeout_seconds=None,  # Source337a triage: the lifecycle's
                            route_line=SimpleNamespace(  # newer fields (idle unload, the route's call line), no waits
                                attempt=lambda _instance, *, call, **_: call(lambda: None), released=lambda: None))
    return _OwnedExecutor(owner, adapter), owner


def resolved(adapter):
    wrapper, owner = owned(adapter)
    resolver = ProductionModelRouteExecutionResolver(None, None)
    def executor(instance_id, *, privacy):
        assert instance_id == 'owned-local' and privacy == 'local_only'
        return wrapper
    resolver.lm_studio_manager = SimpleNamespace(executor=executor)
    return resolver.resolve('model-route:lmstudio/owned-local', capsule_id='worker', dispatch_id='qualification'), owner


def test_managed_local_route_enrolls_and_measures_with_exact_instance_held(tmp_path):
    env, registry, provider, _runner, request, effects, bodies, counted = measured_setup(tmp_path)
    wrapper, owner = owned(provider)
    measure = provider.measure_prompt_tokens
    def reserved(*args, **kwargs):
        assert owner._active == {'owned-local': 1}
        return measure(*args, **kwargs)
    provider.measure_prompt_tokens = reserved
    runner = reply_only(_turn_runner(env, wrapper, registry)[0])
    runner.run(request)
    assert len(counted) == 1 and provider.requests[-1].max_output_tokens == 8192
    assert effects == [1, 2] and owner._active == {}
    assert [json.loads(m.content)['result']['content'] for m in provider.requests[-1].messages
            if m.role == 'tool'] == list(bodies.values())
    policy = next(e for e in runner._events(request.request_id) if e.event_type == POLICY_EVENT)
    assert policy.payload['rendered_prompt_reply_budget'] == 1


def test_complete_production_resolver_chain_exposes_counter_to_mediator(tmp_path):
    env, registry, provider, _runner, request, effects, _bodies, counted = measured_setup(tmp_path)
    wrapper, owner = resolved(provider)
    assert wrapper.supports_prompt_token_count
    runner = reply_only(_turn_runner(env, wrapper, registry)[0])
    runner.run(request)
    assert len(counted) == 1 and provider.requests[-1].max_output_tokens == 8192
    assert effects == [1, 2] and owner._active == {}
    assert any(e.event_type == 'mediated_model_turn.prompt_budget_measured' for e in runner._events(request.request_id))


def test_resolver_preserves_route_failure_translation_during_measurement(tmp_path):
    _env, _registry, provider, _runner, request, _effects, _bodies, counted = measured_setup(tmp_path)
    wrapper, owner = resolved(provider)
    owner._closing = True
    with pytest.raises(ModelRouteExecutionUnavailable) as error:
        wrapper.measure_prompt_tokens(request)
    assert error.value.code == 'route_unhealthy' and owner._active == {} and counted == []


@pytest.mark.parametrize('blocked', ['busy', 'closing', 'stopped', 'failure'])
def test_managed_counter_cannot_bypass_lifecycle_or_leak_active_slot(tmp_path, blocked):
    _env, _registry, provider, _runner, request, _effects, _bodies, counted = measured_setup(tmp_path)
    wrapper, owner = owned(provider)
    if blocked == 'busy':
        owner._active['owned-local'] = 1
    elif blocked == 'closing':
        owner._closing = True
    elif blocked == 'stopped':
        owner._stop.set()
    else:
        def failed(*args, **kwargs):
            raise TimeoutError('counter stopped')
        provider.measure_prompt_tokens = failed
    if blocked == 'busy':  # Source337a triage: counting is optional, so a full instance keeps the estimate (None).
        assert wrapper.measure_prompt_tokens(request) is None
    else:
        with pytest.raises(TimeoutError if blocked == 'failure' else LMStudioLifecycleBusy):
            wrapper.measure_prompt_tokens(request)
    assert owner._active == ({'owned-local': 1} if blocked == 'busy' else {}) and counted == []
