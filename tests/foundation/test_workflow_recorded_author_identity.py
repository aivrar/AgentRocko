"""Recovery must compare a reviewer with the model that actually wrote saved work."""
from dataclasses import replace
from copy import deepcopy
from types import SimpleNamespace

import pytest

from .test_workflow_failure_recovery import _policy, _scenario
from .test_workflow_sequential_recovery_preview import _with_review_backup


@pytest.mark.parametrize('same_author', [True, False])
def test_reviewer_independence_survives_completed_backup_route_rebinding(tmp_path, same_author):
    scenario, review_backup = _with_review_backup(tmp_path, shared=same_author)
    fail_review = scenario.reviewer.reply
    author_route = scenario.backup.route

    def rebind_after_output(document):
        if document['assignment']['workload_id'] == 'ra':
            # The worker already completed. Rebinding its backup route is not a
            # change to any original primary route or capsule authority.
            scenario.backup.route = (replace(author_route, model='new-model-after-output')
                                     if same_author else review_backup.route)
        return fail_review(document)

    scenario.reviewer.reply = rebind_after_output
    scenario.create(max_repair_rounds=2, max_workers=1, failure_recovery=_policy(
        retry_once=False, fallback_capsules={'wa': ['backup'], 'ra': ['review-backup']}))
    result = scenario.run()
    if same_author:
        assert result['status'] == 'blocked', result
        assert 'recovery_reviewer_not_independent' in result['reason']
        assert not review_backup.requests
    else:
        assert result['status'] == 'accepted', result['reason']
        assert len(review_backup.requests) == 1
    assert result['outputs']['wa']['capsule_id'] == 'backup'
    assert len(scenario.backup.requests) == 1
    assert result['resource_status'] == 'clear'


@pytest.mark.parametrize('damage', ['artifact', 'attempt', 'missing_route', 'missing_completion', 'missing_binding', 'different_model'])
def test_saved_author_requires_the_exact_output_and_matching_model_receipts(tmp_path, monkeypatch, damage):
    scenario = _scenario(tmp_path, code='output_budget_exhausted', backup=True)
    scenario.create(failure_recovery=_policy(fallback_capsules={'wa': ['backup']}))
    result = scenario.run()
    assert result['status'] == 'accepted'
    receipt = deepcopy(result['outputs']['wa'])
    recovery = scenario.controller.failure_recovery
    author = recovery.recorded_output_route(receipt)
    assert recovery._review_identity(author) == recovery._review_identity(scenario.backup.route)
    assert author.provider_id == scenario.backup.route.provider_id
    assert author.privacy == scenario.backup.route.privacy
    # Changing live routing cannot change the historical author or require it to load.
    scenario.resolver.resolve = lambda *a, **k: (_ for _ in ()).throw(AssertionError('No live route lookup'))
    assert recovery.recorded_output_route(receipt) == author
    if damage == 'artifact':
        receipt['artifact']['sha256'] = '0' * 64
    elif damage == 'attempt':
        receipt['attempt'] += 1
    else:
        read = scenario.fabric.event_store.read_stream

        def damaged(stream):
            events = []
            for event in read(stream):
                payload = event.payload
                if payload.get('workload_id') == receipt['workload_id']:
                    if damage == 'missing_route' and event.event_type == 'recursive.model.accepted':
                        continue
                    if damage == 'missing_completion' and event.event_type == 'recursive.model.completed':
                        continue
                    if damage in {'missing_binding', 'different_model'} and event.event_type == 'recursive.model.accepted':
                        payload = deepcopy(payload)
                        if damage == 'missing_binding':
                            payload['routing_receipt'] = None
                        else:
                            payload['routing_receipt']['route']['requested_model'] = 'not-the-recorded-model'
                        event = SimpleNamespace(event_type=event.event_type, payload=payload)
                events.append(event)
            return events

        monkeypatch.setattr(scenario.fabric.event_store, 'read_stream', damaged)
    with pytest.raises(ValueError, match='recorded_output_'):
        recovery.recorded_output_route(receipt)
