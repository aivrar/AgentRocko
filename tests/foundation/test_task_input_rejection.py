"""Malformed nested tool JSON cannot crash approval, run effects, or gain authority on replay."""
from dataclasses import replace
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.execution_archive_sources import ExecutionSourceReader
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import (
    MediatedToolApproval, MediatedToolExecutionError, MediatedToolInvalidArguments,
    MediatedToolPermissionDenied,
)
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.task_build_authorization import TaskBuildAuthorization
from .test_mediated_application_services import _specialist_service
from .test_mediated_tool_execution import _environment, _executor, _turn_runner, _ScriptedProvider
from .test_mediated_context_rollover import _request


def setup(tmp_path):
    env = _environment(tmp_path)
    env = replace(env, binding=default_harness_routing_policy().bind(
        'operation.repository-self-build.worker', env.binding.route, core_system_prompt='Build.'))
    calls = []
    full = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
        _specialist_service('self_build.manage', calls), principal_id='capsule/fixture'))
    registry = MediatedToolRegistry()
    for name in ('application.self_build.author', 'application.self_build.author_state', 'application.self_build.assess',
                 'application.self_build.qualify', 'repository.file_hash'):
        entry = full.resolve(name, '1.0.0')
        registry.register(entry.definition, entry.handler, argument_validator=entry.argument_validator)
    registry.seal()
    authority = object.__new__(TaskBuildAuthorization)
    def forbidden(*args, **kwargs):
        pytest.fail('Malformed input reached task authority or candidate reservation')
    authority._task = forbidden
    return env, registry, authority, calls


@pytest.mark.parametrize('payload', ['{"action":"prepare",', '{"action":"assess","value":NaN}',
                                    '[' * 1200 + '0' + ']' * 1200, '{"action":[]}',
                                    '{"action":"candidate","candidate_id":"saved"}',
                                    '{"action":"qualify","candidate_id":"saved"}',
                                    '{"action":"promotion_handoff","candidate_id":"saved"}'])
def test_malformed_input_has_durable_denial_and_cannot_be_approved_on_replay(tmp_path, payload):
    env, registry, authority, calls = setup(tmp_path)
    invocation = env.invocation('invalid-json', tool_id='application.self_build.author',
                                arguments={'payload_json': payload})
    receipts = []
    for replayed in (False, True):
        executor = _executor(env, registry)
        executor.task_approval_authority = authority
        with pytest.raises(MediatedToolExecutionError) as caught:
            executor.execute(invocation, env.binding)
        receipt = caught.value.receipt
        assert caught.value.code == 'invalid_arguments'
        assert 'Nothing was approved or executed' in caught.value.failure_detail
        assert receipt.replayed is replayed
        assert receipt.decision == 'deny' and receipt.status == 'failed'
        assert receipt.approval_id is None and receipt.prepared_event_hash is None
        assert receipt.result_artifact is None
        receipts.append(receipt)
    assert receipts[0].terminal_event_hash == receipts[1].terminal_event_hash
    schema = json.loads((Path(__file__).resolve().parents[2] /
        'contracts/product/mediated-tool-receipt.schema.json').read_text(encoding='utf-8'))
    Draft202012Validator(schema).validate(receipts[0].as_dict())
    for changes in ({'decision':'allow'}, {'decision':'require_approval'},
                    {'prepared_event_hash':'a'*64}, {'status':'indeterminate'}, {'error_code':'handler_failed'}):
        with pytest.raises(ValueError):
            replace(receipts[0], **changes)
        assert list(Draft202012Validator(schema).iter_errors({**receipts[0].as_dict(), **changes}))
    events = executor._events(invocation.invocation_id)
    assert [e.event_type for e in events] == ['mediated_tool.approval_required', 'mediated_tool.failed']
    reader = ExecutionSourceReader(env.event_store, env.artifact_store)
    record = reader.resolve(events[-1].stream_id, events[-1].sequence)
    page = reader.recall(record, readable_capsule_ids=('capsule-tool-worker',))
    assert json.loads(page['content'])['decision'] == 'deny'
    manual = MediatedToolApproval('manual', invocation.invocation_sha256, 'user',
                                 env.now_ns, env.now_ns + 10**12)
    with pytest.raises(MediatedToolPermissionDenied):
        executor.approve(invocation, env.binding, manual)
    assert calls == []


def test_rejection_feedback_survives_interruption_then_model_can_continue(tmp_path):
    env, registry, authority, calls = setup(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('bad-json', 'application_self_build_author', {'payload_json':'{"action":'}),)),
        ('', (ModelToolCall('read', 'repository_file_hash', {'path':'sample.txt'}),)),
        ('Input rejected without effects; file inspected.', ()),
    ])
    provider.context_tokens = 16384
    request = _request('invalid-json-recovery')
    class Interrupted(RuntimeError):
        pass
    runner, executor = _turn_runner(env, provider, registry)
    executor.task_approval_authority = authority
    original = runner._context_messages
    def interrupt(base, messages, sha, turn, promoted, **kwargs):
        if turn == 2:
            raise Interrupted()
        return original(base, messages, sha, turn, promoted, **kwargs)
    runner._context_messages = interrupt
    with pytest.raises(Interrupted):
        runner.run(request)
    runner, executor = _turn_runner(env, provider, registry)
    executor.task_approval_authority = authority
    result = runner.run(request)
    assert result.turn_count == 3 and result.tool_call_count == 2
    assert [r.status for r in result.tool_receipts] == ['failed', 'succeeded']
    assert result.tool_receipts[0].replayed
    feedback = json.loads(next(m.content for m in provider.requests[1].messages if m.role == 'tool'))
    assert feedback['receipt']['error_code'] == 'invalid_arguments'
    assert 'application.self_build.prepare' in feedback['failure']
    assert runner.run(request).replayed and len(provider.requests) == 3
    assert calls == []


def test_saved_approval_cannot_mask_malformed_input():
    authority = object.__new__(TaskBuildAuthorization)
    invocation = SimpleNamespace(tool_id='application.self_build.author', arguments={'payload_json':'{"action":'})
    with pytest.raises(MediatedToolInvalidArguments):
        authority.authorize(invocation)
    with pytest.raises(MediatedToolPermissionDenied, match='saved task approval has invalid arguments'):
        authority.authorize(invocation, previous=object())


def test_wrong_author_action_returns_feedback_for_candidate_read_within_same_turn(tmp_path):
    env, registry, authority, calls = setup(tmp_path)
    payload = {'payload_json': '{"action":"candidate","candidate_id":"saved"}'}
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('wrong-tool', 'application_self_build_author', payload),)),
        ('', (ModelToolCall('correct-read', 'application_self_build_author_state', payload),)),
        ('Candidate read completed without authoring.', ()),
    ])
    provider.context_tokens = 16384
    runner, executor = _turn_runner(env, provider, registry)
    executor.task_approval_authority = authority
    request = _request('wrong-author-action-recovery')
    result = runner.run(request)
    assert result.turn_count == 3 and result.tool_call_count == 2
    assert [row.status for row in result.tool_receipts] == ['failed', 'succeeded']
    feedback = json.loads(next(m.content for m in provider.requests[1].messages if m.role == 'tool'))
    assert feedback['receipt']['error_code'] == 'invalid_arguments'
    assert 'application.self_build.author_state' in feedback['failure']
    assert result.tool_receipts[0].approval_id is None
    assert len(calls) == 1 and calls[0]['payload'] == {'action': 'candidate', 'candidate_id': 'saved'}
    assert runner.run(request).replayed and len(provider.requests) == 3 and len(calls) == 1

    invocation = env.invocation('saved-wrong-action', tool_id='application.self_build.author', arguments=payload)
    with pytest.raises(MediatedToolPermissionDenied, match='saved task approval'):
        authority.authorize(invocation, previous=object())
