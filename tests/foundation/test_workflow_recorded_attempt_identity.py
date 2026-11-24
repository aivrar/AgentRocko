"""Route aliases must not disguise a model already exhausted in this workflow."""
from dataclasses import replace

import pytest

from agent_rocko.model_provider import ModelProviderError
from .test_orchestration_workflow import _Adapter
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_workflow_failure_recovery import _policy, _scenario


@pytest.mark.parametrize('code', ['output_budget_exhausted', 'transport_error'])
def test_rebound_failed_backup_cannot_retry_same_actual_model_under_new_agent(tmp_path, code):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)

    def exhausted(document):
        raise ModelProviderError(code, 'Backup failed before a usable answer')

    scenario.backup.reply = exhausted
    alias = _Adapter('worker', lambda doc: 'Same model disguised by another agent')
    alias.route = scenario.backup.route
    alias.native_tool_owner = False
    alias.context_tokens = 32768
    scenario.resolver.executors['model-route:alias-backup'] = alias
    _create_route_bound_capsule(scenario.fabric, capsule_id='alias-backup', capsule_kind='worker',
                               model_route_ref='model-route:alias-backup')
    plan = scenario.controller.failure_recovery.plan

    def after_failure(config, entry, saved, rounds):
        if entry['round_index'] == 1:
            scenario.backup.route = replace(scenario.backup.route, model='rebound-after-failure')
        return plan(config, entry, saved, rounds)

    scenario.controller.failure_recovery.plan = after_failure
    scenario.create(max_repair_rounds=2, failure_recovery=_policy(retry_once=(code == 'transport_error'),
        fallback_capsules={'wa': ['backup', 'alias-backup']}))
    result = scenario.run()
    assert result['status'] == 'blocked', result
    assert 'recovery_candidates_exhausted' in result['reason']
    assert not alias.requests
    assert len(scenario.backup.requests) == 1
    assert result['resource_status'] == 'clear'
