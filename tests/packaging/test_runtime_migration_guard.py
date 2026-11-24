"""Stopped admission scans all bounded job pages, without resuming controllers."""
from types import SimpleNamespace

import pytest

from agent_rocko import job_document_store, harness_event_store
from agent_rocko import runtime_migration_guard as guard


@pytest.mark.parametrize('busy', [False, True])
def test_migration_inspects_jobs_beyond_first_page_and_refuses_any_unfinished_one(tmp_path, monkeypatch, busy):
    (tmp_path / 'jobs.sqlite3').write_bytes(b'fixture; never opened as SQLite')
    rows = [SimpleNamespace(document_id=f'job-{i:03}', document={'state':
        'running' if busy and i == 50 else 'completed'}) for i in range(67)]
    pages = []
    class Store:
        def __init__(self, _path):
            pass
        def enumerate_current(self, *, document_schema, after_document_id, limit):
            assert document_schema == 'components.setup'
            start = 0 if after_document_id is None else int(after_document_id.split('-')[1]) + 1
            pages.append(start)
            return tuple(rows[start:start+limit])
    monkeypatch.setattr(job_document_store, 'DurableJobDocumentStore', Store)
    monkeypatch.setattr(harness_event_store, '_try_lock_descriptor', lambda _fd: True)
    if busy:
        with pytest.raises(ValueError, match='completion or recovery'):
            with guard._job_owner(tmp_path, 'components.setup', {'completed'}):
                pytest.fail('Unfinished work must block migration')
        assert pages == [0, 32]
    else:
        with guard._job_owner(tmp_path, 'components.setup', {'completed'}):
            assert pages == [0, 32, 64]
