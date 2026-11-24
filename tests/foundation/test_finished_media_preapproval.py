"""Unsupported finisher requests must not become approval pauses."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    TOOL_DISCOVERY_SCHEMA_VERSIONS, MediatedToolApprovalRequired,
    MediatedToolExecutionError, MediatedToolPermissionDenied,
)
from .test_mediated_application_services import _specialist_service
from .test_mediated_tool_execution import _executor
from .test_orchestrator_tool_preflight import environment, approval


def registry_for(calls):
    discovery = max(TOOL_DISCOVERY_SCHEMA_VERSIONS)
    return default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service('media.finish', calls), principal_id='capsule/rocko', discovery_version=discovery),
        discovery_version=discovery)


@pytest.mark.parametrize('payload', [
    {'action': 'run', 'operation_id': 'meter', 'plan': {'mode': 'measure_loudness'}},
    {'action': 'generate'}, {'action': []}, {'action': True}, {},
])
def test_unsupported_finisher_action_never_asks_approval_or_dispatches(tmp_path, payload):
    env, calls = environment(tmp_path), []
    executor = _executor(env, registry_for(calls))
    call = env.invocation('invalid-meter', tool_id='application.media.finish', tool_version='1.0.1',
                          arguments={'payload': payload})
    for check in (lambda: executor.validate_invocation_authority(call, env.binding),
                  lambda: executor.approve(call, env.binding, approval(env, call))):
        with pytest.raises(ValueError, match='submit'):
            check()
        assert executor.events_for_invocation(call.invocation_id) == ()
    hashes = []
    for replay in (False, True):
        with pytest.raises(MediatedToolExecutionError) as rejected:
            executor.execute(call, env.binding)
        assert rejected.value.code == 'invalid_arguments'
        receipt = rejected.value.receipt
        assert receipt.replayed is replay and receipt.approval_id is None
        assert receipt.prepared_event_hash is None and receipt.result_artifact is None
        hashes.append(receipt.terminal_event_hash)
    assert hashes[0] == hashes[1] and calls == []


def test_valid_submit_still_requires_exact_approval_and_replays_without_another_effect(tmp_path):
    env, calls = environment(tmp_path), []
    executor = _executor(env, registry_for(calls))
    payload = {'action': 'submit', 'operation_id': 'meter', 'idempotency_key': 'meter',
               'plan': {'mode': 'measure_loudness'}}
    call = env.invocation('valid-meter', tool_id='application.media.finish', tool_version='1.0.1',
                          arguments={'payload': payload})
    assert executor.validate_invocation_authority(call, env.binding).approval_required
    with pytest.raises(MediatedToolApprovalRequired):
        executor.execute(call, env.binding)
    exact = approval(env, call)
    with pytest.raises(MediatedToolPermissionDenied, match='another invocation'):
        executor.approve(call, env.binding, replace(exact, invocation_sha256='0'*64))
    executor.approve(call, env.binding, exact)
    result = executor.execute(call, env.binding)
    replay = executor.execute(call, env.binding)
    assert result.receipt.approval_id == exact.approval_id and replay.receipt.replayed
    assert len(calls) == 1 and calls[0]['payload'] == payload


def test_observer_default_and_existing_status_stay_read_only():
    registry = registry_for([])
    observer = registry.resolve('application.media.finish.observe', '1.0.1')
    assert not observer.definition.approval_required
    assert observer.validate_arguments({'payload': {}}) == {'payload': {}}
    observer.validate_arguments({'payload': {'action': 'status', 'operation_id': 'meter'}})
    with pytest.raises(ValueError, match='submit'):
        observer.validate_arguments({'payload': {'action': 'submit'}})
