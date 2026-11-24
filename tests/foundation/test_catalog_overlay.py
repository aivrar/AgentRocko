"""Immutable dependency proof stays exact after optional catalog additions."""
import copy
import json

import pytest

from agent_rocko.catalog_overlay import additive_overlay_receipt, catalog_overlay_base, overlay_fingerprint
from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
from agent_rocko.rootfs_component_lifecycle import RootfsComponentLifecycleStale
from .test_rootfs_component_lifecycle import _mixed_trial, _trial_reconcile


def extra_catalog(base):
    after = copy.deepcopy(base)
    row = copy.deepcopy(next(r for r in after['components'] if r['id'] == 'inference.strata'))
    row['id'] = 'inference.extra'
    after['components'].append(row)
    return after


def test_preset_only_overlay_preserves_the_exact_component_catalog():
    base=load_optional_component_catalog()
    request={'catalog_fingerprint':overlay_fingerprint(base)}
    receipt=additive_overlay_receipt(base,base,request,
        added_preset_ids=['local.strata-qwen36'],source_revision='a'*64)
    assert receipt['added_component_ids']==[]
    assert receipt['added_preset_ids']==['local.strata-qwen36']
    assert catalog_overlay_base(base,request,receipt)==base
    with pytest.raises(ValueError,match='empty catalog addition'):
        additive_overlay_receipt(base,base,request,source_revision='a'*64)


def test_additive_review_matches_real_authority_and_preserves_guardian_journal(tmp_path):
    base = load_optional_component_catalog()
    before = OptionalComponentStateAuthority(tmp_path, catalog=base)
    before.record_component_state('cli.grok', status='absent', expected_revision=0)
    after = extra_catalog(base)
    state = OptionalComponentStateAuthority(tmp_path, catalog=after)
    request = dict(catalog_fingerprint=overlay_fingerprint(base))
    receipt = additive_overlay_receipt(base, after, request, source_revision='a'*64)
    reviewed = state.review_catalog_transition(base)
    assert reviewed['changes']['components']['added'] == receipt['added_component_ids']
    assert catalog_overlay_base(after, request, receipt) == base
    legacy = state.root/'catalog-recovery.json'
    legacy.write_bytes(b'previous guardian journal')
    state.apply_catalog_transition(base, reviewed, updated_at='2026-10-19T00:00:00+00:00')
    assert legacy.read_bytes() == b'previous guardian journal'
    assert state.observe()['catalog_changed'] is False


@pytest.mark.parametrize('mutation', ['retained', 'groups', 'default', 'selected', 'removed', 'order'])
def test_overlay_refuses_every_unproved_difference(mutation):
    base = load_optional_component_catalog()
    after = extra_catalog(base)
    request = dict(catalog_fingerprint=overlay_fingerprint(base))
    if mutation == 'retained': after['components'][0]['description'] += ' changed'
    if mutation == 'groups': after['shared_dependency_groups'][0]['display_name'] += ' changed'
    if mutation == 'default': after['components'][-1]['default_installed'] = True
    if mutation == 'selected': request['resolved_component_ids'] = ['inference.extra']
    if mutation == 'removed': after['components'].pop(0)
    if mutation == 'order': after['components'][:2] = reversed(after['components'][:2])
    with pytest.raises(ValueError, match='Catalog overlay'):
        additive_overlay_receipt(base, after, request, source_revision='a'*64)


def test_real_mixed_startup_requires_receipt_and_uses_exact_immutable_catalog(tmp_path, monkeypatch):
    trial = _mixed_trial(tmp_path, monkeypatch)
    _trial_reconcile(trial, suffix='base')
    original = trial['state']
    after = extra_catalog(original.catalog)
    state = OptionalComponentStateAuthority(original.state_root, catalog=after)
    reviewed = state.review_catalog_transition(original.catalog)
    state.apply_catalog_transition(original.catalog, reviewed, updated_at='2026-10-19T00:00:00+00:00')
    trial['authority'].state_authority = state
    def reconcile():
        return trial['authority'].reconcile_active_runtime(proof_id='overlay', operation_id='overlay',
            expected_state_revision=state.observe()['revision'], observed_at_ns=101)
    with pytest.raises(RootfsComponentLifecycleStale): reconcile()
    receipt = additive_overlay_receipt(original.catalog, after, trial['request']['component_request'],
        source_revision='a'*64)
    (state.root/'catalog-overlay.json').write_text(json.dumps(receipt), encoding='utf-8')
    reconcile()  # fixture asserts the native proof receives the original catalog
    assert trial['calls'][-1] == trial['report']
    revision = state.observe()['revision']
    reconcile()
    assert state.observe()['revision'] == revision
