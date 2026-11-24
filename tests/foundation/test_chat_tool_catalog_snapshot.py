"""Exact approvals survive availability changes, never definition changes."""
import time

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.mediated_tool_contracts import MediatedToolIndeterminate
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


def _paused(tmp_path):
    worker = _ToolExecutor((('Discover exact schema.', (ModelToolCall(
        'schema', 'tool_schema', {'tool_id': 'application.fixture.write'}),)),
        ('', (ModelToolCall('write', 'application_fixture_write', {'payload': {'value': 7}}),)),
        ('Saved.', ())))
    fabric, broker, calls = _mediated_chat_fabric(tmp_path, worker)
    result = fabric.chat(capsule_id='rocko', request_id='catalog-readiness', prompt='Save this value.')
    assert result['status'] == 'waiting_approval'
    return fabric, broker, calls, worker, result['pause']['details']['tool']['pending']


def test_availability_change_keeps_exact_pending_approval_and_resume(tmp_path, monkeypatch):
    fabric, broker, calls, worker, pending = _paused(tmp_path)
    original = fabric._application_services.catalog

    def changed(**kwargs):
        value = original(**kwargs)
        return {**value, 'capabilities': [entry for entry in value['capabilities']
                                         if entry['capability_id'] != 'system.health']}

    monkeypatch.setattr(fabric._application_services, 'catalog', changed)
    status = fabric.chat_tool_control(capsule_id='rocko', request_id='catalog-readiness', action='pending')
    assert status['pending'][0] == pending
    fabric.chat_tool_control(capsule_id='rocko', request_id='catalog-readiness', action='approve',
        invocation_id=pending['invocation']['invocation_id'],
        expected_invocation_sha256=pending['invocation_sha256'], approval_id='catalog-readiness-approved',
        approved_by='user', expires_at_ns=time.time_ns()+60_000_000_000)
    result = fabric.chat(capsule_id='rocko', request_id='catalog-readiness', prompt='Save this value.')
    assert result['status'] == 'completed' and len(calls) == 1 and len(worker.requests) == 3
    assert broker.snapshot()['active_count'] == 0


def test_expired_pending_lease_requires_a_fresh_request_without_effects(tmp_path, monkeypatch):
    fabric, broker, calls, worker, pending = _paused(tmp_path)
    lease_id = pending['invocation']['lease_id']
    lease = broker.lease_view(lease_id)
    after_expiry = lease.receipt.expires_at_ns + 1
    monkeypatch.setattr(time, 'time_ns', lambda: after_expiry)
    broker.recover_expired(now_ns=after_expiry)
    with pytest.raises(RuntimeError, match='start it again for a fresh review'):
        fabric.chat_tool_control(capsule_id='rocko', request_id='catalog-readiness', action='pending')
    assert not calls and len(worker.requests) == 2


def test_definition_drift_still_refuses_saved_catalog(tmp_path, monkeypatch):
    from dataclasses import replace
    fabric, broker, calls, _worker, _pending = _paused(tmp_path)
    original = fabric._application_services.definition

    def changed(capability_id):
        definition = original(capability_id)
        if capability_id == 'fixture.write':
            definition = replace(definition, summary='Changed exact implementation contract.')
        return definition

    monkeypatch.setattr(fabric._application_services, 'definition', changed)
    with pytest.raises(MediatedToolIndeterminate, match="tools changed"):
        fabric.chat_tool_control(capsule_id='rocko', request_id='catalog-readiness', action='pending')
    assert not calls
    fabric.cancel_chat(capsule_id='rocko', request_id='catalog-readiness')
    assert broker.snapshot()['active_count'] == 0


def test_legacy_request_is_not_retrofitted_and_retains_exact_drift_refusal(tmp_path, monkeypatch):
    from agent_rocko.chat_tool_catalog_snapshot import save_chat_catalog
    monkeypatch.setattr('agent_rocko.chat_tool_catalog_snapshot.save_chat_catalog', lambda *args: None)
    fabric, broker, calls, _worker, _pending = _paused(tmp_path)
    # Only the initial turn simulates the pre-snapshot release. Exercise the
    # actual new guard when that real legacy pending turn is later resumed.
    monkeypatch.setattr('agent_rocko.chat_tool_catalog_snapshot.save_chat_catalog', save_chat_catalog)
    original = fabric._application_services.catalog
    monkeypatch.setattr(fabric._application_services, 'catalog', lambda **kwargs: {
        **original(**kwargs), 'capabilities': [entry for entry in original(**kwargs)['capabilities']
                                              if entry['capability_id'] != 'system.health']})
    with pytest.raises(MediatedToolIndeterminate, match='differs from its exact authority'):
        fabric.chat_tool_control(capsule_id='rocko', request_id='catalog-readiness', action='pending')
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', 'catalog-readiness')
    authority = fabric._operation_authority(operation)
    assert not fabric.event_store.read_correlation(authority.stream_id, 'chat-tool-catalog')
    assert not calls
    monkeypatch.setattr(fabric._application_services, 'catalog', original)
    fabric.chat_tool_control(capsule_id='rocko', request_id='catalog-readiness', action='approve',
        invocation_id=_pending['invocation']['invocation_id'],
        expected_invocation_sha256=_pending['invocation_sha256'], approval_id='legacy-unchanged-catalog',
        approved_by='user', expires_at_ns=time.time_ns()+60_000_000_000)
    result = fabric.chat(capsule_id='rocko', request_id='catalog-readiness', prompt='Save this value.')
    assert result['status'] == 'completed' and len(calls) == 1
    assert not fabric.event_store.read_correlation(authority.stream_id, 'chat-tool-catalog')
    assert broker.snapshot()['active_count'] == 0


def test_removed_service_gives_typed_refusal_before_registry_build(tmp_path, monkeypatch):
    fabric, broker, calls, _worker, _pending = _paused(tmp_path)
    original = fabric._application_services.definition
    original_catalog = fabric._application_services.catalog
    monkeypatch.setattr(fabric._application_services, 'definition',
        lambda name: None if name == 'fixture.write' else original(name))
    # A genuinely removed registration is also absent from the current catalog.
    def without_removed(**kwargs):
        value = original_catalog(**kwargs)
        return {**value, 'capabilities': [entry for entry in value['capabilities']
                                         if entry['capability_id'] != 'fixture.write']}
    monkeypatch.setattr(fabric._application_services, 'catalog', without_removed)
    with pytest.raises(MediatedToolIndeterminate, match='tools changed'):
        fabric.chat_tool_control(capsule_id='rocko', request_id='catalog-readiness', action='pending')
    assert not calls
    fabric.cancel_chat(capsule_id='rocko', request_id='catalog-readiness')
    assert broker.snapshot()['active_count'] == 0


def test_same_request_rejects_a_different_binding(tmp_path):
    from dataclasses import replace
    from agent_rocko.chat_tool_catalog_snapshot import read_chat_catalog
    fabric, broker, calls, worker, _pending = _paused(tmp_path)
    capsule = fabric._chat_capsule('rocko')
    context = fabric._chat_request_system_context(capsule, 'catalog-readiness')
    binding = fabric.harness.runtime.routing_policy.bind('chat', worker.route,
        core_system_prompt=fabric.harness.runtime.system_prompt + '\n\n' + context)
    assert read_chat_catalog(fabric, capsule, 'catalog-readiness', binding) is not None
    with pytest.raises(MediatedToolIndeterminate, match='request authority'):
        read_chat_catalog(fabric, capsule, 'catalog-readiness',
                          replace(binding, core_system_sha256='0'*64))
    assert not calls
    fabric.cancel_chat(capsule_id='rocko', request_id='catalog-readiness')
    assert broker.snapshot()['active_count'] == 0


def test_observation_only_prebudget_legacy_stream_is_never_retrofitted(tmp_path):
    from agent_rocko.chat_tool_catalog_snapshot import save_chat_catalog
    from agent_rocko.harness_event_store import HarnessEventSpec
    fabric, broker, _calls, worker, _pending = _paused(tmp_path)
    capsule = fabric._chat_capsule('rocko')
    request = 'prebudget-legacy'
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', request)
    authority = fabric._operation_authority(operation)
    # A valid canonical envelope with no policy/budget/prepared marker at all.
    # Its contents need not be trusted to know this is an already-used namespace.
    fabric.event_store.append_command(command_id='prebudget-legacy-observation',
        command={'fixture': 'observation-only'}, stream_id=authority.stream_id,
        stream_kind='operation', session=authority.session, operation_id=operation,
        correlation_id='model-tools/' + request,
        events=(HarnessEventSpec('mediated_model_turn.model_observed', {'legacy_fixture': True}),))
    # No provider/binding/catalog lookup is needed to preserve an existing run.
    save_chat_catalog(fabric, capsule, request, None, authority, None, None)
    assert not fabric.event_store.read_correlation(authority.stream_id, 'chat-tool-catalog')
    fabric.cancel_chat(capsule_id='rocko', request_id='catalog-readiness')
    assert broker.snapshot()['active_count'] == 0


def test_frozen_membership_never_bypasses_current_backend_unavailability(tmp_path, monkeypatch):
    from agent_rocko.application_services import ApplicationCapabilityStatus
    fabric, broker, calls, _worker, pending = _paused(tmp_path)
    original = fabric._application_services._status

    def unavailable(registration):
        if registration.definition.capability_id == 'fixture.write':
            return ApplicationCapabilityStatus('fixture.write', 'unavailable', 'stopped',
                'verified', False, reason='Fixture backend deliberately stopped.')
        return original(registration)

    monkeypatch.setattr(fabric._application_services, '_status', unavailable)
    fabric.chat_tool_control(capsule_id='rocko', request_id='catalog-readiness', action='approve',
        invocation_id=pending['invocation']['invocation_id'],
        expected_invocation_sha256=pending['invocation_sha256'], approval_id='unavailable-still-denied',
        approved_by='user', expires_at_ns=time.time_ns()+60_000_000_000)
    fabric.chat(capsule_id='rocko', request_id='catalog-readiness', prompt='Save this value.')
    operation, _, _ = fabric._chat_tool_operation_ids('rocko', 'catalog-readiness')
    authority = fabric._operation_authority(operation)
    failed = fabric.event_store.read_stream_events_by_type(authority.stream_id, 'mediated_tool.failed')
    assert len(failed) == 1 and 'Fixture backend deliberately stopped' in failed[0].payload['failure_detail']
    assert not calls and broker.snapshot()['active_count'] == 0
