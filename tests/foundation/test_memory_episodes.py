"""Episode data survives replay, archival and bounded discovery without new authority."""
import json
import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore, MemoryConflict
from .test_capsule_memory import save, search, context
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry


def test_episode_metadata_is_immutable_preserved_and_searchable(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    original = save(store)['record']
    meta = dict(score=0.8, learnings='Retry only transient failures', session_id='session/known')
    updated = save(store, kind='episode', expected_revision=1, command_id='episode', episode=meta,
                   attributes={'confidence': 0.3, 'recall_mode': 'relevant'})['record']
    assert updated['schema_version'] == 5 and updated['episode'] == meta
    assert updated['attributes']['confidence'] == 0.3
    assert store.get(capsule_id='rocko', memory_id='fact', revision=1, check=lambda: None) == original
    assert search(store, query='transient')['hits'][0]['episode'] == meta
    # An old request omits new fields: preserve them, without rewriting old receipts.
    save(store, kind='episode', expected_revision=2, command_id='old-client', content='New task summary')
    archived = store.archive(capsule_id='rocko', memory_id='fact', expected_revision=3,
        command_id='archive', actor='user', check=lambda: None)
    assert archived['record']['episode'] == meta
    save(store, kind='episode', expected_revision=4, command_id='restore')
    assert store.archive(capsule_id='rocko', memory_id='fact', expected_revision=3,
        command_id='archive', actor='user', check=lambda: None)['replayed']
    assert not search(store)['hits'][0]['archived']
    with pytest.raises(MemoryConflict):
        save(store, kind='episode', expected_revision=1, command_id='episode', episode={'score': 0.2})
    assert store.get(capsule_id='rocko', memory_id='fact', check=lambda: None)['episode'] == meta


@pytest.mark.parametrize('meta', [dict(score=True), dict(score=float('nan')), dict(score=1.1),
    dict(learnings='é' * 2049), dict(session_id='../bad'), dict(extra='unknown')])
def test_invalid_episode_is_rejected_before_storage(tmp_path, meta):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    with pytest.raises(ValueError):
        save(store, kind='episode', episode=meta)
    assert not store.database_path.exists()


def test_episode_bounds_locks_kind_and_recall(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    with pytest.raises(ValueError, match='kind=episode'):
        save(store, episode={'score': 0.8})
    meta = dict(score=None, session_id='', learnings='lessons ' * 500)
    saved = save(store, kind='episode', episode=meta,
                 attributes={'recall_mode': 'pinned', 'read_only': True})['record']
    assert len(search(store)['hits'][0]['episode']['learnings']) == 256
    assert search(store)['hits'][0]['episode_truncated']
    assert store.get(capsule_id='rocko', memory_id='fact', check=lambda: None) == saved
    with pytest.raises(PermissionError):
        save(store, kind='episode', expected_revision=1, command_id='locked', episode={})
    recalled = store.recall(capsule_id='rocko', prompt='lessons', observed_at_ms=100, check=lambda: None)
    assert len(recalled.encode()) <= 4096
    capture = json.loads(recalled)['records'][0]
    assert 'Learnings: lessons' in capture['excerpt'] and capture['truncated']
    assert capture['sha256'] == saved['sha256']


def test_recent_order_uses_commits_with_filters_and_an_explicit_bounded_page(tmp_path):
    store = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    for index, name in enumerate(('z', 'a', 'm')):
        save(store, memory_id=name, command_id=name, title=f'Entry {index}')
    assert [r['memory_id'] for r in search(store, order='recent')['hits']] == ['m', 'a', 'z']
    save(store, memory_id='z', command_id='edit-z', expected_revision=1)
    page = search(store, order='recent', limit=2, query='Portable repository', kind='knowledge')
    assert [r['memory_id'] for r in page['hits']] == ['z', 'm']
    assert page['truncated'] and page['next_after_id'] is None
    assert search(store, order='recent', capsule_id='other')['hits'] == []
    with pytest.raises(ValueError, match='bounded page'):
        search(store, order='recent', after_id='m')
    assert [r['memory_id'] for r in search(store)['hits']] == ['a', 'm', 'z']


def test_service_episode_fields_and_recent_search_share_existing_permissions(tmp_path):
    scenario = _Scenario(tmp_path)
    registry = _registry(scenario)
    write = dict(action='memory_save', capsule_id='rocko', memory_id='episode', expected_revision=0,
        kind='episode', title='Task', content='Completed task', command_id='episode-save',
        episode=dict(score=0.9, learnings='Check revisions', session_id='session/qa'))
    assert registry.invoke('orchestrators.manage', context('capsule/unowned'), write).status == 403
    result = registry.invoke('orchestrators.manage', context(), write)
    assert result.status == 200, result.error_code
    assert result.result['record']['episode'] == write['episode']
    read = dict(action='memory_search', capsule_id='rocko', order='recent', query='revisions')
    assert registry.invoke('history.read', context(), read).result['hits'][0]['memory_id'] == 'episode'
    assert registry.invoke('history.read', context('capsule/unowned'), read).status == 403
