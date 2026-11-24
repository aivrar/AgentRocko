"""Historical loads must not crowd live models out of the agent's read budget."""
import copy
import json

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.lm_studio_application_service import handle_lm_studio
from agent_rocko.mediated_application_services import _bounded_tool_result
from .test_lm_studio_application_service import context
from .test_lm_studio_lifecycle import owned as owned, load


def test_compact_history_pages_preserve_live_instances_and_original_recovery_data(owned):
    manager, sdk, _ = owned
    original = load(manager)
    live_id = original['instance_id']
    raw = manager._get(live_id)
    raw['request']['config']['promptTemplate'] = {'template': 'private-template-' * 3000}
    raw['snapshot']['load_config']['promptTemplate'] = copy.deepcopy(raw['request']['config']['promptTemplate'])
    manager._save(raw)
    with manager._db() as db:
        for index in range(70):
            record = copy.deepcopy(raw)
            identity = f'history-{index}'
            record.update(instance_id=identity, command_key=identity, state='released' if index % 2 else 'rejected')
            db.execute('INSERT INTO instances VALUES (?,?,?,?,?)',
                       (identity, identity, identity, json.dumps(record), record['state']))
    before = manager.status(live_id)
    records = []
    cursor = None
    while True:
        value = manager.compact_status(before_rowid=cursor)
        assert [row['instance_id'] for row in value['active']] == [live_id]
        assert value['history_counts'] == {'released': 35, 'rejected': 35}
        assert len(value['history']) <= 16
        assert len(json.dumps(value['history'], separators=(',', ':')).encode()) <= 8192
        assert len(json.dumps(value).encode()) < 16 * 1024
        assert 'private-template-' not in json.dumps(value)
        assert all('request' not in row and 'snapshot' not in row for row in value['history'])
        records.extend(row['instance_id'] for row in value['history'])
        if not value['has_more']:
            assert value['next_before_rowid'] is None
            break
        assert cursor is None or value['next_before_rowid'] < cursor
        cursor = value['next_before_rowid']
    assert records == [f'history-{index}' for index in reversed(range(70))]
    assert manager.status(live_id) == before
    assert manager._get(live_id)['request']['config']['promptTemplate'] == raw['request']['config']['promptTemplate']
    assert sdk.loads == 1 and sdk.unloads == []


@pytest.mark.parametrize('separate,expected', [(False, 8192), (True, 16384)])
def test_summary_distinguishes_requested_context_from_confirmed_per_prediction_context(owned, separate, expected):
    manager, _, _ = owned
    loaded = load(manager)
    raw = manager._get(loaded['instance_id'])
    raw['request']['config']['contextLength'] = 16384
    raw['snapshot'].update(context_length=16384, load_config={
        'contextLength': 16384, 'maxParallelPredictions': 2, 'useUnifiedKvCache': not separate})
    manager._save(raw)
    row = manager.compact_status()['active'][0]
    assert row['requested_context_length'] == 16384
    assert row['context_tokens'] == expected
    assert row['context_source'] == 'lmstudio_per_prediction'


def test_full_service_status_is_unchanged_and_compact_is_an_opt_in_read(owned):
    manager, sdk, _ = owned
    loaded = load(manager)
    full = handle_lm_studio(manager, context(), {'action': 'lmstudio.status'})
    assert full['instances'] == manager.status()
    assert 'active' not in full and 'view' not in full
    compact = handle_lm_studio(manager, context(), {'action': 'lmstudio.status', 'view': 'compact'})
    assert compact['active'][0]['instance_id'] == loaded['instance_id']
    assert 'instances' not in compact and compact['history'] == []
    assert sdk.loads == 1 and sdk.unloads == []


def test_legacy_history_does_not_hide_uncertain_active_recovery_guidance(owned):
    manager, _, _ = owned
    loaded = load(manager)
    raw = manager._get(loaded['instance_id'])
    raw.update(state='uncertain', error='unconfirmed_remote_load', error_message='Check the original load before retrying. ' * 100)
    raw['request']['config']['gpu'] = None
    manager._save(raw)
    with manager._db() as db:
        for key, record in [('legacy', {'state': 'released'}), ('null-shape', {'request': None})]:
            db.execute('INSERT INTO instances VALUES (?,?,?,?,?)', (key, key, key, json.dumps(record), 'released'))
        db.execute('INSERT INTO instances VALUES (?,?,?,?,?)', ('bad-json', 'bad-json', 'bad-json', '{', 'released'))
    result = manager.compact_status()
    row = result['active'][0]
    assert row['instance_id'] == loaded['instance_id'] and row['state'] == 'uncertain'
    assert row['error_message'].startswith('Check the original load')
    assert len(row['error_message'].encode()) <= 512
    assert {r['instance_id'] for r in result['history']} == {'legacy', 'null-shape', 'bad-json'}
    assert all(r['summary_unavailable'] and r['state'] == 'released' for r in result['history'])
    assert all('error_message' not in r for r in result['history'])


@pytest.mark.parametrize('fields', [
    {'view': 'other'}, {'before_rowid': 1}, {'view': 'compact', 'instance_id': 'owned'},
    *({'view': 'compact', 'before_rowid': value} for value in [None, True, 0, -1, 1.0, '1', 2**63]),
])
def test_invalid_compact_requests_are_rejected_before_backend_calls(fields):
    with pytest.raises(ApplicationServiceError) as error:
        handle_lm_studio(object(), context(), {'action': 'lmstudio.status', **fields})
    assert error.value.status == 400


def test_oversized_status_response_explains_the_existing_bounded_read_without_changing_limits():
    response = {'ok': True, 'result': {'instances': ['x' * 70000]}}
    refused = _bounded_tool_result(response, capability_id='models.fleet', action='lmstudio.status')
    assert refused['status'] == 413 and refused['error']['code'] == 'tool.response_too_large'
    assert '"view":"compact"' in refused['error']['message']
    assert 'instance_id' in refused['error']['message']
    small = {'ok': True, 'result': {'instances': []}}
    assert _bounded_tool_result(small, capability_id='models.fleet', action='lmstudio.status') is small
