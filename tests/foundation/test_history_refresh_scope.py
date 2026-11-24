"""Conversation indexing must respect the caller and selected conversation."""
import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.harness_event_store import HarnessEventStore, session_stream_id
from agent_rocko.historical_archive import HistoricalArchiveIndex, default_chat_history_binding
from .test_orchestrator_fabric import _fabric
from .test_historical_archive import _append, _session
from agent_rocko.protocol_stdio import compose_mcp_stdio


@pytest.fixture
def scoped_history(tmp_path, monkeypatch):
    fabric = _fabric(tmp_path)
    for name in ('history-owner', 'private-sibling'):
        fabric.create_capsule(capsule_id=name, parent_capsule_id='rocko', capsule_kind='worker',
            origin='user', name=name, objective='Verify archive scope', isolation_level='logical',
            project_ids=(), capability_ids=('history.read',), can_create_children=False,
            max_descendant_depth=0, command_id='create-' + name)
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    calls = []
    original = fabric.historical_archive.refresh

    def refresh(binding, **kwargs):
        calls.append(binding.capsule_id)
        return original(binding, **kwargs)

    monkeypatch.setattr(fabric.historical_archive, 'refresh', refresh)

    def invoke(caller='capsule/history-owner', **payload):
        context = ApplicationServiceContext('scope-check', ApplicationPrincipal.internal(caller, ('history:read',)))
        return registry.invoke('history.read', context, {'action':'refresh', **payload})

    return invoke, calls


def test_refresh_only_indexes_and_reports_readable_conversations(scoped_history):
    invoke, calls = scoped_history
    response = invoke()
    assert response.status == 200
    assert calls == ['history-owner']
    assert response.result['capsule_count'] == 1
    assert 'private-sibling' not in str(response.result)


def test_selected_conversation_refresh_does_not_touch_other_streams(scoped_history):
    invoke, calls = scoped_history
    response = invoke('system', capsule_id='history-owner')
    assert response.status == 200
    assert calls == ['history-owner']
    assert response.result['capsule_count'] == 1


def test_unreadable_refresh_is_denied_before_index_io(scoped_history):
    invoke, calls = scoped_history
    response = invoke(capsule_id='private-sibling')
    assert response.status == 403
    assert calls == []


def test_caller_without_readable_history_cannot_refresh(scoped_history):
    invoke, calls = scoped_history
    assert invoke('capsule/unknown').status == 403
    assert calls == []


def test_selected_status_verifies_only_its_stream_and_counts_exact_documents(tmp_path, monkeypatch):
    store = HarnessEventStore(tmp_path / 'history-events.sqlite3')
    archive = HistoricalArchiveIndex(store, tmp_path / 'history-index.sqlite3')
    for name, count in (('selected', 1), ('unrelated', 2)):
        session = _session(name)
        for number in range(count):
            _append(store, session, number, 'Saved conversation ' + name)
        archive.refresh(default_chat_history_binding(session_stream_id(session), name))
    reads = []
    original = store.read_stream_page

    def read(stream_id, **kwargs):
        reads.append(stream_id)
        return original(stream_id, **kwargs)

    monkeypatch.setattr(store, 'read_stream_page', read)
    selected = session_stream_id(_session('selected'))
    status = archive.status(stream_id=selected)
    assert status['ok'] and status['streams'] == status['documents'] == 1
    assert reads == [selected]


@pytest.mark.parametrize('caller,expected', [
    ('capsule/history-owner', ['history-owner']),
    ('capsule/unknown', []),
])
def test_stdio_startup_does_not_index_unreadable_conversations(tmp_path, monkeypatch, caller, expected):
    fabric = _fabric(tmp_path)
    for name in ('history-owner', 'private-sibling'):
        fabric.create_capsule(capsule_id=name, parent_capsule_id='rocko', capsule_kind='worker',
            origin='user', name=name, objective='Verify bridge startup scope', isolation_level='logical',
            project_ids=(), capability_ids=('history.read',), can_create_children=False,
            max_descendant_depth=0, command_id='create-' + name)
    monkeypatch.setenv('AR_STATE_ROOT', str(tmp_path / 'state'))
    monkeypatch.setenv('AR_LOG_ROOT', str(tmp_path / 'logs'))
    monkeypatch.setenv('AR_MCP_CALLER_ID', caller)
    monkeypatch.setattr('agent_rocko.protocol_stdio.OrchestratorFabric', lambda **kwargs: fabric)
    indexed = []
    original = fabric.historical_archive.refresh

    def refresh(binding, **kwargs):
        indexed.append(binding.capsule_id)
        return original(binding, **kwargs)

    monkeypatch.setattr(fabric.historical_archive, 'refresh', refresh)
    compose_mcp_stdio()
    assert indexed == expected
