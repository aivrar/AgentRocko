"""Incident event/accounting shares one durable transaction per accepted domain."""
from contextlib import contextmanager
import sqlite3

import pytest

from agent_rocko.observability import ObservabilityAuthority, register_product_observability_collectors


def record(event_type='capability.invoke.rejected'):
    return dict(event_type=event_type, event_id='saved-log-record', occurred_at_ns=100,
                component='application.services', level='WARNING', outcome='rejected',
                correlation={'request_id': 'audit-test-request'})


def setup(tmp_path):
    authority = ObservabilityAuthority(tmp_path / 'telemetry.sqlite3')
    register_product_observability_collectors(authority, host_resources_available=False,
                                            global_broker_available=False)
    return authority


def collector(authority):
    return next(row for row in authority.collectors() if row['collector_id'] == 'governance-incident-events')


def test_incident_and_count_commit_once_and_exact_replay_does_not_double_count(tmp_path, monkeypatch):
    authority = setup(tmp_path)
    original = authority._connection
    commits = []

    @contextmanager
    def traced():
        with original() as connection:
            connection.set_trace_callback(lambda sql: commits.append(sql) if sql == 'COMMIT' else None)
            yield connection

    monkeypatch.setattr(authority, '_connection', traced)
    monkeypatch.setattr('agent_rocko.observability.time.time_ns', lambda: 1000)
    sink = authority.operation_log_event_sink()
    sink(record())
    assert len(commits) == 1
    assert collector(authority)['accepted_events'] == 1
    sink(record())
    assert collector(authority)['accepted_events'] == 1
    assert len(authority.query()['events']) == 1


def test_failed_accounting_rolls_back_incident_and_preserves_original_failure(tmp_path, monkeypatch):
    authority = setup(tmp_path)
    original = authority._connection

    @contextmanager
    def rejecting():
        with original() as connection:
            connection.set_authorizer(lambda action, table, *unused:
                sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_UPDATE and
                table == 'observability_collectors' else sqlite3.SQLITE_OK)
            yield connection

    with monkeypatch.context() as patch:
        patch.setattr(authority, '_connection', rejecting)
        with pytest.raises(sqlite3.DatabaseError, match='not authorized') as raised:
            authority.operation_log_event_sink()(record())
        assert 'Collector failure status could not be recorded' in raised.value.__notes__
    assert authority.query()['events'] == []
    assert collector(authority)['accepted_events'] == 0


def test_partial_multi_domain_delivery_counts_each_committed_event_once(tmp_path, monkeypatch):
    authority = setup(tmp_path)
    original = authority._append

    def fail_second(event, **kwargs):
        if event.domain == 'incident':
            raise RuntimeError('second domain unavailable')
        return original(event, **kwargs)

    monkeypatch.setattr(authority, '_append', fail_second)
    with pytest.raises(RuntimeError, match='second domain unavailable'):
        authority.operation_log_event_sink()(record('self_build.prepare.failed'))
    assert len(authority.query()['events']) == 1
    health = collector(authority)
    assert health['accepted_events'] == 1 and health['rejected_events'] == 1
    assert health['state'] == 'failed' and health['completeness'] == 'partial'
