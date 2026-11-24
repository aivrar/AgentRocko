"""Exact host-reader receipts are read evidence, never unverified effects."""
from dataclasses import replace
from types import SimpleNamespace
import time

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolApproval
from agent_rocko.mediated_tool_control import MediatedToolControlAuthority
from agent_rocko.mediated_model_tools import MediatedModelToolApprovalPending
from .test_context_page_allocation import _setup
from .test_mediated_context_rollover import _registry
from .test_mediated_tool_execution import _turn_runner


def completed(tmp_path, monkeypatch, *, write=False):
    env, provider, _, runner, request, _, _ = _setup(tmp_path, monkeypatch=monkeypatch, version=26)
    if write:
        registry = _registry(lambda _ctx, args: {'text': '\"\\\n?' * 7000}, effect='workspace_write')
        runner, executor = _turn_runner(env, provider, registry)
        with pytest.raises(MediatedModelToolApprovalPending) as pending:
            runner.run(request)
        invocation = pending.value.invocation
        now = time.time_ns()
        executor.approve(invocation, env.binding, MediatedToolApproval(
            'exact-write', invocation.invocation_sha256, 'user', now, now + 60_000_000_000))
    result = runner.run(request)
    assert result.tool_call_count == 5 and len(provider.requests) == 3
    return runner, MediatedToolControlAuthority(runner.tool_executor, env.binding)


@pytest.mark.parametrize('write', [False, True])
def test_real_reader_receipts_do_not_create_false_incomplete_saved_work(tmp_path, monkeypatch, write):
    runner, control = completed(tmp_path, monkeypatch, write=write)
    result = control.saved_effect_receipts()
    if write:
        assert 'incomplete' not in result and 'unverified_entries' not in result
        assert len(result['completed_actions']) == 1
        assert result['completed_actions'][0]['tool_id'] == 'fixture.operation'
        assert not result['instruction_authority'] and not result['background_completion_verified']
    else:
        assert result is None
    assert len(runner.provider.requests) == 3, 'Saved receipt inspection must not rerun a tool or model.'


@pytest.mark.parametrize('bad', ['version', 'definition', 'routing', 'arguments', 'terminal'])
def test_bad_reader_identity_stays_explicitly_unverified(tmp_path, monkeypatch, bad):
    runner, control = completed(tmp_path, monkeypatch)
    events = control._stream_events()
    prepared = next(event for event in events if event.event_type == 'mediated_tool.prepared'
                    and event.payload['invocation']['tool_id'] == 'context.read_tool_result')
    payload = dict(prepared.payload)
    invocation = dict(payload['invocation'])
    if bad == 'version':
        invocation['tool_version'] = '999.0.0'
    elif bad == 'definition':
        payload['definition_sha256'] = '0' * 64
    elif bad == 'routing':
        invocation['routing_receipt_sha256'] = '0' * 64
    elif bad == 'arguments':
        invocation['arguments'] = {**invocation['arguments'], 'limit': 0}
    else:
        original = runner.tool_executor.terminal_receipt
        def damaged(invocation_id):
            receipt = original(invocation_id)
            return replace(receipt, definition_sha256='0' * 64) if invocation_id == invocation['invocation_id'] else receipt
        monkeypatch.setattr(runner.tool_executor, 'terminal_receipt', damaged)
    payload['invocation'] = invocation
    # Inject a damaged read-view at this aggregation boundary. The real store
    # rejects changed event hashes earlier; no canonical stored event is edited.
    replacement = SimpleNamespace(**{**vars(prepared), 'payload': payload})
    monkeypatch.setattr(control, '_stream_events', lambda: tuple(
        replacement if event.event_hash == prepared.event_hash else event for event in events))
    result = control.saved_effect_receipts()
    assert result['completed_actions'] == [] and result['incomplete'] is True
    assert result['unverified_entries'] == 1
    assert len(runner.provider.requests) == 3
