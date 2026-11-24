"""Only a new, unexecuted chat identity receives a definite policy rejection."""
import uuid

import pytest

from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_harness_runtime import (
    HarnessChatPolicyRejected, HarnessSessionPolicyMismatch,
)
from agent_rocko.orchestrator_application_services import _translate
from .test_model_harness_runtime import _runtime, _session


@pytest.mark.parametrize('policy_kind', ['system', 'routing'])
@pytest.mark.parametrize('existing', [False, True])
def test_policy_rejection_preserves_prior_attempts_and_never_dispatches(tmp_path, policy_kind, existing):
    runtime, worker, reviewer = _runtime(tmp_path, ['saved answer'])
    session = _session()
    runtime.chat(session, request_id='saved-turn', prompt='hello')
    stream_id = session_stream_id(session)
    identity = 'stale-policy-' + uuid.uuid4().hex
    event_type, payload = (
        ('context.system', {'content': runtime.system_prompt + ' stale'})
        if policy_kind == 'system' else
        ('routing.policy.bound', {'policy_sha256': '0' * 64, 'policy': {}})
    )
    runtime.store.append_command(
        command_id=identity, command={'test': policy_kind}, stream_id=stream_id,
        stream_kind='session', session=session, operation_id=None,
        correlation_id=identity, events=(HarnessEventSpec(event_type, payload),),
    )
    before = runtime.store.read_stream(stream_id)
    with pytest.raises(HarnessSessionPolicyMismatch) as raised:
        runtime.chat(session, request_id='saved-turn' if existing else 'new-turn', prompt='hello')
    error = raised.value
    assert isinstance(error, HarnessChatPolicyRejected) is (not existing)
    response = _translate(error, 'orchestrators.chat')
    assert response.code == ('orchestrators.chat.conflict' if existing else
                             f'orchestrators.chat.{policy_kind}_policy_rejected')
    assert response.status == 409
    assert runtime.store.read_stream(stream_id) == before
    assert len(worker.requests) == 1 and not reviewer.requests
    # The failed call releases execution ownership, including on the prior-ID path.
    with runtime.store.acquire_execution_lease(stream_id):
        pass


def test_failed_policy_evidence_read_never_claims_no_execution(tmp_path, monkeypatch):
    runtime, _, _ = _runtime(tmp_path, [])
    runtime._ensure_session(_session())
    calls = []

    def incompatible(session, **kwargs):
        calls.append(kwargs)
        raise HarnessSessionPolicyMismatch('routing')

    monkeypatch.setattr(runtime, '_ensure_session', incompatible)

    def unavailable(*args, **kwargs):
        raise RuntimeError('canonical read unavailable')

    monkeypatch.setattr(runtime.store, 'read_correlation', unavailable)
    with pytest.raises(RuntimeError, match='canonical read unavailable') as raised:
        runtime.chat(_session(), request_id='cannot-prove', prompt='hello')
    assert not isinstance(raised.value, HarnessChatPolicyRejected)
    assert _translate(raised.value, 'orchestrators.chat').code == 'orchestrators.chat.conflict'
    from agent_rocko.model_provider import ModelExecutionCancelled
    assert _translate(ModelExecutionCancelled(), 'orchestrators.chat').code == 'orchestrators.chat.stopped'
    # Last, so the claim checks run first: proves the policy-mismatch path ran,
    # not just the later canonical read that raises the same error.
    assert calls == [{'bounded': True}]
