"""Provider recovery consumes real mediated read receipts, not invented shapes."""
from types import SimpleNamespace

import pytest

from agent_rocko.model_provider import ModelProviderError
from agent_rocko.mediated_tool_contracts import MediatedToolExecutionError
from agent_rocko.provider_failure_receipts import capture_provider_failure
from agent_rocko.workflow_failure_recovery import WorkflowFailureRecovery
from .test_mediated_tool_execution import _environment, _executor, _fixture_registry


def _safe_failure(monkeypatch, environment, registry, invocation, events):
    failure = SimpleNamespace(event_type='recursive.model.failed', payload={
        'host_tools_only':True,'exchange_host_only':True,'provider_failure':capture_provider_failure(ModelProviderError('transport_error','Stopped'))})
    capsule = SimpleNamespace(capsule_id='fixture',session=environment.graph.session)
    fabric = SimpleNamespace(agent_graph=SimpleNamespace(snapshot=lambda:SimpleNamespace(capsules=[capsule])),
        event_store=SimpleNamespace(read_correlation=lambda *args:[failure]),
        _recursive_routing_binding=lambda *args,**kwargs:environment.binding,
        _recursive_tool_manifest=lambda *args:(registry,{}))
    recovery = WorkflowFailureRecovery(SimpleNamespace(fabric=fabric))
    monkeypatch.setattr(recovery,'inspection_route',lambda *args,**kwargs:environment.binding.route)
    spec = {'workload_id':invocation.workload_id,'capsule_id':'fixture','role':'worker',
            'routing_phase':'operation.repository-tool.worker'}
    entry = {'operation_id':invocation.operation_id,'context':{'workflow_id':'fixture-workflow'}}
    return recovery._safe_failure(entry,spec,{'attempt':1},events)


@pytest.mark.parametrize('terminal', ['succeeded', 'failed', 'missing', 'wrong_hash', 'wrong_attempt'])
def test_safe_recovery_requires_matching_terminal_read_receipt(tmp_path, monkeypatch, terminal):
    environment = _environment(tmp_path)
    calls = []
    def handler(_context, arguments):
        calls.append(arguments['value'])
        if terminal == 'failed':
            raise ValueError('A settled read failure')
        return arguments
    registry = _fixture_registry(handler)
    executor = _executor(environment, registry)
    invocation = environment.invocation('read-before-failure', tool_id='fixture.operation', arguments={'value':1})
    if terminal == 'failed':
        with pytest.raises(MediatedToolExecutionError):
            executor.execute(invocation, environment.binding)
    else:
        executor.execute(invocation, environment.binding)
    events = list(environment.event_store.read_stream(environment.graph.stream_id))
    prepared = next(e for e in events if e.event_type=='mediated_tool.prepared')
    settled = next(e for e in events if e.event_type in {'mediated_tool.succeeded','mediated_tool.failed'})
    assert 'invocation' not in settled.payload  # Actual production receipt contract.
    if terminal == 'missing':
        events.remove(settled)
    elif terminal in {'wrong_hash','wrong_attempt'}:
        field, value = ('prepared_event_hash','0'*64) if terminal=='wrong_hash' else ('workload_attempt',2)
        events[events.index(settled)] = SimpleNamespace(event_type=settled.event_type,
            event_hash=settled.event_hash, payload={**settled.payload,field:value})
    if terminal in {'succeeded','failed'}:
        assert _safe_failure(monkeypatch,environment,registry,invocation,events)==('retry','transport_error')
    else:
        with pytest.raises(ValueError,match='prior_tool_outcome_uncertain'):
            _safe_failure(monkeypatch,environment,registry,invocation,events)
    assert calls==[1]
    assert prepared.payload['invocation']['invocation_id']==invocation.invocation_id


@pytest.mark.parametrize('effect', ['read_only', 'workspace_write'])
def test_rejected_arguments_settle_without_preparation_or_effect(tmp_path, monkeypatch, effect):
    environment = _environment(tmp_path)
    calls = []
    registry = _fixture_registry(lambda _context, arguments: calls.append(arguments) or arguments, effect=effect)
    invocation = environment.invocation('rejected-before-failure', tool_id='fixture.operation', arguments={'value':99})
    with pytest.raises(MediatedToolExecutionError) as rejected_call:
        _executor(environment, registry).execute(invocation, environment.binding)
    assert rejected_call.value.code=='invalid_arguments'
    events = list(environment.event_store.read_stream(environment.graph.stream_id))
    [rejected] = [e for e in events if e.event_type.startswith('mediated_tool.')]
    assert rejected.event_type=='mediated_tool.failed' and rejected.payload['prepared_event_hash'] is None
    assert _safe_failure(monkeypatch,environment,registry,invocation,events)==('retry','transport_error')
    # Any other unreferenced terminal receipt still cannot prove its effect settled.
    events[events.index(rejected)] = SimpleNamespace(event_type=rejected.event_type,
        event_hash=rejected.event_hash, payload={**rejected.payload,'error_code':'handler_failed'})
    with pytest.raises(ValueError,match='prior_tool_outcome_uncertain'):
        _safe_failure(monkeypatch,environment,registry,invocation,events)
    assert calls==[]
