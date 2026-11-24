"""A new research grant can report saved evidence after its final allowed search."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.mediated_tool_execution import MediatedToolExecutor
import agent_rocko.task_execution_authorization as policy
from .test_public_research_workflow import setup
from .test_workflow_task_requirements import create_from_user
from . import test_task_execution_authorization as support


@pytest.mark.parametrize('version,ending', [(35, 'limit'), (36, 'limit'),
    ('current', 'limit'), ('current', 'revoked'), ('current', 'expired')])
def test_exhausted_search_returns_receipt_only_for_new_live_grants(tmp_path, monkeypatch, version, ending):
    scenario, runtime, transport = setup(tmp_path, monkeypatch)
    authority = scenario.fabric.task_execution_authority
    if version != 'current':
        monkeypatch.setattr(policy, '_POLICY_VERSION', version)
    authority.grant(support.USER, capsule_id='rocko', request_id='requirements-user', prompt=support.PROMPT,
        options={'mode': 'full_auto', 'max_effects': 1, 'allow_public_research': True})
    create_from_user(scenario, runtime, support.PROMPT)
    dispatch = MediatedToolExecutor.execute
    replayed = []
    def checked_dispatch(executor, invocation, binding, **kwargs):
        try:
            return dispatch(executor, invocation, binding, **kwargs)
        except MediatedToolExecutionError as error:
            if error.code != 'action_limit_reached':
                raise
            before = executor.events_for_invocation(invocation.invocation_id)
            with pytest.raises(MediatedToolExecutionError) as retry:
                dispatch(executor, invocation, binding, **kwargs)
            assert retry.value.receipt.replayed
            assert retry.value.receipt.terminal_event_hash == error.receipt.terminal_event_hash
            assert retry.value.failure_detail == error.failure_detail
            assert executor.events_for_invocation(invocation.invocation_id) == before
            for changed in ({'prepared_event_hash': '0' * 64}, {'approval_id': 'not-approved'},
                            {'error_code': 'permission_denied'}):
                with pytest.raises(ValueError):
                    replace(error.receipt, **changed)
            replayed.append(invocation.invocation_id)
            raise
    monkeypatch.setattr(MediatedToolExecutor, 'execute', checked_dispatch)
    original = scenario.worker.execute
    calls = []
    def execute(request, **kwargs):
        calls.append(request)
        result = original(request, **kwargs)
        if len(calls) <= 2:
            if len(calls) == 2:
                if ending == 'revoked':
                    authority.revoke(support.USER, capsule_id='rocko', request_id='requirements-user')
                elif ending == 'expired':
                    capsule = scenario.fabric._chat_capsule('rocko')
                    expires = authority._records(capsule, 'requirements-user')[0].payload['expires_at_ns']
                    monkeypatch.setattr(policy, 'time', SimpleNamespace(time_ns=lambda: expires))
            return replace(result, content='', finish_reason='tool_calls', tool_calls=(
                ModelToolCall(f'search-{len(calls)}', 'web_search', {'query': f'public reference {len(calls)}'}),))
        text = '\n'.join(m.content for m in request.messages if m.role == 'tool')
        assert 'action_limit_reached' in text
        assert 'docs.example.org/guide' in text  # Successful evidence remains available.
        return result
    scenario.worker.execute = execute
    result = scenario.run()
    # B2: past the limit, every grant version refuses the search with a receipt; before, policy 35/36 grants failed
    # the turn. Revoked and expired grants still block.
    new_limit = ending == 'limit'
    assert result['status'] == ('accepted' if new_limit else 'blocked'), result
    assert len(transport.calls) == 1
    assert len(calls) == (3 if new_limit else 2)
    assert authority.status(support.USER, capsule_id='rocko')['grants'][0]['effects_used'] == 1
    operation = scenario.controller.read(scenario.workflow_id)['current_operation_id']
    graph = scenario.fabric._operation_authority(operation)
    events = graph.event_store.read_stream(graph.stream_id)
    refusals = [e for e in events if e.event_type == 'mediated_tool.failed'
                and e.payload.get('error_code') == 'action_limit_reached']
    assert len(refusals) == int(new_limit)
    assert len(replayed) == int(new_limit)
    if new_limit:
        receipt = refusals[0].payload
        assert receipt['decision'] == 'deny'
        assert receipt['approval_id'] is receipt['prepared_event_hash'] is receipt['result_artifact'] is None
        same_call = [e for e in events if e.correlation_id == refusals[0].correlation_id]
        assert [e.event_type for e in same_call] == ['mediated_tool.approval_required', 'mediated_tool.failed']
        authority.revoke(support.USER, capsule_id='rocko', request_id='requirements-user')
        assert scenario.run()['status'] == 'accepted'
        assert len(calls) == 3 and len(transport.calls) == 1
        assert graph.event_store.read_stream(graph.stream_id) == events
    support._clear(scenario.broker)
