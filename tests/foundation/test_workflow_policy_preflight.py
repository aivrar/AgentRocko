"""Persisted session policy gates workflows before native work is admitted."""

from collections import Counter
import uuid

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from .test_orchestration_workflow import _Scenario


def _sessions(scenario):
    return {item.capsule_id: item.session
            for item in scenario.fabric.agent_graph.snapshot().capsules}


def _append(runtime, session, event_type, payload):
    identity = 'preflight-' + uuid.uuid4().hex
    return runtime.store.append_command(
        command_id=identity,
        command={'event_type': event_type, 'payload': payload},
        stream_id=session_stream_id(session), stream_kind='session',
        session=session, operation_id=None, correlation_id=identity,
        events=(HarnessEventSpec(event_type, payload),),
    )


def _policy(runtime):
    return {'policy_sha256': runtime.routing_policy.policy_sha256,
            'policy': runtime.routing_policy.as_dict()}


def _stale_policy(runtime):
    policy = _policy(runtime)
    policy['policy_sha256'] = ('0' if policy['policy_sha256'][0] != '0' else '1') * 64
    return policy


def _no_calls(scenario):
    assert scenario.counts() == Counter()
    assert scenario.worker.requests == []
    assert scenario.reviewer.requests == []


def test_policy_preflight_stale_reviewer_rejects_create_without_writes(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_HARNESS_MANUAL_ROUTING_UPDATES', '1')  # The saved setting that keeps the press.
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = scenario.fabric.harness.runtime
    session = _sessions(scenario)['workflow-ra']
    runtime._ensure_session(session)
    _append(runtime, session, 'routing.policy.bound', _stale_policy(runtime))
    journal = scenario.controller._journal(scenario.workflow_id)
    before = runtime.store.read_stream(session_stream_id(session))
    files_before = {path: path.read_bytes() for path in tmp_path.rglob('*')
                    if path.is_file()}
    mutations = []
    append = runtime.store.append_command

    def observe_append(*args, **kwargs):
        mutations.append((args, kwargs))
        return append(*args, **kwargs)

    monkeypatch.setattr(runtime.store, 'append_command', observe_append)
    with pytest.raises(ModelHarnessRuntimeError, match='workflow-ra.*routing_rebind'):
        scenario.create()
    assert mutations == []
    assert runtime.store.read_stream(session_stream_id(session)) == before
    with pytest.raises(KeyError):
        journal.snapshot()
    assert {path: path.read_bytes() for path in tmp_path.rglob('*')
            if path.is_file()} == files_before
    _no_calls(scenario)


def test_policy_preflight_changed_persisted_binding_blocks_saved_workflow(tmp_path, monkeypatch):
    monkeypatch.setenv('AR_HARNESS_MANUAL_ROUTING_UPDATES', '1')  # Automatic updates would move it and run.
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = scenario.fabric.harness.runtime
    sessions = _sessions(scenario)
    for spec in scenario.workloads:
        runtime._ensure_session(sessions[spec['capsule_id']])
    scenario.create()
    _append(runtime, sessions['workflow-ra'], 'routing.policy.bound', _stale_policy(runtime))
    result = scenario.run()
    assert result['status'] == 'blocked'
    assert 'workflow-ra' in result['reason']
    assert 'routing_rebind' in result['reason']
    assert result['rounds'] == []
    assert scenario.controller._journal(scenario.workflow_id).snapshot()['rounds'] == []
    _no_calls(scenario)


@pytest.mark.parametrize('fault', ['system', 'missing_system', 'missing_routing', 'hash', 'material'])
def test_policy_preflight_validates_latest_exact_policy(tmp_path, fault):
    scenario = _Scenario(tmp_path)
    runtime = scenario.fabric.harness.runtime
    session = _sessions(scenario)['workflow-ra']
    stream_id = session_stream_id(session)
    assert runtime.store.read_stream_page(stream_id, limit=1).events == ()
    directory_before = runtime.store.enumerate_streams(session=session, limit=32)
    runtime.validate_session_policy_compatibility(session)
    assert runtime.store.read_stream_page(stream_id, limit=1).events == ()
    assert runtime.store.enumerate_streams(session=session, limit=32) == directory_before

    if fault != 'missing_system':
        _append(runtime, session, 'context.system', {
            'content': runtime.system_prompt + ' stale' if fault == 'system' else runtime.system_prompt,
        })
    if fault != 'missing_routing':
        policy = _stale_policy(runtime) if fault == 'hash' else _policy(runtime)
        if fault == 'material':
            policy['policy'] = {}
        _append(runtime, session, 'routing.policy.bound', policy)
    with pytest.raises(ModelHarnessRuntimeError):
        runtime.validate_session_policy_compatibility(session)
    # Append current bindings without removing or rewriting the rejected history.
    _append(runtime, session, 'context.system', {'content': runtime.system_prompt})
    _append(runtime, session, 'routing.policy.bound', _policy(runtime))
    retained = runtime.store.read_stream(stream_id)
    runtime.validate_session_policy_compatibility(session)
    assert runtime.store.read_stream(stream_id) == retained
    _no_calls(scenario)


def _lineage_reads(scenario, specs):
    """Source216 (auditor 020437 F3): each participant's file-view check walks its lineage once
    (workspace_session_bindings._capsule_workspace_binding): one indexed, two-row read of each capsule's branch record
    up to its first sub-orchestrator, so a shared parent is read once per participant below it. That is the real
    count, and any further read fails here."""
    capsules = {item.capsule_id: item for item in scenario.fabric.agent_graph.snapshot().capsules}
    reads = Counter()
    for spec in specs:
        capsule_id = spec['capsule_id']
        while capsule_id is not None:
            reads[(session_stream_id(capsules[capsule_id].session), 'conversation.branch.created', 2, False)] += 1
            if capsules[capsule_id].capsule_kind == 'sub_orchestrator':
                break
            capsule_id = capsules[capsule_id].parent_capsule_id
    return reads


def test_policy_preflight_reads_bounded_pages_once_per_participant(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path)
    runtime = scenario.fabric.harness.runtime
    sessions = _sessions(scenario)
    for spec in scenario.workloads:
        runtime._ensure_session(sessions[spec['capsule_id']])
    original = list(scenario.fabric._normalize_workload_specs(scenario.workloads))
    expected = scenario.controller._fingerprint('rocko', original)
    capsule_streams = {session_stream_id(session) for session in sessions.values()}
    assert session_stream_id(sessions['rocko']) in capsule_streams
    pages, sparse = [], []
    read_page = runtime.store.read_stream_page
    read_type = runtime.store.read_stream_events_by_type

    def page(stream_id, *, after_sequence=0, limit=1000):
        if stream_id in capsule_streams:
            pages.append((stream_id, after_sequence, limit))
        return read_page(stream_id, after_sequence=after_sequence, limit=limit)

    def by_type(stream_id, event_type, *, before_sequence=None,
                after_sequence=None, limit=100, newest=False):
        if stream_id in capsule_streams:
            sparse.append((stream_id, event_type, limit, newest))
        return read_type(stream_id, event_type, before_sequence=before_sequence,
                         after_sequence=after_sequence, limit=limit, newest=newest)

    monkeypatch.setattr(runtime.store, 'read_stream_page', page)
    monkeypatch.setattr(runtime.store, 'read_stream_events_by_type', by_type)
    assert scenario.controller._fingerprint('rocko', original) == expected
    participant_streams = {session_stream_id(sessions[s['capsule_id']]) for s in original}
    assert Counter(pages) == Counter((stream, 0, 1) for stream in participant_streams)
    assert Counter(sparse) == Counter(
        (stream, event_type, 1, True) for stream in participant_streams
        for event_type in ('context.system', 'routing.policy.bound')
    ) + _lineage_reads(scenario, original)

    # Two distinct worker assignments share a participating capsule.
    shared = [dict(spec) for spec in original]
    for spec in shared:
        if spec['workload_id'] == 'wb':
            spec['capsule_id'] = 'workflow-wa'
    pages.clear()
    sparse.clear()
    scenario.controller._fingerprint('rocko', shared)
    shared_streams = {session_stream_id(sessions[s['capsule_id']]) for s in shared}
    assert len(shared_streams) == 3
    assert Counter(pages) == Counter((stream, 0, 1) for stream in shared_streams)
    assert Counter(sparse) == Counter(
        (stream, event_type, 1, True) for stream in shared_streams
        for event_type in ('context.system', 'routing.policy.bound')
    ) + _lineage_reads(scenario, shared)
    assert session_stream_id(sessions['rocko']) not in {row[0] for row in pages}
    _no_calls(scenario)
