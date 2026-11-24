"""Canonical host-reader receipts remain eligible for safe model fallback."""
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_context_tools import context_read_definitions
from agent_rocko.mediated_context_rollover import READ_TOOL_ID
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from .test_mediated_tool_execution import _environment, _executor, _fixture_registry
from .test_workflow_settled_read_recovery import _safe_failure


@pytest.mark.parametrize('version', [1, 2, 4, 5, 10, 12, 13, 14, 15, 30, 32])
def test_host_reader_has_its_own_catalog_but_a_verified_read_is_recoverable(tmp_path, monkeypatch, version):
    env = _environment(tmp_path)
    definition = context_read_definitions()[version]
    reads = []
    host = MediatedToolRegistry()
    host.register(definition, lambda _ctx, args: reads.append(dict(args)) or {'text': 'saved exact page'})
    host.seal()
    arguments = {'offset': 0, 'limit': 32}
    arguments.update({'artifact_id': 'sha256:' + 'a' * 64, 'sha256': 'a' * 64} if version == 1 else {'result': 1})
    invocation = env.invocation('archived-page', tool_id=READ_TOOL_ID,
        tool_version=definition.version, arguments=arguments)
    _executor(env, host).execute(invocation, env.binding)
    events = list(env.event_store.read_stream(env.graph.stream_id))
    # The application registry intentionally lacks the run-local host reader, as in production.
    application = _fixture_registry(lambda _ctx, args: args)
    assert _safe_failure(monkeypatch, env, application, invocation, events) == ('retry', 'transport_error')
    assert reads == [arguments]


@pytest.mark.parametrize('defect', ['hash', 'version', 'missing_terminal', 'unknown_tool'])
def test_reader_name_does_not_bypass_definition_and_settlement_checks(tmp_path, monkeypatch, defect):
    env = _environment(tmp_path)
    definition = context_read_definitions()[13]
    host = MediatedToolRegistry()
    host.register(definition, lambda _ctx, _args: {'text': 'saved exact page'})
    host.seal()
    invocation = env.invocation('archived-page', tool_id=READ_TOOL_ID,
        tool_version=definition.version, arguments={'result': 1, 'offset': 0, 'limit': 32})
    _executor(env, host).execute(invocation, env.binding)
    events = list(env.event_store.read_stream(env.graph.stream_id))
    for i, event in enumerate(events):
        if event.event_type != 'mediated_tool.prepared':
            continue
        payload = dict(event.payload)
        if defect == 'hash':
            payload['definition_sha256'] = '0' * 64
        elif defect in {'version', 'unknown_tool'}:
            key, value = ('tool_version', '99.0.0') if defect == 'version' else ('tool_id', 'context.fake')
            payload['invocation'] = {**payload['invocation'], key: value}
        events[i] = SimpleNamespace(event_type=event.event_type, event_hash=event.event_hash, payload=payload)
    if defect == 'missing_terminal':
        events = [event for event in events if event.event_type != 'mediated_tool.succeeded']
    application = _fixture_registry(lambda _ctx, args: args)
    with pytest.raises(ValueError, match='prior_tool_'):
        _safe_failure(monkeypatch, env, application, invocation, events)
