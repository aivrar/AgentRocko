"""Accepted usage is verifiable, bounded, scoped and has no counter writes."""
from dataclasses import replace
import json
import sqlite3

import pytest

from agent_rocko.capsule_memory import CapsuleMemoryStore
from agent_rocko.harness_event_store import HarnessEventStore, HarnessEventSpec, HarnessEventStoreIntegrityError, operation_stream_id, session_stream_id
from agent_rocko.memory_usage import memory_usage_page
from .test_harness_event_store import _session
from .test_capsule_memory import save, context
from .test_memory_recall import recall
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import _registry


def append(store, session, snapshot, index, operation=None):
    return store.append_command(command_id=f'accepted-{index}', command={'index': index},
        stream_id=operation_stream_id(session, operation) if operation else session_stream_id(session),
        stream_kind='operation' if operation else 'session', session=session, operation_id=operation,
        correlation_id=f'input-{index}', events=(HarnessEventSpec(
            'recursive.model.accepted' if operation else 'chat.user.message',
            {'content': 'Request', **({'memory_context': snapshot} if snapshot is not None else {})}),))[0]


def usage(store, **fields):
    return memory_usage_page(store=store, session=_session(), capsule_id='rocko', memory_id='fact',
                             check=lambda: None, **fields)


def test_pages_count_canonical_inputs_once_across_restart_and_scoped_streams(tmp_path):
    memory = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    save(memory, attributes={'recall_mode': 'pinned'})
    snapshot = recall(memory)
    path = tmp_path / 'events.sqlite3'
    store = HarnessEventStore(path)
    # Merely recalling/searching is not usage; acceptance is the boundary.
    for _ in range(3): recall(memory)
    assert usage(store)['captures_in_page'] == 0
    for index in range(10):
        store.append_command(command_id=f'unused-{index}', command={'index': index},
            stream_id=operation_stream_id(_session(), f'unused-{index}'), stream_kind='operation',
            session=_session(), operation_id=f'unused-{index}', correlation_id=f'unused-{index}',
            events=(HarnessEventSpec('operation.objective.accepted', {'content': 'Unused plan'}),))
    assert usage(store)['next_cursor'] is None, 'Do not ask users to page through streams without accepted inputs'
    expected = []
    for index in range(65): expected.append(append(store, _session(), snapshot, index).event_id)
    for index in range(9): expected.append(append(store, _session(), snapshot, 100 + index, f'op-{index}').event_id)
    append(store, _session(), None, 200, 'no-memory')
    append(store, replace(_session(), session_id='other'), snapshot, 201)
    assert append(store, _session(), snapshot, 0).event_id == expected[0], 'exact accept retry'
    found, scanned, cursor, pages = [], 0, {}, 0
    while True:
        page = usage(HarnessEventStore(path), **cursor)
        assert page['accepted_inputs_scanned'] <= 64
        found += [row['event_id'] for row in page['evidence']]
        scanned += page['accepted_inputs_scanned']; pages += 1
        cursor = page['next_cursor']
        if cursor is None: break
        assert pages < 6
    assert sorted(found) == sorted(expected) and scanned == 75 and pages >= 3
    assert len(set(found)) == len(found)
    save(memory, expected_revision=1, command_id='edit', content='Changed', archived=True)
    assert usage(store)['evidence'][0]['revision'] == 1


def test_usage_rechecks_permission_and_rejects_cursor_scope_and_corruption(tmp_path):
    memory = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    save(memory, attributes={'recall_mode': 'pinned'})
    store = HarnessEventStore(tmp_path / 'events.sqlite3')
    event = append(store, _session(), recall(memory), 1)
    with pytest.raises(ValueError, match='cursor'):
        usage(store, after_stream_id=session_stream_id(replace(_session(), session_id='other')), after_sequence=1)
    with pytest.raises(ValueError): usage(store, after_sequence=True)
    checks = []
    def check():
        checks.append(1)
        if len(checks) == 3: raise PermissionError('revoked')
    with pytest.raises(PermissionError, match='revoked'):
        memory_usage_page(store=store, session=_session(), capsule_id='rocko', memory_id='fact', check=check)
    with sqlite3.connect(store.database_path) as connection:
        connection.execute('UPDATE harness_events SET payload_sha256=? WHERE event_id=?', ('0' * 64, event.event_id))
    with pytest.raises(HarnessEventStoreIntegrityError): usage(store)


def test_usage_stream_cursor_does_not_recount_a_concurrent_append(tmp_path, monkeypatch):
    memory = CapsuleMemoryStore(tmp_path / 'memory.sqlite3')
    save(memory, attributes={'recall_mode': 'pinned'})
    snapshot = recall(memory)
    store = HarnessEventStore(tmp_path / 'events.sqlite3')
    for index in range(9): append(store, _session(), snapshot, index, f'op-{index}')
    streams = store.enumerate_streams(session=_session(), limit=9)
    target = streams[7]
    read = store.read_stream_events_by_type
    injected = []
    def concurrent(stream_id, *args, **kwargs):
        if stream_id == target.stream_id and not injected:
            injected.append(append(store, _session(), snapshot, 100, target.operation_id).event_id)
        return read(stream_id, *args, **kwargs)
    monkeypatch.setattr(store, 'read_stream_events_by_type', concurrent)
    first = usage(store); second = usage(store, **first['next_cursor'])
    found = [row['event_id'] for page in (first, second) for row in page['evidence']]
    assert len(found) == len(set(found)) == 10 and second['next_cursor'] is None
    with sqlite3.connect(store.database_path) as connection:
        plan = connection.execute('EXPLAIN QUERY PLAN SELECT s.* FROM harness_streams s WHERE s.session_json=? AND s.stream_id COLLATE BINARY >= ? ORDER BY s.stream_id COLLATE BINARY ASC LIMIT ?', (_session().to_json(), '', 9)).fetchall()
    assert any('harness_streams_session_stream' in row[3] for row in plan)
    assert not any('TEMP B-TREE' in row[3] for row in plan), 'Bounded pages must not sort the full scoped directory'


def test_usage_service_uses_real_capsule_session_and_current_read_tool(tmp_path):
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from .test_mediated_application_services import _specialist_service
    scenario = _Scenario(tmp_path); registry = _registry(scenario)
    save(scenario.fabric.memory, attributes={'recall_mode': 'pinned'})
    snapshot = recall(scenario.fabric.memory)
    session = scenario.fabric._chat_capsule('rocko').session
    append(scenario.fabric.event_store, session, snapshot, 1, 'usage-worker')
    request = dict(action='memory_usage', capsule_id='rocko', memory_id='fact')
    denied = registry.invoke('history.read', context('capsule/unowned'), request)
    assert denied.status == 403
    result = registry.invoke('history.read', context(), request)
    assert result.status == 200, result.error_code
    assert result.result['captures_in_page'] == 1
    assert result.result['evidence'][0]['kind'] == 'worker_or_reviewer'
    catalog = application_service_tool_catalog(_specialist_service('history.read', []),
        principal_id='capsule/rocko', discovery_version=18)
    tool = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=18).resolve('application.history.memory_usage', '1.0.0').definition
    assert tool.effect == 'read_only' and not tool.approval_required
