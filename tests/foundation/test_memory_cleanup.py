"""Scoped review and exact archival reuse the canonical memory save boundary."""
import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore, MemoryConflict, MemoryCapacityError
from .test_capsule_memory import save, search, context
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry


def archive(store, **overrides):
    return store.archive(**{'capsule_id': 'rocko', 'memory_id': 'fact', 'expected_revision': 1,
        'command_id': 'archive', 'actor': 'user', 'check': lambda: None, **overrides})


def test_review_filters_have_exact_time_confidence_scope_and_paging(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    for name, attrs in [('a', {'valid_to_ms': 1000}), ('b', {'valid_to_ms': 1001}),
                        ('c', {'invalidated': True}), ('d', {'confidence': 0.3}),
                        ('e', {'confidence': 0.31}), ('f', {})]:
        save(store, memory_id=name, command_id=name, attributes=attrs)
    save(store, capsule_id='sibling', attributes={'valid_to_ms': 1000})
    ids = lambda **kw: [row['memory_id'] for row in search(store, **kw)['hits']]
    assert ids(attention='expired', attention_at_ms=1000) == ['a']
    first = search(store, attention='expired', attention_at_ms=1001, limit=1)
    assert first['next_after_id'] == 'a'
    assert ids(attention='expired', attention_at_ms=1001, after_id='a') == ['b']
    assert ids(attention='invalidated') == ['c']
    assert ids(attention='low_confidence', max_confidence=0.3) == ['d']
    assert len(ids()) == 6, 'Review must not mutate or automatically hide candidates'


@pytest.mark.parametrize('fields', [dict(attention='expired'), dict(attention_at_ms=100),
    dict(attention='low_confidence'), dict(max_confidence=0.3), dict(attention='unknown'),
    dict(attention='expired', attention_at_ms=100, valid_at_ms=1),
    dict(attention='low_confidence', max_confidence=True)])
def test_invalid_review_requests_do_not_create_memory(tmp_path, fields):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    with pytest.raises(ValueError): search(store, **fields)
    assert not store.database_path.exists()


def test_archive_retry_cannot_rearchive_later_restore_and_stale_selection_fails(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    original = save(store)['record']
    accepted = archive(store)
    assert accepted['record']['archived'] and accepted['record']['revision'] == 2
    assert search(store)['hits'] == []
    assert search(store, archived=True)['hits'][0]['revision'] == 2
    restored = save(store, expected_revision=2, command_id='restore')['record']
    reopened = CapsuleMemoryStore(store.database_path)
    assert archive(reopened) == dict(record=accepted['record'], replayed=True)
    assert reopened.get(capsule_id='rocko', memory_id='fact', check=lambda: None) == restored
    with pytest.raises(MemoryConflict): archive(reopened, command_id='stale')
    assert reopened.get(capsule_id='rocko', memory_id='fact', revision=1, check=lambda: None) == original


def test_archive_preserves_locks_capacity_and_late_permission_rollback(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    save(store, attributes={'read_only': True})
    with pytest.raises(PermissionError): archive(store)
    save(store, expected_revision=1, command_id='unlock', can_unlock=True, attributes={'read_only': False})
    checks = []
    def revoked():
        checks.append(1)
        if len(checks) == 4: raise PermissionError('revoked before commit')
    with pytest.raises(PermissionError): archive(store, expected_revision=2, check=revoked)
    assert search(store)['hits'][0]['revision'] == 2
    full = CapsuleMemoryStore(store.database_path, max_retained_bytes=search(store)['capacity']['bytes'])
    with pytest.raises(MemoryCapacityError): archive(full, expected_revision=2)
    assert archive(store, expected_revision=2)['record']['revision'] == 3


def test_archive_and_review_api_share_permissions_and_current_tool_schema(tmp_path):
    from agent_rocko.mediated_tool_contracts import MediatedToolError
    from agent_rocko.mediated_application_services import application_service_tool_catalog, _typed_request
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    scenario = _Scenario(tmp_path); registry = _registry(scenario)
    save(scenario.fabric.memory, attributes={'confidence': 0.1})
    query = dict(action='memory_search', capsule_id='rocko', attention='low_confidence', max_confidence='0.3')
    result = registry.invoke('history.read', context(), query)
    assert result.status == 200 and result.result['hits'][0]['memory_id'] == 'fact'
    request = dict(action='memory_archive', capsule_id='rocko', memory_id='fact', expected_revision=1, command_id='archive')
    assert registry.invoke('orchestrators.manage', context('capsule/unowned'), request).status == 403
    result = registry.invoke('orchestrators.manage', context(), request)
    assert result.status == 200, result.error_code
    assert result.result['record']['archived']
    result = registry.invoke('orchestrators.manage', context(), request)
    assert result.status == 200 and result.result['replayed']
    for version in (1, 15, 16):
        catalog = application_service_tool_catalog(_specialist_service('orchestrators.manage', []),
            principal_id='capsule/rocko', discovery_version=version)
        tools = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=version)
        if version < 16:
            assert 'attention' not in _typed_request('application.history.memory_search', 'capsule/rocko', discovery_version=version)['schema']['properties']
            with pytest.raises(MediatedToolError, match='not registered'): tools.resolve('application.orchestrators.memory_archive', '1.0.0')
        else:
            tool = tools.resolve('application.orchestrators.memory_archive', '1.0.0').definition
            assert tool.approval_required and tool.effect == 'external_effect'
