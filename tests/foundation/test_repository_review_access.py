"""Source-only review uses the real bounded readers without worker effects."""
from dataclasses import replace

import pytest

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_tool_execution import (
    MediatedToolExecutionError, MediatedToolPermissionDenied,
)
from agent_rocko.mediated_tool_builtin import tool_discovery_version_for_binding
from .test_mediated_tool_execution import _environment, _executor, _fixture_registry
from .test_task_build_routing import fabric as fabric


def test_reviewer_catalog_exposes_source_reads_but_no_worker_effects(fabric):
    policy = default_harness_routing_policy()
    binding = policy.bind('operation.repository-tool.reviewer',
        fabric.harness.runtime.reviewer.route, core_system_prompt='Core',
        review_contract='orchestration.v2')
    _, manifest = fabric._recursive_tool_manifest(
        fabric._retained_capsule('candidate-reviewer'), binding)
    tools = {item['tool_id'] for item in manifest['tools']}
    assert {'repository.read_range', 'repository.search', 'repository.file_hash'} <= tools
    assert not {'application.self_build.prepare', 'application.self_build.prepare_saved',
        'application.self_build.author', 'application.self_build.qualify'} & tools
    assert {item['tool_id'] for item in manifest['tools'] if item['approval_required']} == {
        'application.self_build.review'}
    assert tool_discovery_version_for_binding(binding) >= 42  # Source191: at least; the older mapping stays exact.
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.32.0')) == 24
    legacy = policy.bind('operation.repository-analysis.reviewer', binding.route,
        core_system_prompt='Core', review_contract='orchestration.v2')
    _, old_manifest = fabric._recursive_tool_manifest(
        fabric._retained_capsule('candidate-reviewer'), legacy)
    assert 'repository.read_range' not in {item['tool_id'] for item in old_manifest['tools']}


def test_source_review_reads_exact_lines_and_denies_escape(tmp_path):
    env = _environment(tmp_path)
    binding = default_harness_routing_policy().bind(
        'operation.repository-tool.reviewer', env.binding.route,
        core_system_prompt='Core', review_contract='orchestration.v2')
    env = replace(env, binding=binding)
    executor = _executor(env)
    (env.root / 'source.txt').write_bytes(b'first\nsecond\nthird\n')
    outcome = executor.execute(env.invocation('review-source', tool_id='repository.read_range',
        arguments={'path':'source.txt', 'start_line':2, 'line_count':1}), binding)
    assert outcome.result['content'] == 'second\n'
    assert outcome.result['line_count'] == 1
    (tmp_path / 'outside.txt').write_text('outside', encoding='utf-8')
    with pytest.raises(MediatedToolExecutionError):
        executor.execute(env.invocation('review-escape', tool_id='repository.read_range',
            arguments={'path':'../outside.txt', 'start_line':1, 'line_count':1}), binding)
    assert (tmp_path / 'outside.txt').read_text() == 'outside'


def test_reviewer_cannot_execute_tool_requiring_candidate_write(tmp_path):
    from agent_rocko.mediated_tool_execution import MediatedToolRegistry
    env = _environment(tmp_path)
    binding = default_harness_routing_policy().bind(
        'operation.repository-tool.reviewer', env.binding.route, core_system_prompt='Core')
    env = replace(env, binding=binding)
    calls=[]
    original=_fixture_registry(lambda context, arguments: calls.append(arguments)).resolve('fixture.operation','1.0.0')
    registry=MediatedToolRegistry()
    registry.register(replace(original.definition,
        argument_schema=original.definition.as_dict()['argument_schema'],
        required_authorities=('repository.candidate.write','tool.invoke')),original.handler,
        argument_validator=original.argument_validator)
    registry.seal()
    with pytest.raises(MediatedToolPermissionDenied):
        _executor(env,registry).execute(env.invocation('review-write',tool_id='fixture.operation',
            arguments={'value':1}),binding)
    assert calls==[]
