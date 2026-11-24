"""Finite model/tool limits survive reconstruction and reach the model."""
from pathlib import Path
from dataclasses import replace

import pytest

from agent_rocko.mediated_harness_composition import compose_mediated_harness_operation
from agent_rocko.mediated_model_tools import (
    CURRENT_CONTEXT_VERSION, POLICY_EVENT,
    MediatedModelToolApprovalPending, MediatedModelToolTurnLimit,
    MediatedModelToolWorkload, mediated_model_turn_limit,
)
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_task_budget import _approve, _request
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider


def compose(environment, provider, registry, *, turns=8, calls=32):
    return compose_mediated_harness_operation(
        provider, environment.graph, environment.broker, environment.binding,
        MediatedModelToolWorkload('operation-tool-1', 'tool-workload-1', 1,
                                 environment.lease_id, environment.fencing_token),
        workspace_root=environment.root, registry=registry,
        max_turns=turns, max_total_tool_calls=calls,
    )


@pytest.mark.parametrize('turns,calls', [(2, 32), (8, 1)])
def test_reconstruction_cannot_increase_saved_limits(tmp_path: Path, turns, calls):
    env = _environment(tmp_path)
    writes = []
    def write(_context, arguments):
        writes.append(arguments['value'])
        return {'accepted': arguments['value']}
    registry = _fixture_registry(write, effect='workspace_write')
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('limit-write-one', 'fixture_operation', {'value': 5}),)),
        ('', (ModelToolCall('limit-write-two', 'fixture_operation', {'value': 7}),)),
    ])
    original = compose(env, provider, registry, turns=turns, calls=calls)
    with pytest.raises(MediatedModelToolApprovalPending) as waiting:
        original.runner.run(_request())
    _approve(env, original, waiting.value.invocation)
    resumed = compose(env, provider, registry, turns=12, calls=32)
    with pytest.raises(MediatedModelToolTurnLimit) as stopped:
        resumed.runner.run(_request())
    assert stopped.value.code == 'tool_turn_limit'
    assert writes == [5]
    assert len(provider.requests) == 2


@pytest.mark.parametrize('version', ['2.43.0', '2.57.0'])
def test_legacy_marker_resumes_without_rewriting_provider_messages(tmp_path: Path, version):
    env = _environment(tmp_path)
    env = replace(env, binding=replace(env.binding, policy_version=version,
                                      phase='operation.repository-author.worker'))
    turns = mediated_model_turn_limit(env.binding)
    assert turns == 8
    writes = []
    def write(_context, arguments):
        writes.append(arguments['value'])
        return {'accepted': arguments['value']}
    registry = _fixture_registry(write, effect='workspace_write')
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('legacy-limit-write', 'fixture_operation', {'value': 5}),)),
        ('Complete.', ()),
    ])
    original = compose(env, provider, registry, turns=turns)
    def legacy_policy(run_id, request_hash):
        runner = original.runner
        runner._append(run_id, suffix='context-policy', event_type=POLICY_EVENT, payload={
            **runner._budget_binding(request_hash),
            'workload_id': runner.workload.workload_id,
            'workload_attempt': runner.workload.workload_attempt,
            'context_version': CURRENT_CONTEXT_VERSION,
            'read_tool_definition_sha256': runner._context_read_definitions[CURRENT_CONTEXT_VERSION].definition_sha256,
        }, occurred_at_ns=runner.tool_executor.clock_ns())
        return CURRENT_CONTEXT_VERSION
    original.runner._initialize_context_policy = legacy_policy
    with pytest.raises(MediatedModelToolApprovalPending) as waiting:
        original.runner.run(_request())
    _approve(env, original, waiting.value.invocation)
    result = compose(env, provider, registry, turns=turns).runner.run(_request())
    assert result.final_result.content == 'Complete.'
    assert writes == [5] and len(provider.requests) == 2
    assert all(not m.content.startswith('Host execution limits:')
               for request in provider.requests for m in request.messages)


@pytest.mark.parametrize('turns,calls', [(True, 4), (3, True), (2.0, 4), (3, 4.0)])
def test_limits_require_integer_counts(tmp_path: Path, turns, calls):
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    registry = _fixture_registry(lambda _context, args: args)
    with pytest.raises(ValueError):
        compose(env, provider, registry, turns=turns, calls=calls)
    assert provider.requests == []


def test_model_sees_remaining_limits_and_completed_replay_is_exact(tmp_path: Path):
    env = _environment(tmp_path)
    registry = _fixture_registry(lambda _context, args: {'accepted': args['value']})
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('limit-read', 'fixture_operation', {'value': 5}),)),
        ('Complete.', ()),
    ])
    composition = compose(env, provider, registry, turns=3, calls=4)
    outcome = composition.runner.run(_request())
    expected = ['Model turn 1 of 3; 4 tool calls remain.',
                'Model turn 2 of 3; 3 tool calls remain.']
    for request, text in zip(provider.requests, expected, strict=True):
        hints = [m for m in request.messages if m.content.startswith('Host execution limits:')]
        assert len(hints) == 1
        assert hints[0].role == 'user'
        assert text in hints[0].content
    replay = compose(env, provider, registry, turns=8, calls=32).runner.run(_request())
    assert replay == replace(outcome, replayed=True)
    assert len(provider.requests) == 2


def test_author_can_finish_after_eighth_turn_and_replay_saved_limit(tmp_path):
    env = _environment(tmp_path)
    env = replace(env, binding=replace(env.binding, phase='operation.repository-author.worker'))
    turns = mediated_model_turn_limit(env.binding)
    assert turns == 24
    registry = _fixture_registry(lambda _context, args: {'accepted': args['value']})
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall(f'author-read-{i}', 'fixture_operation', {'value': i}),))
        for i in range(9)
    ] + [('Candidate prepared.', ())])
    outcome = compose(env, provider, registry, turns=turns).runner.run(_request())
    assert outcome.turn_count == 10
    assert outcome.final_result.content == 'Candidate prepared.'
    assert compose(env, provider, registry, turns=8).runner.run(_request()) == replace(outcome, replayed=True)
    assert len(provider.requests) == 10
    # A worker's own limit is the 24 above. The runner's outer bound is the owner chat's.
    with pytest.raises(ValueError):
        compose(env, provider, registry, turns=49)


@pytest.mark.parametrize('version,phase,expected', [
    ('2.33.0', 'operation.repository-author.worker', 8),
    *[(f'2.{minor}.0', 'operation.repository-author.worker', 12) for minor in range(34, 43)],
    *[(f'2.{minor}.0', 'operation.repository-author.worker', 8) for minor in range(43, 58)],
    *[(version, 'operation.repository-author.worker', 12)
      for version in ('2.58.0', '2.58.1', '2.59.0', '2.100.0')],
    *[('2.58.0', phase, 8) for phase in (
        'chat', 'operation.reasoning.worker', 'operation.repository-validation.worker',
        'operation.repository-tool.reviewer', 'operation.ui-author.worker', 'operation.test-author.worker',
    )],
    ('2.34.0', 'operation.repository-validation.worker', 8),
    ('2.34.0', 'operation.repository-tool.reviewer', 8),
    ('2.34.0', 'chat.default', 8),
])
def test_author_limit_and_resource_reservation_use_same_versioned_binding(tmp_path, monkeypatch, version, phase, expected):
    from agent_rocko.mediated_model_tools import mediated_tool_schema_reservation_bytes
    from agent_rocko.orchestrator_fabric import OrchestratorFabric
    env = _environment(tmp_path)
    binding = replace(env.binding, policy_version=version, phase=phase)
    assert mediated_model_turn_limit(binding) == expected
    fabric = object.__new__(OrchestratorFabric)
    monkeypatch.setattr(fabric, '_recursive_routing_binding', lambda *a, **k: binding)
    monkeypatch.setattr(fabric, '_recursive_tool_manifest', lambda *a: (None, {'tools': [{'tool_id': 'repository.read_range'}]}))
    provider = _ScriptedProvider(binding.route, [])
    assert fabric._recursive_tool_input_bytes(None, phase, 'worker', provider, max_output_tokens=4096) == (
        expected * mediated_tool_schema_reservation_bytes(provider, max_output_tokens=4096))


@pytest.mark.parametrize('version', ['2.43.0', '2.57.0'])
def test_saved_eight_turn_author_run_cannot_gain_turns_on_reconstruction(tmp_path, version):
    env = _environment(tmp_path)
    env = replace(env, binding=replace(env.binding, policy_version=version,
                                      phase='operation.repository-author.worker'))
    completed_calls = []
    def read(_context, args):
        completed_calls.append(args['value'])
        return {'accepted': args['value']}
    registry = _fixture_registry(read)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall(f'saved-author-read-{i}', 'fixture_operation', {'value': i}),))
        for i in range(1, 9)
    ])
    original = compose(env, provider, registry, turns=mediated_model_turn_limit(env.binding))
    context_messages = original.runner._context_messages
    def interrupt(base, messages, sha, turn, promoted, **kwargs):
        if turn == 2:
            raise RuntimeError('interrupted after first saved author turn')
        return context_messages(base, messages, sha, turn, promoted, **kwargs)
    original.runner._context_messages = interrupt
    with pytest.raises(RuntimeError, match='interrupted after first saved author turn'):
        original.runner.run(_request())
    marker = next(event for event in original.runner._events(_request().request_id)
                  if event.event_type == POLICY_EVENT)
    assert marker.payload['run_limits']['max_turns'] == 8
    # Even a larger reconstructed runner cannot override the saved run limit.
    resumed = compose(env, provider, registry, turns=12)
    with pytest.raises(MediatedModelToolTurnLimit):
        resumed.runner.run(_request())
    assert len(provider.requests) == 8
    assert completed_calls == list(range(1, 8))
    assert 'Model turn 8 of 8;' in next(message.content for message in provider.requests[-1].messages
                                      if message.content.startswith('Host execution limits:'))
    assert [event for event in resumed.runner._events(_request().request_id)
            if event.event_type == POLICY_EVENT] == [marker]


@pytest.mark.parametrize('version', [
    '2.058.0', '2.58.00', '2.58', '2.58.0-rc1', '2.58.0+build', '3.0.0', '12.58.0',
])
def test_author_allowance_requires_a_canonical_stable_default_policy_version(tmp_path, version):
    env = _environment(tmp_path)
    binding = replace(env.binding, policy_version=version, phase='operation.repository-author.worker')
    assert mediated_model_turn_limit(binding) == 8


def test_another_policy_does_not_inherit_default_author_allowance(tmp_path):
    env = _environment(tmp_path)
    binding = replace(env.binding, policy_id='custom.default', policy_version='2.58.0',
                      phase='operation.repository-author.worker')
    assert mediated_model_turn_limit(binding) == 8
