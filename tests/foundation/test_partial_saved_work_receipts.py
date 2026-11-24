"""One damaged receipt cannot hide unrelated work or become trusted evidence."""
import json
import time
from types import SimpleNamespace

import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolApproval, MediatedToolDefinition, MediatedToolExecutionError
from agent_rocko.mediated_tool_control import MediatedToolControlAuthority
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from .test_mediated_tool_execution import _environment, _executor, _fixture_registry


@pytest.mark.parametrize("bad", ["missing", "malformed", "authority"])
def test_independent_saved_receipts_survive_one_unverifiable_entry(tmp_path, monkeypatch, bad):
    environment = _environment(tmp_path)
    calls = []
    executor = _executor(environment, _fixture_registry(lambda context, args: calls.append(args) or args,
                                                        effect="workspace_write"))
    invocations = [environment.invocation(f"saved-{i}", tool_id="fixture.operation", arguments={"value": i})
                   for i in (1, 2)]
    for i, invocation in enumerate(invocations):
        now = time.time_ns()
        executor.approve(invocation, environment.binding, MediatedToolApproval(
            f"approval-{i}", invocation.invocation_sha256, "operator-test", now - 1, now + 10_000_000_000))
        executor.execute(invocation, environment.binding)
    control = MediatedToolControlAuthority(executor, environment.binding)
    original = executor.terminal_receipt
    if bad == "authority":
        authority = executor.validate_invocation_authority
        def validate(invocation, binding):
            if invocation.invocation_id == invocations[0].invocation_id:
                raise ValueError("Changed authority")
            return authority(invocation, binding)
        monkeypatch.setattr(executor, "validate_invocation_authority", validate)
    else:
        def receipt(invocation_id):
            if invocation_id == invocations[0].invocation_id:
                if bad == "malformed":
                    raise ValueError("Broken saved receipt")
                return None
            return original(invocation_id)
        monkeypatch.setattr(executor, "terminal_receipt", receipt)
    result = control.saved_effect_receipts()
    assert result["incomplete"] is True and result["unverified_entries"] == 1
    assert [row["invocation_id"] for row in result["completed_actions"]] == [invocations[1].invocation_id]
    assert result["completed_actions"][0]["result_artifact_id"] == original(invocations[1].invocation_id).result_artifact.artifact_id
    assert result["instruction_authority"] is result["background_completion_verified"] is False
    reader = result["result_reader"]
    assert reader["tool_id"] == "application.history.read"
    assert reader["refresh"] == {"action": "refresh_execution", "operation_id": result["operation_id"]}
    assert reader["search"] == {"action": "search_execution", "operation_id": result["operation_id"],
                                "selector": "result", "limit": 16}
    assert "returned record_id" in reader["guidance"] and "Existing read access is required" in reader["guidance"]
    assert len(calls) == 2, "Receipt recovery must never rerun an effect"


def test_all_unverified_receipts_remain_explicitly_incomplete(tmp_path, monkeypatch):
    environment = _environment(tmp_path)
    executor = _executor(environment, _fixture_registry(lambda context, args: args, effect="workspace_write"))
    invocation = environment.invocation("only-saved", tool_id="fixture.operation", arguments={"value": 1})
    now = time.time_ns()
    executor.approve(invocation, environment.binding, MediatedToolApproval(
        "only-approval", invocation.invocation_sha256, "operator-test", now - 1, now + 10_000_000_000))
    executor.execute(invocation, environment.binding)
    monkeypatch.setattr(executor, "terminal_receipt", lambda invocation_id: None)
    result = MediatedToolControlAuthority(executor, environment.binding).saved_effect_receipts()
    assert result["completed_actions"] == [] and result["unverified_entries"] == 1 and result["incomplete"]


@pytest.mark.parametrize('outcome', ['failed', 'interrupted'])
def test_prepared_effect_without_success_is_reported_as_unconfirmed(tmp_path, outcome):
    class Interrupted(BaseException):
        pass

    environment = _environment(tmp_path)
    calls = []
    def handler(_context, args):
        calls.append(args)
        if outcome == 'interrupted':
            raise Interrupted()
        raise RuntimeError('fixture failure after a possible effect')
    executor = _executor(environment, _fixture_registry(handler, effect='workspace_write'))
    invocation = environment.invocation('unconfirmed', tool_id='fixture.operation', arguments={'value': 1})
    now = time.time_ns()
    executor.approve(invocation, environment.binding, MediatedToolApproval(
        'unconfirmed-approval', invocation.invocation_sha256, 'operator-test', now - 1, now + 10_000_000_000))
    with pytest.raises(Interrupted if outcome == 'interrupted' else MediatedToolExecutionError):
        executor.execute(invocation, environment.binding)
    result = MediatedToolControlAuthority(executor, environment.binding).saved_effect_receipts()
    assert result['completed_actions'] == [] and result['incomplete'] is True
    assert result['unconfirmed_effectful_entries'] == 1
    assert 'partial or unknown' in result['unconfirmed_note']
    assert len(json.dumps(result).encode('utf-8')) < 16384 and 'fixture failure' not in json.dumps(result)
    assert len(calls) == 1, 'reading saved work must never rerun an effect'


def test_failed_read_only_action_is_not_reported_as_an_effect(tmp_path):
    environment = _environment(tmp_path)
    def handler(_context, _args):
        raise RuntimeError('read failed')
    executor = _executor(environment, _fixture_registry(handler, effect='read_only'))
    invocation = environment.invocation('failed-read', tool_id='fixture.operation', arguments={'value': 1})
    with pytest.raises(MediatedToolExecutionError):
        executor.execute(invocation, environment.binding)
    assert MediatedToolControlAuthority(executor, environment.binding).saved_effect_receipts() is None


def test_unconfirmed_action_with_invalid_authority_is_not_trusted(tmp_path, monkeypatch):
    environment = _environment(tmp_path)
    def handler(_context, _args):
        raise RuntimeError('fixture failed')
    executor = _executor(environment, _fixture_registry(handler, effect='workspace_write'))
    invocation = environment.invocation('untrusted', tool_id='fixture.operation', arguments={'value': 1})
    now = time.time_ns()
    executor.approve(invocation, environment.binding, MediatedToolApproval(
        'untrusted-approval', invocation.invocation_sha256, 'operator-test', now - 1, now + 10_000_000_000))
    with pytest.raises(MediatedToolExecutionError):
        executor.execute(invocation, environment.binding)
    def reject(*_args):
        raise ValueError('authority differs')
    monkeypatch.setattr(executor, 'validate_invocation_authority', reject)
    result = MediatedToolControlAuthority(executor, environment.binding).saved_effect_receipts()
    assert result['unverified_entries'] == 1 and result['incomplete'] is True
    assert 'unconfirmed_effectful_entries' not in result


def test_unconfirmed_preparation_with_mismatched_hash_is_not_trusted(tmp_path, monkeypatch):
    environment = _environment(tmp_path)
    def handler(_context, _args): raise RuntimeError('fixture failed')
    executor = _executor(environment, _fixture_registry(handler, effect='workspace_write'))
    invocation = environment.invocation('bad-preparation', tool_id='fixture.operation', arguments={'value': 1})
    now = time.time_ns()
    executor.approve(invocation, environment.binding, MediatedToolApproval(
        'bad-preparation-approval', invocation.invocation_sha256, 'operator-test', now - 1, now + 10_000_000_000))
    with pytest.raises(MediatedToolExecutionError): executor.execute(invocation, environment.binding)
    control = MediatedToolControlAuthority(executor, environment.binding)
    events = control._stream_events()
    altered = [SimpleNamespace(correlation_id=event.correlation_id, event_type=event.event_type,
                              payload={**event.payload, 'invocation_sha256': '0' * 64})
               if event.event_type == 'mediated_tool.prepared' else event for event in events]
    monkeypatch.setattr(control, '_stream_events', lambda: altered)
    result = control.saved_effect_receipts()
    assert result['unverified_entries'] == 1 and result['incomplete'] is True
    assert 'unconfirmed_effectful_entries' not in result


def test_completed_and_unconfirmed_effects_are_both_preserved_without_replay(tmp_path):
    environment = _environment(tmp_path)
    calls = []
    def handler(_context, args):
        calls.append(args['value'])
        if args['value'] == 2: raise RuntimeError('possible partial effect')
        return args
    executor = _executor(environment, _fixture_registry(handler, effect='workspace_write'))
    invocations = [environment.invocation(f'mixed-{i}', tool_id='fixture.operation', arguments={'value': i}) for i in (1, 2)]
    for i, invocation in enumerate(invocations):
        now = time.time_ns()
        executor.approve(invocation, environment.binding, MediatedToolApproval(
            f'mixed-approval-{i}', invocation.invocation_sha256, 'operator-test', now - 1, now + 10_000_000_000))
        if i == 0:
            executor.execute(invocation, environment.binding)
        else:
            with pytest.raises(MediatedToolExecutionError): executor.execute(invocation, environment.binding)
    result = MediatedToolControlAuthority(executor, environment.binding).saved_effect_receipts()
    assert [row['invocation_id'] for row in result['completed_actions']] == ['mixed-1']
    assert result['unconfirmed_effectful_entries'] == 1 and result['incomplete'] is True
    assert calls == [1, 2]


@pytest.mark.parametrize('arguments,expected', [
    ({'payload_json': '{"operation_id":"legacy-operation"}'}, {'operation_id': 'legacy-operation'}),
    ({'operation_id': 'outer-operation', 'payload': {'workflow_id': 'inner-workflow'}},
     {'operation_id': 'outer-operation', 'workflow_id': 'inner-workflow'}),
    ({'operation_id': 'outer-operation', 'payload': {'operation_id': 'inner-operation'}},
     {'operation_id': 'inner-operation'}),
])
def test_saved_identity_selectors_cover_legacy_and_structured_envelopes(tmp_path, arguments, expected):
    environment = _environment(tmp_path)
    registry = MediatedToolRegistry()
    registry.register(MediatedToolDefinition(
        tool_id='fixture.operation', version='1.0.0', description='Test a verified envelope.',
        category='fixture', effect='workspace_write', required_authorities=('repository.read', 'tool.invoke'),
        required_skill_ids=('repository.tool-inspect',),
        argument_schema={'type': 'object', 'additionalProperties': False,
                         'properties': {'payload_json': {'type': 'string'},
                                        'payload': {'type': 'object', 'additionalProperties': True, 'maxProperties': 64,
                                                    'properties': {}, 'required': []},
                                        'operation_id': {'type': 'string'}}, 'required': []},
        approval_required=True, max_result_bytes=4096), lambda _context, _args: {'saved': True})
    registry.seal()
    executor = _executor(environment, registry)
    invocation = environment.invocation('selector-envelope', tool_id='fixture.operation', arguments=arguments)
    now = time.time_ns()
    executor.approve(invocation, environment.binding, MediatedToolApproval(
        'selector-approval', invocation.invocation_sha256, 'operator-test', now - 1, now + 10_000_000_000))
    executor.execute(invocation, environment.binding)
    result = MediatedToolControlAuthority(executor, environment.binding).saved_effect_receipts()
    assert result['completed_actions'][0]['service_ids'] == expected
    assert result['instruction_authority'] is False
