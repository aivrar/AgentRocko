"""Explicit workflow review selection preserves legacy routing and authority."""

from dataclasses import replace

import pytest

from agent_rocko.harness_routing import (
    HarnessPhaseRoute,
    HarnessRoutingError,
    compose_routed_model_prompt,
    default_harness_routing_policy,
)
from agent_rocko.model_provider import ModelMessage, ModelRoute
from agent_rocko.orchestration_review import REVIEW_OUTPUT_INSTRUCTIONS
from agent_rocko.reviewer_contract import REVIEWER_OUTPUT_INSTRUCTIONS
from .test_orchestration_workflow import _Scenario


PHASE = 'operation.repository-analysis.reviewer'
WORKFLOW_SKILL = 'evidence.review.workflow'


def _bind(policy, **kwargs):
    return policy.bind(
        PHASE, ModelRoute('worker.test', 'http://127.0.0.1:18001/v1', 'model'),
        core_system_prompt='Immutable core', **kwargs,
    )


def _system(binding):
    prompt = compose_routed_model_prompt(binding, (
        ModelMessage('system', 'Immutable core'), ModelMessage('user', 'Review evidence.'),
    ))
    assert prompt.messages[0].role == 'system'
    return prompt.messages[0].content


def test_workflow_review_selector_preserves_legacy_and_records_registered_selection():
    policy = default_harness_routing_policy()
    before = policy.as_dict()
    fingerprint = policy.policy_sha256
    legacy = _bind(policy)
    explicit_default = _bind(policy, review_contract=None)
    workflow = _bind(policy, review_contract='orchestration.v2')
    assert legacy.as_dict() == explicit_default.as_dict()
    assert REVIEWER_OUTPUT_INSTRUCTIONS in _system(legacy)
    assert REVIEW_OUTPUT_INSTRUCTIONS not in _system(legacy)
    assert REVIEW_OUTPUT_INSTRUCTIONS in _system(workflow)
    assert REVIEWER_OUTPUT_INSTRUCTIONS not in _system(workflow)
    assert workflow.phase == legacy.phase == PHASE
    assert [skill.skill_id for skill in workflow.selected_skills] == [
        WORKFLOW_SKILL if skill.skill_id == 'evidence.review' else skill.skill_id
        for skill in legacy.selected_skills
    ]
    registered = policy.skill_map[WORKFLOW_SKILL]
    assert registered.version == '1.6.0'
    # Source301: the one rule for what blocks, the same text own-tools reviewers get (cli_job_fabric.REVIEW_BASIS).
    from agent_rocko.orchestration_review import REVIEW_BLOCK_RULE
    assert REVIEW_BLOCK_RULE in _system(workflow) and REVIEW_BLOCK_RULE not in _system(legacy)
    assert registered.instructions.startswith(REVIEW_OUTPUT_INSTRUCTIONS)
    assert registered in workflow.selected_skills
    assert registered in workflow.available_skills
    assert workflow.policy_sha256 == legacy.policy_sha256 == fingerprint
    assert policy.as_dict() == before
    assert policy.policy_sha256 == fingerprint
    assert policy.skill_map['evidence.review'].version == '1.2.0'
    assert policy.skill_map['evidence.review'].instructions == REVIEWER_OUTPUT_INSTRUCTIONS
    assert workflow.as_dict() != legacy.as_dict()


def test_workflow_review_selector_preserves_specialists_and_checks_incompatibility():
    policy = default_harness_routing_policy()
    phase = HarnessPhaseRoute(
        PHASE, 'reviewer.independent', ('evidence.review', 'review.security-observe'),
    )
    policy = replace(policy, phase_routes=tuple(
        phase if item.phase == PHASE else item for item in policy.phase_routes
    ))
    binding = _bind(policy, review_contract='orchestration.v2')
    assert tuple(skill.skill_id for skill in binding.selected_skills) == (
        WORKFLOW_SKILL, 'review.security-observe',
    )
    assert policy.skill_map['review.security-observe'].instructions in _system(binding)
    incompatible = replace(policy, skills=tuple(
        replace(skill, incompatible_skills=(WORKFLOW_SKILL,))
        if skill.skill_id == 'review.security-observe' else skill
        for skill in policy.skills
    ))
    with pytest.raises(HarnessRoutingError, match='incompatible'):
        _bind(incompatible, review_contract='orchestration.v2')


@pytest.mark.parametrize('selector', [True, False, '', 'orchestration.v1', 'unknown', 2])
def test_workflow_review_selector_rejects_unknown_values(selector):
    with pytest.raises(HarnessRoutingError, match='selector'):
        _bind(default_harness_routing_policy(), review_contract=selector)


@pytest.mark.parametrize('fault', ['undeclared', 'disabled', 'unqualified', 'not_allowed', 'no_legacy', 'worker'])
def test_workflow_review_selector_requires_declared_authorized_review_skill(fault):
    policy = default_harness_routing_policy()
    if fault in {'undeclared', 'not_allowed'}:
        policy = replace(
            policy,
            roles=tuple(replace(role, allowed_skills=tuple(
                skill_id for skill_id in role.allowed_skills if skill_id != WORKFLOW_SKILL
            )) if role.role_id == 'reviewer.independent' else role for role in policy.roles),
            skills=tuple(skill for skill in policy.skills
                         if fault != 'undeclared' or skill.skill_id != WORKFLOW_SKILL),
        )
    elif fault in {'disabled', 'unqualified'}:
        policy = replace(policy, skills=tuple(
            replace(skill, enabled=False) if skill.skill_id == WORKFLOW_SKILL and fault == 'disabled'
            else replace(skill, qualified=False) if skill.skill_id == WORKFLOW_SKILL
            else skill for skill in policy.skills
        ))
    elif fault == 'no_legacy':
        policy = replace(policy, phase_routes=tuple(
            replace(phase, skill_ids=tuple(
                skill_id for skill_id in phase.skill_ids if skill_id != 'evidence.review'
            )) if phase.phase == PHASE else phase for phase in policy.phase_routes
        ))
    if fault == 'worker':
        with pytest.raises(HarnessRoutingError, match='independent reviewer'):
            policy.bind(
                'operation.repository-analysis.worker',
                ModelRoute('worker.test', 'http://127.0.0.1:18001/v1', 'model'),
                core_system_prompt='Immutable core', review_contract='orchestration.v2',
            )
    else:
        with pytest.raises(HarnessRoutingError):
            _bind(policy, review_contract='orchestration.v2')
    # The opt-in rejection does not disable the existing phase.
    _bind(policy)


def test_recursive_runtime_prompt_selection_is_explicit_and_does_not_execute(tmp_path):
    scenario = _Scenario(tmp_path)
    runtime = scenario.fabric.harness.runtime
    request_args = dict(
        operation_id='routing-selection', workload_id='ra', attempt=1,
        role='reviewer', routing_phase=PHASE, prompt='Review supplied evidence.',
        max_output_tokens=512, stream=False, executor=scenario.reviewer,
        system_context='Bounded assignment context.',
    )
    _, legacy, _ = runtime._recursive_model_request(**request_args)
    _, workflow, _ = runtime._recursive_model_request(
        **request_args, review_contract='orchestration.v2',
    )
    assert legacy.messages[0].role == workflow.messages[0].role == 'system'
    assert REVIEWER_OUTPUT_INSTRUCTIONS in legacy.messages[0].content
    assert REVIEW_OUTPUT_INSTRUCTIONS not in legacy.messages[0].content
    assert REVIEW_OUTPUT_INSTRUCTIONS in workflow.messages[0].content
    assert REVIEWER_OUTPUT_INSTRUCTIONS not in workflow.messages[0].content
    assert 'Bounded assignment context.' in workflow.messages[0].content
    assert workflow.messages[1:] == legacy.messages[1:]
    assert workflow.request_id == legacy.request_id
    assert workflow.require_json_object is True
    worker_args = dict(request_args, workload_id='wa', role='worker',
                       routing_phase='operation.repository-analysis.worker',
                       executor=scenario.worker)
    _, worker_before, _ = runtime._recursive_model_request(**worker_args)
    with pytest.raises(HarnessRoutingError):
        runtime._recursive_model_request(**worker_args, review_contract='orchestration.v2')
    _, worker_after, _ = runtime._recursive_model_request(**worker_args)
    assert worker_before.as_dict() == worker_after.as_dict()
    assert REVIEW_OUTPUT_INSTRUCTIONS not in worker_after.messages[0].content
    assert scenario.worker.requests == []
    assert scenario.reviewer.requests == []
