"""Planning must expose recovery limits without opting in or granting authority."""
from copy import deepcopy
from dataclasses import replace
import json

import pytest

from agent_rocko.mediated_application_services import application_service_tool_catalog, _typed_request
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.model_provider import ModelProviderError
from .test_mediated_application_services import _specialist_service
from .test_orchestration_workflow import _Scenario, _Adapter
from .test_orchestration_workflow_services import _registry, _invoke, _ok, _context, READ
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_workflow_failure_recovery import _scenario, _policy


@pytest.mark.parametrize('policy,status', [
    (None, 'default'), ({}, 'default'), ({'failure_recovery': None}, 'disabled'),
    ({'failure_recovery': _policy(retry_once=False)}, 'disabled'),
    ({'max_repair_rounds': 0, 'failure_recovery': _policy()}, 'no_round_budget'),
    ({'max_repair_rounds': 1, 'failure_recovery': _policy()}, 'planned'),
])
def test_preview_distinguishes_missing_disabled_and_unusable_recovery_without_mutation(tmp_path, policy, status):
    scenario = _Scenario(tmp_path)
    original = deepcopy(policy)
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads, policy=policy)
    recovery = result['recovery']
    assert recovery['status'] == status
    assert recovery['policy_supplied'] == (policy is not None)
    # Source337a triage: Source305 made no fixed round cap (None) the default; 2 was the old default.
    assert recovery['max_repair_rounds'] == (policy or {}).get('max_repair_rounds')
    assert result['provider_called'] is result['workflow_created'] is False
    assert scenario.worker.requests == scenario.reviewer.requests == []
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert policy == original


def test_backup_preview_uses_same_authority_as_creation_and_cannot_widen_role(tmp_path):
    scenario = _scenario(tmp_path, backup=True)
    invalid = {'failure_recovery': _policy(fallback_capsules={'ra': ['backup']})}
    with pytest.raises(ValueError, match='workload role differs from its capsule kind'):
        scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads, policy=invalid)
    with pytest.raises(ValueError, match='workload role differs from its capsule kind'):
        scenario.create(**invalid)
    assert scenario.worker.requests == scenario.reviewer.requests == scenario.backup.requests == []
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


def test_backup_visibility_is_checked_before_any_route_preview(tmp_path, monkeypatch):
    scenario = _scenario(tmp_path, backup=True)
    policy = {'failure_recovery': _policy(fallback_capsules={'wa': ['backup']})}
    seen = []
    require = scenario.fabric.require_capsule_permission
    def visible(**kwargs):
        seen.append(kwargs['capsule_id'])
        if kwargs['capsule_id'] == 'backup':
            raise PermissionError('private backup')
        return require(**kwargs)
    monkeypatch.setattr(scenario.fabric, 'require_capsule_permission', visible)
    def no_route(*args, **kwargs):
        raise AssertionError('Must check caller visibility before resolving routes')
    monkeypatch.setattr(scenario.fabric, '_capsule_model_executor', no_route)
    response = _invoke(_registry(scenario), READ, {'action': 'workload_context', 'owner_capsule_id': 'rocko',
        'workloads': scenario.workloads, 'policy': policy}, _context(principal='system'))
    assert response.status == 403 and 'backup' in seen
    assert scenario.controller._journal(scenario.workflow_id)._read() is None


@pytest.mark.parametrize('value', [None, [], '{', {'max_repair_rounds': True}, {'failure_recovery': {}}])
def test_invalid_explicit_policy_is_refused_without_inference(tmp_path, value):
    scenario = _Scenario(tmp_path)
    response = _invoke(_registry(scenario), READ, {'action': 'workload_context', 'owner_capsule_id': 'rocko',
        'workloads': scenario.workloads, 'policy': value}, _context(principal='system'))
    assert response.status == 400
    assert scenario.worker.requests == scenario.reviewer.requests == []


def test_previewed_reviewer_fallback_preserves_workers_and_finished_review(tmp_path):
    scenario = _scenario(tmp_path)
    # Only one reviewer fails. Completed workers and the other review must survive.
    scenario.worker.reply = scenario.worker_reply
    good_review = scenario.reviewer.reply
    def fail_one(document):
        if document['assignment']['workload_id'] == 'ra':
            raise ModelProviderError('timeout', 'Controlled terminal timeout')
        return good_review(document)
    scenario.reviewer.reply = fail_one
    backup = _Adapter('reviewer', good_review)
    backup.route = replace(backup.route, model='independent-backup')
    backup.native_tool_owner = False
    backup.context_tokens = 32768
    scenario.resolver.executors['model-route:backup-review'] = backup
    _create_route_bound_capsule(scenario.fabric, capsule_id='backup-review', capsule_kind='reviewer', model_route_ref='model-route:backup-review')
    policy = {'max_repair_rounds': 1, 'max_workers': 1, 'deadline_seconds': 180,
              'failure_recovery': _policy(retry_once=False, fallback_capsules={'ra': ['backup-review']})}
    payload = {'action': 'workload_context', 'owner_capsule_id': 'rocko',
               'workloads': json.dumps(scenario.workloads), 'policy': json.dumps(policy)}
    preview = _ok(_invoke(_registry(scenario), READ, payload, _context(principal='system')))
    assert preview['recovery']['status'] == 'planned'
    assert list(next(row for row in preview['recovery']['workloads'] if row['workload_id'] == 'ra')['fallback_capsules']) == ['backup-review']
    assert scenario.worker.requests == scenario.reviewer.requests == backup.requests == []
    scenario.create(**policy)
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert scenario.counts() == {'wa': 1, 'wb': 1, 'ra': 1, 'rb': 1}
    assert len(backup.requests) == 1
    assert result['rounds'][1]['recovery']['decisions'] == [{'workload_id': 'ra',
        'from_capsule_id': 'workflow-ra', 'to_capsule_id': 'backup-review', 'code': 'timeout', 'action': 'fallback'}]
    assert result['resource_status'] == 'clear'
    assert scenario.run()['status'] == 'accepted'
    assert scenario.counts() == {'wa': 1, 'wb': 1, 'ra': 1, 'rb': 1} and len(backup.requests) == 1


@pytest.mark.parametrize('capability,version,digest', [
    ('orchestrators.read', 1, '936e005c867ccd93b744af2f74b4659a34e0f842e474c87e93f3ca5ef3457a35'),
    ('orchestrators.read', 31, 'def5a7da8a472da9e0f675d1b1d7106c156b72850e65943077b3f96f28cb943a'),
    ('orchestrators.read', 36, '3bab61cef9553810f3d0003bcff280005735c39fb83db157ff8e4aefa90b0d16'),
    ('orchestrators.read', 37, '3bab61cef9553810f3d0003bcff280005735c39fb83db157ff8e4aefa90b0d16'),
    # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
    ('orchestrators.manage', 1, 'fe8552b3abf15e4abcde90ca31e727ee39cba18d1ada2f8d0309749dd4e2f4c2'),
    # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
    ('orchestrators.manage', 31, 'f02e767b3379e2d7309c4df3fabb4015f4bc049f2135c8e347f80b2dc52644f2'),
    # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
    ('orchestrators.manage', 36, 'f520be8c9cec786795260fe0d146d357320f3be33e1b66967431c0b962953797'),
    # 11-18 tfix1: pin refreshed after an older ungated edit of the shared workflow-tool texts (auditor decision).
    ('orchestrators.manage', 37, 'f520be8c9cec786795260fe0d146d357320f3be33e1b66967431c0b962953797'),
])
def test_old_planning_catalogs_remain_exact(capability, version, digest):
    catalog = application_service_tool_catalog(_specialist_service(capability, []),
        principal_id='capsule/reviewer', discovery_version=version)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)
    assert registry.catalog_sha256 == digest


def test_only_new_discovery_adds_recovery_planning_guidance():
    old = _typed_request('application.orchestrators.create_workflow', discovery_version=37)
    new = _typed_request('application.orchestrators.create_workflow', discovery_version=38)
    assert 'preview workloads AND' not in old['description']
    assert 'preview workloads AND' in new['description']
    assert old['schema'] == new['schema']  # Guidance, not new mandatory authority.


@pytest.mark.parametrize('backup', [False, True])
def test_preview_explains_why_retry_only_cannot_recover_output_exhaustion(tmp_path, backup):
    from agent_rocko.workflow_failure_recovery import failure_action
    from agent_rocko.provider_failure_receipts import capture_provider_failure
    scenario = _scenario(tmp_path, backup=backup)
    policy = {'max_repair_rounds': 1, 'failure_recovery': _policy(
        fallback_capsules={'wa': ['backup']} if backup else {})}
    result = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads, policy=policy)
    recovery = result['recovery']
    assert recovery['status'] == 'planned' and recovery['retry_once']
    assert 'timeout' in recovery['retryable_provider_codes']
    assert 'output_budget_exhausted' in recovery['fallback_only_provider_codes']
    assert 'context_budget_exhausted' in recovery['fallback_only_provider_codes']
    assert 'output_budget_exhausted' not in recovery['retryable_provider_codes']
    expected = {s['workload_id'] for s in scenario.workloads} - ({'wa'} if backup else set())
    assert set(recovery['workloads_without_fallback']) == expected
    for field, action in [('retryable_provider_codes', 'retry'), ('fallback_only_provider_codes', 'fallback')]:
        for code in recovery[field]:
            assert failure_action(capture_provider_failure(ModelProviderError(code, 'test'))) == action
    assert scenario.worker.requests == scenario.reviewer.requests == []
    assert scenario.broker.snapshot()['active_count'] == 0
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
