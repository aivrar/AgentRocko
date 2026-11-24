"""Native pool aliases/reloads must retain the exact model identity for review."""
from types import SimpleNamespace

import pytest

from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_harness_runtime import ModelHarnessRuntime
from agent_rocko.model_provider import ModelRoute, review_identities_conflict
from .test_inference_model_fleet import _configuration, _composition, _manager, _ready_record
from .test_workflow_failure_recovery import _policy
from .test_workflow_sequential_recovery_preview import _with_review_backup


def _native(key, alias, port=18202):
    return ModelRoute('agent-rocko-local', f'http://127.0.0.1:{port}/v1', alias,
                      model_key=key)


def test_native_binding_carries_weight_identity_from_durable_fleet_record(tmp_path, monkeypatch):
    config = _configuration(18531)
    manager = _manager(tmp_path, _composition(tmp_path))
    record = _ready_record(config)
    monkeypatch.setattr(manager, '_record_for_route', lambda _: record)
    monkeypatch.setattr(manager, 'status', lambda *args, **kwargs: {
        'published': True, 'worker_generation': 1})
    assert manager.execution_binding(config.route_ref).route.model_key == record['model_content_identity_sha256']


def test_same_native_weights_cannot_review_themselves_on_another_port(tmp_path):
    first = SimpleNamespace(route=_native('a' * 64, 'pool-a', 18531), execute=lambda request: None)
    second = SimpleNamespace(route=_native('a' * 64, 'pool-b', 18532), execute=lambda request: None)
    with pytest.raises(ValueError, match='independently identified'):
        ModelHarnessRuntime(HarnessEventStore(tmp_path / 'fixed.sqlite3'), first,
                            reviewer=second, artifact_root=tmp_path / 'artifacts')
    assert not review_identities_conflict(first.route.review_identity,
        _native('b' * 64, 'pool-a', 18533).review_identity)


@pytest.mark.parametrize('same_weights', [True, False])
def test_native_review_recovery_uses_saved_weights_across_aliases(tmp_path, same_weights):
    scenario, reviewer = _with_review_backup(tmp_path, shared=False)
    statuses = scenario.resolver.route_statuses
    scenario.resolver.route_statuses = lambda: [dict(row, request_context_tokens=32768)
                                               for row in statuses()]
    scenario.backup.route = _native('a' * 64, 'pool-author')
    reviewer.route = _native(('a' if same_weights else 'b') * 64, 'pool-reviewer')
    scenario.create(max_repair_rounds=2, failure_recovery=_policy(
        retry_once=False, fallback_capsules={'wa': ['backup'], 'ra': ['review-backup']}))
    result = scenario.run()
    if same_weights:
        assert result['status'] == 'blocked', result
        assert 'reviewer_not_independent' in result['reason']
        assert not reviewer.requests
    else:
        assert result['status'] == 'accepted', result['reason']
        assert len(reviewer.requests) == 1
    assert len(scenario.backup.requests) == 1
    assert result['resource_status'] == 'clear'


def test_legacy_native_identity_remains_usable_but_cannot_prove_native_independence():
    unknown = _native(None, 'old-pool').review_identity
    assert review_identities_conflict(unknown, _native('a' * 64, 'new-pool', 18532).review_identity)
    assert not review_identities_conflict(unknown,
        ModelRoute('hosted.test', 'http://127.0.0.1:18201/v1', 'other-model').review_identity)


def test_saved_primary_binds_loaded_fingerprint_without_implicit_loading(tmp_path):
    from dataclasses import replace
    from agent_rocko.local_primary import LocalPrimaryExecutor
    from .test_managed_local_primary import Fleet
    config = _configuration(18561)
    fleet = Fleet(config)
    primary = LocalPrimaryExecutor(fleet, config)
    assert primary.route.model_key is None and fleet.calls == []
    fleet.ready()
    fleet.binding = replace(fleet.binding,
        route=replace(fleet.binding.route, model_key='a' * 64))
    bound = primary.bind_caller('alice')
    assert bound.route.model_key == 'a' * 64 and fleet.calls == []
    fleet.binding = replace(fleet.binding,
        route=replace(fleet.binding.route, model='other-load'))
    from agent_rocko.model_provider import ModelProviderError
    with pytest.raises(ModelProviderError, match='differs'):
        primary.bind_caller('alice')
