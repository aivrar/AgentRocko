"""Source308a: a refusal names what to change. A reviewer on its author's model is told the shared model and up to 5
connected routes on another model (or plainly that there are none); an exact call refused the same way twice is
refused at once for the rest of the request, and later successes don't clear it."""
import pytest

from agent_rocko.application_services import ApplicationServiceError
from .test_orchestration_workflow import _Scenario
from .test_orchestrator_fabric import _Executor


def _route(ref, *, published=True):
    return ({'route_ref': ref, 'provider_id': ref.split(':')[1], 'model': ref, 'privacy': 'local_only',
             'supported_roles': ['worker', 'reviewer'], 'context_tokens': 32768},
            {'route_ref': ref, 'published': published, 'active_health': True, 'available_capacity': 1})


def _offer(scenario, rows):
    scenario.resolver.configured_model_routes = lambda: [route for route, _ in rows]
    scenario.resolver.route_statuses = lambda: [status for _, status in rows]


def test_a_reviewer_on_its_author_s_model_is_told_the_connected_routes_on_another(tmp_path):
    from dataclasses import replace
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.reviewer.route = replace(scenario.worker.route, provider_id='alias')  # the worker's model
    same = _Executor('same.test', 'unused', 'unused', 18010)
    same.route = replace(scenario.worker.route, provider_id='alias-2')
    scenario.resolver.executors['endpoint:same'] = same
    for index in range(6):
        scenario.resolver.executors[f'endpoint:other{index}'] = _Executor(
            f'other{index}.test', f'other-model-{index}', 'unused', 18020 + index)
    scenario.resolver.executors['endpoint:down'] = _Executor('down.test', 'down-model', 'unused', 18030)
    _offer(scenario, [_route('endpoint:same'), _route('endpoint:down', published=False), _route('endpoint:gone'),
                      *(_route(f'endpoint:other{index}') for index in range(6))])
    with pytest.raises(ValueError) as refused:
        scenario.create()
    text = str(refused.value)
    assert text.startswith(f'reviewer_not_independent: reviewer ra uses the same model ({scenario.worker.route.model})'
                           ' as wa. Connected routes on another model: endpoint:other0 (other-model-0), ')
    assert 'endpoint:other4 (other-model-4). Move the reviewer' in text and 'other5' not in text  # at most 5
    reviewer = next(spec['capsule_id'] for spec in scenario.workloads if spec['workload_id'] == 'ra')
    assert (f"read application.orchestrators.read with action=model_selection and capsule_id={reviewer}, then call "
            "application.orchestrators.manage with action=model_select, that capsule_id, the chosen model_route_ref, "
            "the returned graph_revision as expected_graph_revision, capsule_revision as expected_capsule_revision "
            "and observed_at_ns, and a unique command_id." in text)
    assert 'endpoint:same' not in text and 'endpoint:down' not in text and 'endpoint:gone' not in text
    assert text.endswith('No workflow was queued and no provider was called.')
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    _offer(scenario, [_route('endpoint:same')])
    with pytest.raises(ValueError, match='No connected route on another model; add one or run without a separate '
                                         'reviewer. No workflow was queued'):
        scenario.create()
    assert not scenario.worker.requests and not scenario.reviewer.requests


def test_an_lmstudio_route_is_judged_from_its_manager_s_record_without_an_sdk_call(tmp_path):
    from types import SimpleNamespace
    from agent_rocko.model_provider import ModelRoute
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    from .test_lm_studio_parallel import setup
    manager, sdk, broker, _ = setup(tmp_path / 'lms')
    config = {'contextLength': 32768, 'maxParallelPredictions': 2, 'useUnifiedKvCache': False}
    snapshots = [{'type': 'llm', 'identifier': name, 'instanceReference': name + '-ref', 'modelKey': key,
                  'context_length': 32768, 'load_config': config} for name, key in
                 (('same', 'shared-key'), ('other', 'external-key'))]
    try:
        manager.refresh_external_routes({'loaded': snapshots})  # what the lifecycle's poll observes
        sdk_calls = []
        def forbidden(*args, **kwargs):
            sdk_calls.append(args)
            raise AssertionError('a refusal makes no SDK call')
        sdk.inspect = sdk.loaded = sdk.call = forbidden
        scenario = _Scenario(tmp_path / 'wf', mode='approved')
        # The author is a generic endpoint at LM Studio's origin serving model shared-key: the instance whose recorded
        # key is shared-key is the same model, so only the other instance is on another model.
        scenario.worker.route = ModelRoute('generic.local', sdk.endpoint + '/v1', 'shared-key')
        scenario.reviewer.route = ModelRoute('alias', sdk.endpoint + '/v1', 'shared-key')
        scenario.resolver.configured_model_routes = manager.configured_model_routes
        scenario.resolver.route_statuses = manager.route_statuses
        owner = SimpleNamespace(lm_studio_manager=manager)  # the production resolver's pass-through, on this manager
        scenario.resolver.lmstudio_recorded_route = (
            lambda ref: ProductionModelRouteExecutionResolver.lmstudio_recorded_route(owner, ref))
        with pytest.raises(ValueError) as refused:
            scenario.create()
        text = str(refused.value)
        assert 'Connected routes on another model: model-route:lmstudio/other (external-key). Move' in text
        assert 'lmstudio/same' not in text and sdk_calls == []
    finally:
        for name in ('inspect', 'loaded', 'call'):
            sdk.__dict__.pop(name, None)
        manager.stop()


def test_a_listed_route_differs_from_every_author_the_reviewer_reviews(tmp_path):
    from dataclasses import replace
    from .test_orchestration_workflow import _create_route_bound_capsule
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.reviewer.route = replace(scenario.worker.route, provider_id='alias')  # wa's model
    _create_route_bound_capsule(scenario.fabric, capsule_id='workflow-wb-b', capsule_kind='worker',
                                model_route_ref='model-route:worker-b')
    scenario.resolver.executors['model-route:worker-b'] = _Executor('model-b.test', 'model-b', 'unused', 18050)
    for spec in scenario.workloads:
        if spec['workload_id'] == 'wb':
            spec['capsule_id'] = 'workflow-wb-b'
        if spec['workload_id'] == 'ra':
            spec['depends_on'] = ['wa', 'wb']  # ra reviews both: wa on the reviewer's model, wb on model-b
    scenario.resolver.executors['endpoint:b'] = _Executor('b.alias', 'model-b', 'unused', 18050)  # wb's model
    scenario.resolver.executors['endpoint:c'] = _Executor('c.test', 'model-c', 'unused', 18052)
    _offer(scenario, [_route('endpoint:b'), _route('endpoint:c')])
    with pytest.raises(ValueError) as refused:
        scenario.create()
    assert 'Connected routes on another model: endpoint:c (model-c). Move' in str(refused.value)


def test_a_route_below_the_recovery_minimum_context_is_left_out(tmp_path):
    from dataclasses import replace
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.reviewer.route = replace(scenario.worker.route, provider_id='alias')
    scenario.resolver.executors['endpoint:small'] = _Executor('small.test', 'small-model', 'unused', 18060)
    small, status = _route('endpoint:small')
    _offer(scenario, [({**small, 'context_tokens': 16384}, status)])
    with pytest.raises(ValueError, match='No connected route on another model'):
        scenario.create()  # the default recovery minimum, 32768
    recovery = {'retry_once': True, 'fallback_capsules': {}, 'minimum_context_tokens': 8192, 'privacy': 'route'}
    with pytest.raises(ValueError, match=r'Connected routes on another model: endpoint:small \(small-model\)\. '):
        scenario.create(failure_recovery=recovery)  # the workflow's own minimum


def _run_calls(tmp_path, monkeypatch, feedback=None):
    from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider, _turn_runner
    from agent_rocko import mediated_model_tools
    from agent_rocko.model_provider import ModelMessage, ModelRequest
    from agent_rocko.model_tool_contracts import ModelToolCall
    if feedback is not None:
        monkeypatch.setattr(mediated_model_tools, 'CURRENT_HOST_FEEDBACK_VERSION', feedback)
    env = _environment(tmp_path)
    attempted = []

    def handler(_ctx, args):
        attempted.append(args['value'])
        if args['value'] == 1:
            raise ApplicationServiceError('fixture.invalid', 'value 1 names no item', status=400)
        if args['value'] == 5:  # a refusal that changes each time: never the same one twice
            raise ApplicationServiceError('fixture.invalid', f'value 5 failed {attempted.count(5)}', status=400)
        return {'ok': True}
    # b repeats a unchanged; c succeeds; d is the one retry after a change; e succeeds; f repeats it again.
    # g, i and k are one exact call refused differently each time: each runs.
    calls = [('a', 1), ('b', 1), ('c', 2), ('d', 1), ('e', 2), ('f', 1), ('g', 5), ('h', 2), ('i', 5), ('j', 2),
             ('k', 5)]
    provider = _ScriptedProvider(env.binding.route, [('', (ModelToolCall(i, 'fixture_operation', {'value': v}),))
                                                     for i, v in calls] + [('Done.', ())])
    runner, _ = _turn_runner(env, provider, _fixture_registry(handler), max_turns=16)
    request = ModelRequest('final-refusal-run', (ModelMessage('user', 'Do the work.'),), max_output_tokens=512,
                           stream=False)
    assert runner.run(request).final_result.content == 'Done.'
    return env, provider, runner, request, attempted, (_turn_runner, _fixture_registry, handler)


def test_the_same_refusal_after_a_change_makes_that_exact_call_final(tmp_path, monkeypatch):
    env, provider, runner, request, attempted, (turn_runner, registry, handler) = _run_calls(tmp_path, monkeypatch)
    assert attempted == [1, 2, 1, 2, 5, 2, 5, 2, 5]  # f wasn't run: e's success didn't clear it
    after_d = '\n'.join(m.content for m in provider.requests[4].messages)
    assert after_d.count('This exact call will be refused again.') == 1
    after_f = '\n'.join(m.content for m in provider.requests[6].messages)
    assert ('This exact call met the same refusal twice in this request and is refused for the rest of it; it was '
            'not run again. Its refusal: value 1 names no item' in after_f)
    saved = runner._events(request.request_id)
    restarted, _ = turn_runner(env, provider, registry(handler), max_turns=16)
    assert restarted.run(request).final_result.content == 'Done.' and restarted._events(request.request_id) == saved
    assert attempted == [1, 2, 1, 2, 5, 2, 5, 2, 5]


def test_a_request_on_feedback_nine_keeps_its_clearing_guard(tmp_path, monkeypatch):
    *_, attempted, _ = _run_calls(tmp_path, monkeypatch, feedback=9)
    assert attempted == [1, 2, 1, 2, 1, 5, 2, 5, 2, 5]
