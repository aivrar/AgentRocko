import sqlite3

import pytest

from agent_rocko.execution_archive_sources import ExecutionArchiveIntegrityError
from tests.foundation.test_execution_archive import _archive, _authority, _refresh
from tests.foundation.test_execution_archive_sources import _run
from tests.foundation.test_mediated_tool_execution import _environment


def test_content_query_reads_complete_verified_body_without_persisting_or_replaying(tmp_path):
    env = _environment(tmp_path)
    calls, _, _ = _run(env, value='x' * 200 + 'Straße content-search-sentinel')
    index = _archive(env, tmp_path)
    _refresh(index)
    page = index.search(authority=_authority('capsule-tool-worker'), query='STRASSE')
    assert len(page['hits']) == 1 and page['hits'][0]['selector'] == 'result'
    assert page['next_cursor'] is None and page['records_checked'] == 2
    assert 'content-search-sentinel' in index.recall(page['hits'][0]['record_id'],
        authority=lambda: _authority('capsule-tool-worker'), offset=200)['content']
    with sqlite3.connect(index.database_path) as db:
        assert 'content-search-sentinel' not in '\n'.join(db.iterdump())
    assert len(calls) == 1


def test_published_output_search_reads_beyond_the_first_recall_page(tmp_path):
    from tests.foundation.test_execution_archive_sources import _output
    env = _environment(tmp_path)
    _output(env, content='x' * 20000 + 'late-content-sentinel')
    index = _archive(env, tmp_path)
    _refresh(index)
    page = index.search(authority=_authority('capsule-rocko'), query='LATE-CONTENT-SENTINEL')
    assert len(page['hits']) == 1 and page['hits'][0]['selector'] == 'output'
    assert page['hits'][0]['size_bytes'] > 20000


def test_empty_content_pages_advance_and_cursors_bind_exact_query(tmp_path):
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    _refresh(index)
    auth = _authority('capsule-tool-worker')
    first = index.search(authority=auth, query='not-present', limit=1)
    assert first['hits'] == [] and first['next_cursor'] and first['records_checked'] == 1
    with pytest.raises(ValueError, match='cursor'):
        index.search(authority=auth, query='secret', limit=1, cursor=first['next_cursor'])
    second = index.search(authority=auth, query='not-present', limit=1, cursor=first['next_cursor'])
    assert second['hits'] == [] and second['next_cursor'] is None and second['records_checked'] == 1


def test_content_search_never_reads_inaccessible_or_forged_owner_body(tmp_path, monkeypatch):
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    _refresh(index)
    original = env.artifact_store.read
    reads = []
    def read(ref):
        reads.append(ref.media_type)
        return original(ref)
    monkeypatch.setattr(env.artifact_store, 'read', read)
    assert not index.search(authority=_authority('sibling'), query='secret')['hits']
    assert reads == []
    with sqlite3.connect(index.database_path) as db:
        db.execute("UPDATE execution_archive_records SET capsule_id='sibling'")
    with pytest.raises(ExecutionArchiveIntegrityError):
        index.search(authority=_authority('sibling'), query='secret')
    assert 'application/vnd.agent-rocko.mediated-tool-result+json' not in reads


@pytest.mark.parametrize('query', ['', ' ', 3, 'é' * 2049])
def test_invalid_content_queries_are_rejected_before_reads(tmp_path, query):
    env = _environment(tmp_path)
    index = _archive(env, tmp_path)
    with pytest.raises(ValueError, match='query'):
        index.search(authority=_authority(), query=query)


def test_budget_pause_does_not_skip_unchecked_content(tmp_path, monkeypatch):
    from agent_rocko.execution_archive_sources import ExecutionArchiveBudgetExhausted, ExecutionSourceReader
    env = _environment(tmp_path)
    _run(env)
    index = _archive(env, tmp_path)
    _refresh(index)
    auth = _authority('capsule-tool-worker')
    expected = index.search(authority=auth)['hits']
    original = ExecutionSourceReader.resolve
    seen = set()
    def limited(reader, stream, sequence):
        if (stream, sequence) not in seen and seen:
            raise ExecutionArchiveBudgetExhausted()
        seen.add((stream, sequence))
        return original(reader, stream, sequence)
    monkeypatch.setattr(ExecutionSourceReader, 'resolve', limited)
    first = index.search(authority=auth, query='not-present')
    assert first['records_checked'] == 1 and first['next_cursor'] and not first['hits']
    monkeypatch.setattr(ExecutionSourceReader, 'resolve', original)
    second = index.search(authority=auth, cursor=first['next_cursor'], query='not-present')
    assert second['records_checked'] == len(expected)-1 and second['next_cursor'] is None
