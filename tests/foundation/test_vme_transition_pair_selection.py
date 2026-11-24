"""Repair builder-created unnamed transitions through the native revision fence."""
from copy import deepcopy
import json

import pytest

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.application_services import ApplicationServiceError
from .test_vme_application_services import _runtime
from .test_vme_layers import _apply, _image


def _saved_pair(tmp_path, *, duration=True, duplicate=False):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    for name, start in [('scene-1', 0), ('scene-1-repeat-3', 2), ('scene-2', 4)]:
        _image(artifacts, projects, bindings, context, name, 0, start)
    timeline = deepcopy(projects.load_current()['project']['timeline'])
    pair = {'schema': 'vme.transition-pair/1', 'from_clip_id': 'scene-1',
            'to_clip_id': 'scene-2', 'type': 'dissolve'}
    if duration:
        pair['duration'] = 0.5
    timeline['transition_pairs'] = [pair, deepcopy(pair)] if duplicate else [pair]
    _apply(projects, bindings, context, {'type': 'replace_timeline', 'timeline': timeline}, 'saved-pair')
    return projects, bindings, context


def _command():
    return {'type': 'update_transition', 'collection': 'transition_pairs',
            'from_clip_id': 'scene-1', 'to_clip_id': 'scene-2',
            'patch': {'from_clip_id': 'scene-1-repeat-3'}}


def test_unnamed_pair_example_preview_apply_replay_and_exact_undo(tmp_path):
    projects, bindings, context = _saved_pair(tmp_path)
    before = projects.load_current()
    native = bindings['vme.timeline'].handler
    preflight = native(context, {'action': 'render_preflight', 'project': {'kind': 'current'}})
    assert not preflight['preflight']['ok']
    assert 'not between adjacent visual clips' in preflight['preflight']['errors'][0]
    payload = deepcopy(next(e['payload'] for e in load_api_examples()['examples']
                            if e['id'] == 'vme-timeline-transition-pair-repair'))
    assert len(json.dumps(payload, separators=(',', ':'))) < 4096
    assert payload['command'] == _command()
    payload.pop('expected_revision')
    payload.update(project={'kind': 'current'}, expected_change_token=before['change_token'])
    preview = native(context, {**payload, 'action': 'preview'})
    assert preview['affected_entity_ids']
    assert projects.load_current() == before
    applied = native(context, payload)
    assert native(context, payload) == applied
    after = projects.load_current()['project']
    assert after['timeline']['clips'] == before['project']['timeline']['clips']
    assert 'id' not in after['timeline']['transition_pairs'][0]
    good = native(context, {'action': 'render_preflight', 'project': {'kind': 'current'}})
    assert good['preflight']['ok']
    assert good['preflight']['estimates']['transition_count'] == 1
    with pytest.raises(ApplicationServiceError):
        native(context, {**payload, 'command_id': 'stale', 'idempotency_key': 'stale'})
    _apply(projects, bindings, context, applied['inverse'], 'undo-pair')
    assert projects.load_current()['project']['timeline'] == before['project']['timeline']


def test_unnamed_pair_optional_field_is_removed_by_inverse(tmp_path):
    projects, bindings, context = _saved_pair(tmp_path, duration=False)
    before = projects.load_current()['project']['timeline']
    command = _command()
    command['patch']['duration'] = 0.4
    result = _apply(projects, bindings, context, command, 'add-duration')
    assert result['inverse']['from_clip_id'] == 'scene-1-repeat-3'
    assert result['inverse']['remove_fields'] == ['duration']
    _apply(projects, bindings, context, result['inverse'], 'undo-duration')
    assert projects.load_current()['project']['timeline'] == before


@pytest.mark.parametrize('collection', ['transitions', 'transition_pairs'])
def test_id_selected_optional_field_undo_and_redo_preserve_absence_and_order(tmp_path, collection):
    projects, bindings, context = _saved_pair(tmp_path, duration=False)
    timeline = deepcopy(projects.load_current()['project']['timeline'])
    pair = {**timeline['transition_pairs'][0], 'id': 'named-pair'}
    timeline['transition_pairs'] = []
    timeline[collection] = [pair, {**pair, 'id': 'other-pair'}]
    _apply(projects, bindings, context, {'type': 'replace_timeline', 'timeline': timeline}, 'named-pairs')
    before = deepcopy(projects.load_current()['project']['timeline'])
    result = _apply(projects, bindings, context, {'type': 'update_transition', 'collection': collection,
        'transition_id': 'named-pair', 'patch': {'duration': 0.4}}, 'named-duration')
    after = deepcopy(projects.load_current()['project']['timeline'])
    undone = _apply(projects, bindings, context, result['inverse'], 'undo-named-duration')
    assert projects.load_current()['project']['timeline'] == before
    _apply(projects, bindings, context, undone['inverse'], 'redo-named-duration')
    assert projects.load_current()['project']['timeline'] == after


@pytest.mark.parametrize('remove_fields', [['id'], ['duration']])
def test_id_transition_removal_refuses_identity_or_patch_overlap_without_effect(tmp_path, remove_fields):
    projects, bindings, context = _saved_pair(tmp_path)
    timeline = deepcopy(projects.load_current()['project']['timeline'])
    timeline['transition_pairs'][0]['id'] = 'named-pair'
    _apply(projects, bindings, context, {'type': 'replace_timeline', 'timeline': timeline}, 'named-pair')
    before = projects.load_current()
    with pytest.raises(ApplicationServiceError):
        _apply(projects, bindings, context, {'type': 'update_transition', 'collection': 'transition_pairs',
            'transition_id': 'named-pair', 'patch': {'duration': 0.4}, 'remove_fields': remove_fields}, 'refused-remove')
    assert projects.load_current() == before


@pytest.mark.parametrize('changes,duplicate', [
    ({'transition_id': 'also-an-id'}, False),
    ({'to_clip_id': None}, False),
    ({'from_clip_id': 'absent'}, False),
    ({'collection': 'transitions'}, False),
    ({'patch': {'id': 'injected'}}, False),
    ({'patch': {'from_clip_id': 'absent'}}, False),
    ({'remove_fields': ['from_clip_id']}, False),
    ({}, True),
])
def test_pair_selector_refusals_have_no_saved_effect(tmp_path, changes, duplicate):
    projects, bindings, context = _saved_pair(tmp_path, duplicate=duplicate)
    before = projects.load_current()
    with pytest.raises(ApplicationServiceError):
        _apply(projects, bindings, context, {**_command(), **changes}, 'refused-pair')
    assert projects.load_current() == before


def test_endpoint_patch_cannot_make_selector_ambiguous(tmp_path):
    projects, bindings, context = _saved_pair(tmp_path)
    timeline = deepcopy(projects.load_current()['project']['timeline'])
    timeline['transition_pairs'].append({**timeline['transition_pairs'][0],
                                         'from_clip_id': 'scene-1-repeat-3'})
    _apply(projects, bindings, context, {'type': 'replace_timeline', 'timeline': timeline}, 'second-pair')
    before = projects.load_current()
    with pytest.raises(ApplicationServiceError):
        _apply(projects, bindings, context, _command(), 'collision')
    assert projects.load_current() == before
