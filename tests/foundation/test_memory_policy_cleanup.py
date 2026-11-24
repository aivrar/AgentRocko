"""Atomic cleanup rejects stale scope/state and safely replays after restoration."""
import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore, MemoryConflict, MemoryCapacityError
from agent_rocko.memory_cleanup import cleanup_preview, cleanup_archive
from .test_capsule_memory import save, search, context
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry

POLICY = {'attention': 'expired', 'attention_at_ms': 100}


def setup(store):
    for name, attrs in [('a', {'valid_to_ms': 100}), ('b', {'valid_to_ms': 99}),
                        ('locked', {'valid_to_ms': 100, 'read_only': True}), ('future', {'valid_to_ms': 101})]:
        save(store, memory_id=name, command_id=name, attributes=attrs)
    preview = cleanup_preview(store=store, capsule_id='rocko', policy=POLICY, check=lambda: None)
    assert [row['memory_id'] for row in preview['candidates']] == ['a', 'b']
    assert preview['locked_in_page'] == 1 and preview['automatic_deletion'] is False
    return [{key: row[key] for key in ('memory_id', 'revision', 'sha256')} for row in preview['candidates']]


def archive(store, selections, **kw):
    return cleanup_archive(**(dict(store=store, capsule_id='rocko', policy=POLICY, selections=selections,
        command_id='batch', actor='user', check=lambda: None) | kw))


def test_cleanup_exact_replay_after_restore_and_changed_batch_rejected(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3'); selected = setup(store)
    result = archive(store, selected)
    assert all(row['archived'] and row['revision'] == 2 for row in result['records'])
    assert [row['memory_id'] for row in search(store)['hits']] == ['future', 'locked']
    save(store, memory_id='a', expected_revision=2, command_id='restore')
    reopened = CapsuleMemoryStore(store.database_path)
    assert archive(reopened, selected) == dict(result, replayed=True)
    assert reopened.get(capsule_id='rocko', memory_id='a', check=lambda: None)['archived'] is False
    assert reopened.get(capsule_id='rocko', memory_id='b', revision=1, check=lambda: None)['archived'] is False
    with pytest.raises(MemoryConflict, match='different content'): archive(reopened, selected[:1])


@pytest.mark.parametrize('failure', ['stale', 'locked', 'policy', 'capacity', 'revoked'])
def test_cleanup_all_or_nothing_including_fts_capacity_and_receipt(tmp_path, failure):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3'); selected = setup(store)
    options = {}; expected = MemoryConflict
    if failure in ('stale', 'locked'):
        updated = save(store, memory_id='b', expected_revision=1, command_id='changed',
                       attributes={'valid_to_ms': 100, 'read_only': failure == 'locked'})['record']
        if failure == 'locked':
            selected[1] = {key: updated[key] for key in ('memory_id', 'revision', 'sha256')}
            expected = PermissionError
    if failure == 'policy': options['policy'] = {'attention': 'invalidated'}
    before = search(store)['capacity']
    if failure == 'capacity':
        store = CapsuleMemoryStore(store.database_path, max_retained_bytes=before['bytes'] + 800)
        expected = MemoryCapacityError
    if failure == 'revoked':
        calls = []
        def check():
            calls.append(1)
            if len(calls) == 4: raise PermissionError('revoked before commit')
        options['check'] = check; expected = PermissionError
    with pytest.raises(expected): archive(store, selected, **options)
    after = search(store)
    assert next(row for row in after['hits'] if row['memory_id'] == 'a')['revision'] == 1
    assert all(after['capacity'][key] == before[key] for key in ('bytes', 'records', 'revisions'))
    assert search(store, query='Portable')['hits'], 'Search index survives rollback'


def test_policy_ingress_and_service_batch_use_effect_and_scope_permissions(tmp_path):
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    scenario = _Scenario(tmp_path); registry = _registry(scenario)
    selected = setup(scenario.fabric.memory)
    preview = registry.invoke('history.read', context(), dict(action='memory_cleanup_preview', capsule_id='rocko',
        attention='expired', attention_at_ms='100'))
    assert preview.status == 200, preview.error_code
    request = dict(action='memory_cleanup', capsule_id='rocko', policy=POLICY, selections=selected, command_id='batch')
    assert registry.invoke('orchestrators.manage', context('capsule/unowned'), request).status == 403
    result = registry.invoke('orchestrators.manage', context(), request)
    assert result.status == 200, result.error_code
    assert len(result.result['records']) == 2
    assert registry.invoke('orchestrators.manage', context(), request).result['replayed']
    catalog = application_service_tool_catalog(_specialist_service('orchestrators.manage', []),
        principal_id='capsule/rocko', discovery_version=18)
    tool = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=18).resolve('application.orchestrators.memory_cleanup', '1.0.0').definition
    assert tool.effect == 'external_effect' and tool.approval_required
