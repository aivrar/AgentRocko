"""Opaque native defaults cannot prove review or fallback model independence."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelRoute
from agent_rocko.recorded_model_identity import recorded_output_route
from .test_orchestration_workflow import _Scenario
from .test_workflow_failure_recovery import _policy, _scenario
from .test_workflow_sequential_recovery_preview import _with_review_backup


_NATIVE_PROVIDERS = ('openai.codex-cli', 'xai.grok-cli', 'anthropic.claude-sdk')


def _native(model, provider='openai.codex-cli'):
    port = {'openai.codex-cli': 18202, 'xai.grok-cli': 18203,
            'anthropic.claude-sdk': 18204}.get(provider, 18202)
    return ModelRoute(provider, f'http://127.0.0.1:{port}/v1', model)


def _bind(adapter, route):
    execute = adapter.execute
    adapter.route = route

    def consistent_result(*args, **kwargs):
        result = execute(*args, **kwargs)
        return replace(result, provider_id=adapter.route.provider_id,
                       endpoint_origin=adapter.route.endpoint_origin,
                       requested_model=adapter.route.model, observed_model=adapter.route.model,
                       privacy=adapter.route.privacy)

    adapter.execute = consistent_result


@pytest.mark.parametrize('provider', _NATIVE_PROVIDERS)
@pytest.mark.parametrize('default_role', ['worker', 'reviewer'])
def test_fixed_admission_refuses_opaque_native_pair_without_inference(tmp_path, provider, default_role):
    worker = _native('configured-default' if default_role == 'worker' else 'named-model', provider)
    reviewer = _native('configured-default' if default_role == 'reviewer' else 'named-model', provider)
    # Identity tuples remain the published requested-route values.
    assert worker.review_identity == (
        (worker.endpoint_origin, worker.model), (provider, worker.endpoint_origin, worker.model))
    assert worker.review_identity != reviewer.review_identity
    def execute(*args, **kwargs):
        pytest.fail('Admission must not call a model')
    with pytest.raises(ValueError, match='independently identified'):
        ModelHarnessRuntime(HarnessEventStore(tmp_path / 'events.sqlite3'),
                            SimpleNamespace(route=worker, execute=execute),
                            reviewer=SimpleNamespace(route=reviewer, execute=execute))


@pytest.mark.parametrize('provider', _NATIVE_PROVIDERS)
@pytest.mark.parametrize('default_role', ['worker', 'reviewer'])
def test_preview_and_create_refuse_opaque_native_pair_before_work(tmp_path, provider, default_role):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.worker.route = _native(
        'configured-default' if default_role == 'worker' else 'named-model', provider)
    scenario.reviewer.route = _native(
        'configured-default' if default_role == 'reviewer' else 'named-model', provider)
    preview = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    assert preview['review_independence']['status'] == 'conflicts'
    assert preview['review_independence']['conflict_count'] == 2
    with pytest.raises(ValueError, match='reviewer_not_independent'):
        scenario.create()
    assert scenario.controller._journal(scenario.workflow_id)._read() is None
    assert not scenario.worker.requests and not scenario.reviewer.requests
    assert scenario.broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('provider', _NATIVE_PROVIDERS)
@pytest.mark.parametrize("tools", ["ar", "own"])
def test_saved_old_plan_refuses_native_reviewer_before_dispatch(tmp_path, monkeypatch, provider, tools):
    scenario = _Scenario(tmp_path, mode='approved')
    _bind(scenario.worker, _native('named-author', provider))
    if tools == "own":
        from .test_reviewer_refused_at_start_moves import _own_on
        jobs, started = _own_on(monkeypatch, provider)
    _bind(scenario.reviewer, _native('named-model', provider))
    with monkeypatch.context() as legacy:
        legacy.setattr(scenario.controller, '_primary_review_independence',
                       lambda *a: {'conflict_count': 0, 'unavailable_pair_count': 0})
        scenario.create()
    outcome = scenario.run()
    assert outcome['status'] == 'blocked', outcome
    assert not scenario.reviewer.requests
    assert outcome['outputs']['wa']['role'] == 'worker'
    author = recorded_output_route(scenario.fabric, outcome['outputs']['wa'])
    assert author.model == 'named-author' and author.provider_id == provider
    if tools == 'own':
        assert not jobs and not started
    assert outcome['resource_status'] == 'clear'


@pytest.mark.parametrize('worker,reviewer', [
    (_native('configured-default'), _native('configured-default', 'xai.grok-cli')),
    (_native('named-a'), _native('named-b', 'anthropic.claude-sdk')),
    (_native('configured-default', 'hosted.provider'), _native('named-model', 'hosted.provider')),
])
def test_explicit_different_models_other_providers_and_hosted_defaults_remain_allowed(tmp_path, worker, reviewer):
    def execute(*args, **kwargs):
        pytest.fail('Metadata check must not call a model')
    runtime = ModelHarnessRuntime(HarnessEventStore(tmp_path / 'fixed.sqlite3'),
                                 SimpleNamespace(route=worker, execute=execute),
                                 reviewer=SimpleNamespace(route=reviewer, execute=execute))
    assert runtime.worker.route == worker
    scenario = _Scenario(tmp_path / 'workflow', mode='approved')
    scenario.worker.route, scenario.reviewer.route = worker, reviewer
    preview = scenario.controller.preview_context(owner_capsule_id='rocko', workloads=scenario.workloads)
    assert preview['review_independence']['status'] == 'compatible'
    assert scenario.create()['has_run_request'] is False
    assert not scenario.worker.requests and not scenario.reviewer.requests


def test_exhausted_default_cannot_return_as_an_explicit_backup(tmp_path):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)
    _bind(scenario.worker, _native('configured-default'))
    _bind(scenario.backup, _native('named-model'))
    policy = {'failure_recovery': _policy(retry_once=False, fallback_capsules={'wa': ['backup']})}
    preview = scenario.controller.preview_context(owner_capsule_id='rocko',
                                                  workloads=scenario.workloads, policy=policy)
    backup = preview['recovery']['backup_independence']
    assert backup['status'] == 'conflicts'
    assert backup['conflicts'][0]['reason'] == 'model_identity_unresolved'
    scenario.create(**policy)
    outcome = scenario.run()
    assert outcome['status'] == 'blocked' and 'recovery_candidates_exhausted' in outcome['reason']
    assert not scenario.backup.requests
    assert outcome['resource_status'] == 'clear'


def test_recovery_compares_reviewer_with_saved_opaque_author_after_rebinding(tmp_path):
    scenario, backup_review = _with_review_backup(tmp_path, shared=False)
    _bind(scenario.backup, _native('configured-default'))
    _bind(backup_review, _native('named-model'))
    fail_review = scenario.reviewer.reply

    def rebind_completed_author(document):
        if document['assignment']['workload_id'] == 'ra':
            scenario.backup.route = _native('different-after-output')
        return fail_review(document)

    scenario.reviewer.reply = rebind_completed_author
    policy = {'max_repair_rounds': 2, 'max_workers': 1, 'failure_recovery': _policy(
        retry_once=False, fallback_capsules={'wa': ['backup'], 'ra': ['review-backup']})}
    preview = scenario.controller.preview_context(owner_capsule_id='rocko',
                                                  workloads=scenario.workloads, policy=policy)
    assert preview['recovery']['backup_independence']['fallback_combinations']['status'] == 'conflicts'
    scenario.create(**policy)
    outcome = scenario.run()
    assert outcome['status'] == 'blocked' and 'recovery_reviewer_not_independent' in outcome['reason']
    assert len(scenario.backup.requests) == 1 and not backup_review.requests
    assert recorded_output_route(scenario.fabric, outcome['outputs']['wa']).model == 'configured-default'
    assert outcome['resource_status'] == 'clear'


def test_changed_default_is_not_proof_of_same_model_for_retry_once(tmp_path):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)
    _bind(scenario.backup, _native('configured-default'))
    from agent_rocko.model_provider import ModelProviderError

    def fail(document):
        raise ModelProviderError('transport_error', 'Transient failure')

    scenario.backup.reply = fail
    plan = scenario.controller.failure_recovery.plan

    def rebind_failed_default(config, entry, saved, rounds):
        if entry['round_index'] == 1:
            scenario.backup.route = _native('named-model')
        return plan(config, entry, saved, rounds)

    scenario.controller.failure_recovery.plan = rebind_failed_default
    scenario.create(max_repair_rounds=2, failure_recovery=_policy(
        retry_once=True, fallback_capsules={'wa': ['backup']}))
    outcome = scenario.run()
    assert outcome['status'] == 'blocked' and 'recovery_candidates_exhausted' in outcome['reason']
    assert len(scenario.backup.requests) == 1
    assert outcome['resource_status'] == 'clear'


def test_unchanged_default_can_still_retry_a_transient_failure(tmp_path):
    scenario = _scenario(tmp_path, code='transport_error')
    _bind(scenario.worker, _native('configured-default'))
    scenario.create(failure_recovery=_policy())
    outcome = scenario.run()
    assert outcome['status'] == 'accepted', outcome['reason']
    assert scenario.counts()['wa'] == 2 and scenario.counts()['wb'] == 1
    assert outcome['rounds'][1]['recovery']['decisions'][0]['action'] == 'retry'
    assert outcome['resource_status'] == 'clear'
