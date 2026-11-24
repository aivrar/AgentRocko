"""Memory migration, validity, locking and bounded ranking use the existing store."""
import sqlite3
from dataclasses import replace

import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore, MemoryConflict
from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.mediated_application_services import _typed_request
from .test_capsule_memory import save, search
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry, _invoke, _context, _ok, MANAGE


def test_schema1_migration_preserves_bytes_retries_and_new_metadata(tmp_path):
    path = tmp_path / 'memory.sqlite3'
    store = CapsuleMemoryStore(path)
    first = save(store)
    with sqlite3.connect(path) as connection:
        original = connection.execute('SELECT document,sha256,request_sha256 FROM revisions').fetchone()
        # This is precisely the pre-migration records layout; receipts stay intact.
        connection.execute('ALTER TABLE records DROP COLUMN attributes')
        connection.execute('PRAGMA user_version=1')
    reopened = CapsuleMemoryStore(path)
    assert save(reopened) == {**first, 'replayed': True}
    assert reopened.get(capsule_id='rocko', memory_id='fact', check=lambda: None) == first['record']
    metadata = save(reopened, expected_revision=1, command_id='metadata',
                    attributes={'confidence': 0.8, 'valid_from_ms': 1000, 'category': 'tip'})
    assert metadata['record']['schema_version'] == 2
    later = save(reopened, expected_revision=2, command_id='legacy-edit', content='New content')
    assert later['record']['attributes'] == metadata['record']['attributes']
    assert save(reopened)['record'] == first['record']
    with sqlite3.connect(path) as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 2
        assert connection.execute('SELECT document,sha256,request_sha256 FROM revisions WHERE revision=1').fetchone() == original
    with pytest.raises(MemoryConflict):
        save(reopened, attributes={})  # Different request, not the old omitted field.


def test_validity_confidence_and_invalidation_remain_inspectable(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    save(store, attributes={'confidence': 0.8, 'valid_from_ms': 1000, 'valid_to_ms': 2000, 'category': 'warning'})
    save(store, memory_id='unknown', command_id='unknown')
    assert search(store, valid_at_ms=999, category='warning')['hits'] == []
    assert [hit['memory_id'] for hit in search(store, valid_at_ms=1000, min_confidence=0.8)['hits']] == ['fact']
    assert search(store, valid_at_ms=2000, min_confidence=0.1)['hits'] == []
    assert search(store, min_confidence=0.81)['hits'] == []
    save(store, expected_revision=1, command_id='invalidate', attributes={'invalidated': True})
    assert len(search(store)['hits']) == 2, 'Inspection includes invalidated records'
    assert [hit['memory_id'] for hit in search(store, valid_at_ms=1500)['hits']] == ['unknown']


def test_locked_block_requires_operator_unlock_and_preserves_uncertain_retry(tmp_path):
    scenario = _Scenario(tmp_path)
    registry = _registry(scenario)
    request = {'action': 'memory_save', 'capsule_id': 'rocko', 'memory_id': 'project',
        'expected_revision': 0, 'kind': 'block', 'title': 'Project', 'content': 'Keep it portable',
        'attributes': {'read_only': True}, 'command_id': 'locked-block'}
    original = _ok(_invoke(registry, MANAGE, request))
    edit = {**request, 'expected_revision': 1, 'command_id': 'unlock', 'attributes': {'read_only': False}}
    assert _invoke(registry, MANAGE, edit, _context(principal='capsule/rocko')).status == 403
    assert _invoke(registry, MANAGE, {**edit, 'attributes': {'read_only': True}}).status == 403
    unlocked = _ok(_invoke(registry, MANAGE, edit))
    assert unlocked['record']['revision'] == 2
    assert _ok(_invoke(registry, MANAGE, request)) == {**original, 'replayed': True}
    assert scenario.fabric.memory.get(capsule_id='rocko', memory_id='project', check=lambda: None)['attributes']['read_only'] is False
    query = {'action':'memory_search','capsule_id':'rocko','kind':'block','valid_at_ms':'1000','min_confidence':'0.5'}
    context = replace(_context(), principal=ApplicationPrincipal.internal('user', ('history:read',)))
    assert not _ok(_invoke(registry, 'history.read', query, context))['hits']


def test_relevance_is_bounded_scoped_and_distinct_from_paged_all_words(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    save(store, memory_id='a', command_id='a', title='Latency', content='Fast startup')
    save(store, memory_id='b', command_id='b', title='Memory', content='Context budgets')
    save(store, capsule_id='sibling', memory_id='private', command_id='private', title='Latency memory')
    assert search(store, query='latency memory')['hits'] == []
    ranked = search(store, query='latency memory', order='relevance', limit=1)
    assert len(ranked['hits']) == 1 and ranked['hits'][0]['capsule_id'] == 'rocko'
    assert ranked['search_mode'] == 'keyword_relevance' and ranked['truncated'] is True
    assert ranked['next_after_id'] is None
    assert ranked == search(store, query='latency memory', order='relevance', limit=1)
    with pytest.raises(ValueError, match='one bounded page'):
        search(store, order='relevance', after_id='a')


@pytest.mark.parametrize('attributes', [
    {'confidence': True}, {'confidence': float('nan')}, {'confidence': 1.01},
    {'valid_from_ms': 2000, 'valid_to_ms': 1000}, {'valid_from_ms': 1.5},
    {'read_only': 1}, {'category': 'invented'}, {'force_unlock': True},
])
def test_bad_metadata_is_rejected_before_storage(tmp_path, attributes):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    with pytest.raises(ValueError):
        save(store, attributes=attributes)
    assert not store.database_path.exists()


def test_new_memory_fields_do_not_rewrite_legacy_discovery():
    for version in range(1, 11):
        old = _typed_request('application.orchestrators.memory_save', 'capsule/rocko', discovery_version=version)
        assert 'attributes' not in old['schema']['properties']
        assert 'block' not in old['schema']['properties']['kind']['enum']
    current = _typed_request('application.orchestrators.memory_save', 'capsule/rocko', discovery_version=11)
    assert 'attributes' in current['schema']['properties']
    assert current.get('effect', 'external_effect') == 'external_effect'
    recall = _typed_request('application.history.memory_search', 'capsule/rocko', discovery_version=11)
    assert recall['schema']['properties']['order']['enum'] == ['id', 'relevance']


@pytest.mark.parametrize('capability,tool_id', [
    ('orchestrators.manage', 'application.orchestrators.memory_save'),
    ('history.read', 'application.history.memory_search'),
])
def test_new_memory_descriptor_constructs_the_actual_strict_registry(capability, tool_id):
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    catalog = application_service_tool_catalog(_specialist_service(capability, []),
        principal_id='capsule/rocko', discovery_version=11)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=11)
    tool = registry.resolve(tool_id, '1.0.0')
    assert tool.definition.approval_required is (capability == 'orchestrators.manage')
    if capability == 'orchestrators.manage':
        attributes = tool.definition.as_dict()['argument_schema']['properties']['attributes']
        assert attributes['required'] == []
        assert attributes['properties']['confidence']['type'] == 'number'
