"""Schema-invalid provider calls give durable feedback without effects or new authority."""
from dataclasses import replace
import json
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_tool_contracts import (
    MediatedToolExecutionError, MediatedToolPermissionDenied,
)
from agent_rocko.model_provider import ModelExecutionCancelled
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_context_rollover import _request
from .test_mediated_tool_execution import _executor, _turn_runner, _ScriptedProvider
from .test_task_input_rejection import setup


# Exact arguments in the second HTTP tool call from native-mixed-20260909-05.
INVALID_ASSESS = {
    'assessment_id': 'native-mixed-20260909-05-assess-retry-1',
    'capability_id': 'coding.is_even_check', 'evidence_sha256': [], 'requirement_ids': [],
}


@pytest.mark.parametrize('tool_id,arguments', [
    ('application.self_build.assess', INVALID_ASSESS),
    ('application.self_build.assess', {}),
    ('application.self_build.assess', {**INVALID_ASSESS, 'requirement_ids': 'is-even'}),
    ('application.self_build.assess', {**INVALID_ASSESS, 'requirement_ids': [False]}),
    ('application.self_build.assess', {**INVALID_ASSESS, 'approved_by': 'user'}),
    ('repository.file_hash', {'path': False}),
])
def test_schema_rejection_is_durable_and_replayed_without_authority(tmp_path, tool_id, arguments):
    env, registry, _, calls = setup(tmp_path)
    invocation = env.invocation('schema-invalid', tool_id=tool_id, arguments=arguments)
    def forbidden(*args, **kwargs):
        pytest.fail('Schema-invalid input reached approval authority')
    receipts = []
    for replayed in (False, True):
        executor = _executor(env, registry)
        executor.task_approval_authority = SimpleNamespace(authorize=forbidden)
        with pytest.raises(MediatedToolExecutionError) as caught:
            executor.execute(invocation, env.binding)
        receipt = caught.value.receipt
        assert caught.value.code == 'invalid_arguments'
        assert 'Nothing was approved or executed' in caught.value.failure_detail
        assert receipt.replayed is replayed
        assert receipt.decision == 'deny' and receipt.status == 'failed'
        assert receipt.approval_id is None and receipt.prepared_event_hash is None
        receipts.append(receipt)
    assert receipts[0].terminal_event_hash == receipts[1].terminal_event_hash
    assert [e.event_type for e in executor._events(invocation.invocation_id)] == ['mediated_tool.failed']
    assert calls == []


def test_schema_feedback_survives_interruption_and_model_corrects_its_arguments(tmp_path):
    env, registry, authority, calls = setup(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [
        ('', (ModelToolCall('invalid-array', 'application_self_build_assess', INVALID_ASSESS),)),
        ('', (ModelToolCall('invalid-path', 'repository_file_hash', {'path': False}),)),
        ('', (ModelToolCall('corrected-path', 'repository_file_hash', {'path': 'sample.txt'}),)),
        ('Corrected the rejected argument and inspected the file.', ()),
    ])
    provider.context_tokens = 16384
    request = _request('schema-rejection-recovery')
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
    assert result.turn_count == 4 and result.tool_call_count == 3
    assert [r.status for r in result.tool_receipts] == ['failed', 'failed', 'succeeded']
    assert result.tool_receipts[0].replayed
    feedback = json.loads(next(m.content for m in provider.requests[1].messages if m.role == 'tool'))
    assert feedback['receipt']['error_code'] == 'invalid_arguments'
    assert 'requirement_ids' in feedback['failure'] and 'too few items' in feedback['failure']
    assert runner.run(request).replayed and len(provider.requests) == 4
    assert calls == []


def test_invalid_schema_cannot_bypass_fence_or_cancellation(tmp_path):
    env, registry, _, _ = setup(tmp_path)
    executor = _executor(env, registry)
    invocation = env.invocation('invalid-fenced', tool_id='application.self_build.assess',
                                arguments=INVALID_ASSESS)
    with pytest.raises(MediatedToolPermissionDenied):
        executor.execute(replace(invocation, fencing_token=env.fencing_token + 1), env.binding)
    signal = threading.Event()
    signal.set()
    with pytest.raises(ModelExecutionCancelled):
        executor.execute(invocation, env.binding, cancellation=signal)
    assert executor._events(invocation.invocation_id) == ()
