"""Reviewer provenance must survive restart and reject substituted evidence."""
import copy
import hashlib
import sqlite3

import pytest

from agent_rocko.harness_event_store import (
    HarnessEventSpec, HarnessEventStore, HarnessEventStoreIntegrityError, session_stream_id,
)
from agent_rocko.nested_workflow_evidence import read_lifecycle_evidence
from agent_rocko.nested_workflow import NestedWorkflows
from agent_rocko.orchestration_workflow_plan import evidence_prompt, make_context
from .test_harness_event_store import _session
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_plan import plan, receipt
from .test_orchestration_workflow_runtime import _clear, _stop
from .test_reasoning_workflow import _ReasoningNested


def test_hash_receipt_lookup_is_scoped_and_detects_corruption(tmp_path):
    path = tmp_path / 'events.sqlite3'
    store = HarnessEventStore(path)
    session = _session()
    stream = session_stream_id(session)
    events = store.append_command(command_id='proof', command={'value': 1}, stream_id=stream,
        stream_kind='session', session=session, operation_id=None, correlation_id='proof',
        events=(HarnessEventSpec('proof.first', {'value': 1}), HarnessEventSpec('proof.last', {'value': 2})))
    reopened = HarnessEventStore(path)
    assert reopened.read_event_by_hash(stream, events[1].event_hash) == events[1]
    assert reopened.read_event(stream, events[1].event_id) == events[1]
    assert reopened.read_event_by_hash('session/other', events[1].event_hash) is None
    assert reopened.read_event_by_hash(stream, '0' * 64) is None
    with pytest.raises(ValueError):
        reopened.read_event_by_hash(stream, "' OR 1=1 --")
    with sqlite3.connect(path) as connection:
        connection.execute('UPDATE harness_events SET payload_json=? WHERE event_id=?',
                           ('{"value":99}', events[1].event_id))
    with pytest.raises(HarnessEventStoreIntegrityError):
        reopened.read_event_by_hash(stream, events[1].event_hash)


def test_legacy_output_keeps_exact_prompt_and_citation():
    original = plan()
    context = make_context('legacy', 0, original, {}, [])
    outputs = {'a': receipt('one'), 'b': receipt('two')}
    def reader(ref):
        return ref['ref']
    before = evidence_prompt(original[2], outputs, context, read_artifact=reader)
    outputs['a']['nested_return'] = {'suspension_evidence_sha256': '0' * 64}
    assert evidence_prompt(original[2], outputs, context, read_artifact=reader) == before


def test_real_nested_reviewer_gets_bound_lifecycle_and_exact_tool_receipts(tmp_path, monkeypatch):
    scenario = _ReasoningNested(tmp_path)
    review_inputs = {}
    review_prompts = {}
    reviewer = scenario.reviewer.execute
    def capture(request, **kwargs):
        document = _payload(request)
        review_inputs[document['assignment']['workload_id']] = document
        review_prompts[document['assignment']['workload_id']] = request.messages[-1].content
        return reviewer(request, **kwargs)
    scenario.reviewer.execute = capture
    try:
        scenario.start()
        assert scenario.done()['state'] == 'delivered'
        parent = scenario.controller.read('parent-workflow')
        assert parent['status'] == 'accepted'
        output = parent['outputs']['parent']
        dependency = review_inputs['parent-review']['dependencies'][0]
        evidence = dependency['lifecycle_evidence']
        assert 'Nested handoff review:' in review_prompts['parent-review']
        assert 'instead of querying private child conversations' in review_prompts['parent-review']
        assert 'report that exact limitation' in review_prompts['parent-review']
        assert 'Nested handoff review:' not in review_prompts['child-review']
        assert dependency['output'] == 'NESTED-42'
        assert dependency['artifact_sha256'] == output['nested_return']['evidence']['sha256']
        assert dependency['output_artifact_sha256'] == output['artifact']['sha256']
        assert evidence['instruction_authority'] is False
        assert evidence['binding']['nested_return']['suspension_evidence_sha256'] == evidence['wait']['prepared']['event_hash']
        assert evidence['child_workflow']['completion']['completion']['status'] == 'accepted'
        assert evidence['child_workflow']['outputs']['child-review']['review']['verdict'] == 'approved'
        tools = evidence['first_segment']['tools']
        assert tools['coverage'] == 'complete_ar_mediated_outcome'
        assert [call['tool_id'] for call in tools['calls']] == [
            'tool.catalog_page', 'tool.schema', 'tool.schema', 'tool.schema',
            'application.orchestrators.create', 'application.orchestrators.create',
            'application.orchestrators.create_workflow', 'application.orchestrators.run_workflow']
        assert all(call['status'] == 'succeeded' for call in tools['calls'])
        assert evidence['continuation']['tools']['calls'] == []
        assert evidence['wait']['task_continuation_sha256'] == evidence['continuation']['task_continuation_sha256']
        ref = output['nested_return']['evidence']
        raw = scenario.controller._text_artifact(ref)
        assert hashlib.sha256(raw.encode()).hexdigest() == dependency['artifact_sha256']
        assert read_lifecycle_evidence(output, scenario.controller._text_artifact)[1] == evidence
        from .test_orchestration_workflow_services import _context, _invoke, _ok, _plain
        operation_id = parent['current_operation_id']
        calls_at_hint = scenario.calls.copy()
        operation_page = scenario.fabric.operation_with_output_pages(
            operation_id, principal_id='capsule/rocko')
        hint = operation_page['execution_evidence_reads']
        assert hint['coverage'] == 'tool_call_journal_not_included_in_this_snapshot'
        assert hint['refresh'] == {'capability_id': 'history.read', 'request': {
            'action': 'refresh_execution', 'operation_id': operation_id}}
        assert hint['search']['request']['selector'] == 'result'
        import json
        assert sum(len(json.dumps(page, ensure_ascii=False).encode())
                   for page in operation_page['output_pages'].values()) + len(
                       json.dumps(hint, ensure_ascii=False).encode()) <= 16000
        assert scenario.calls == calls_at_hint
        metadata_only = scenario.fabric.operation_with_output_pages(
            operation_id, principal_id='capsule/parent-reviewer')
        assert 'execution_evidence_reads' not in metadata_only
        payload = {'action': 'output_evidence', 'operation_id': operation_id, 'workload_id': 'parent'}
        calls_before = scenario.calls.copy()
        response = _plain(_ok(_invoke(scenario.registry, 'orchestrators.read', payload)))
        assert response == {
            'schema_version': 1, 'scope': 'parent_published_output',
            'operation_id': operation_id, 'workload_id': 'parent',
            'artifact': ref, 'evidence': evidence,
        }
        # Published evidence grants no access to current child content or controls.
        child_read = _invoke(scenario.registry, 'orchestrators.read',
                             {'action': 'workflow', 'workflow_id': 'child-workflow'})
        assert child_read.status == 403
        child_before = scenario.controller.read('child-workflow')
        for control in ('pause', 'resume', 'cancel'):
            denied_control = _invoke(scenario.registry, 'orchestrators.manage', {
                'action': 'control_workflow', 'workflow_id': 'child-workflow',
                'control': control, 'command_id': 'denied-evidence-' + control,
            })
            assert denied_control.status == 403
        assert scenario.controller.read('child-workflow') == child_before
        original_read = scenario.fabric.artifact_store.read
        def no_published_content(artifact):
            # Canonical H1 events can themselves use artifact-backed payloads.
            # They remain necessary to establish the owning capsule and grants.
            assert artifact.sha256 not in {ref['sha256'], output['artifact']['sha256']}
            return original_read(artifact)
        with monkeypatch.context() as patch:
            patch.setattr(scenario.fabric.artifact_store, 'read', no_published_content)
            denied = _invoke(scenario.registry, 'orchestrators.read', payload,
                             _context(principal='capsule/parent-reviewer'))
            assert denied.status == 403
        assert scenario.calls == calls_before
        # Missing legacy evidence is explicit and never substituted with live state.
        original_outputs = scenario.fabric._outputs_from_events
        def modified_outputs(events, change):
            values = copy.deepcopy(original_outputs(events))
            change(values['parent'])
            return values
        with monkeypatch.context() as patch:
            patch.setattr(scenario.fabric, '_outputs_from_events', lambda events:
                          modified_outputs(events, lambda item: item.pop('nested_return')))
            patch.setattr(scenario.fabric.artifact_store, 'read', no_published_content)
            legacy = _ok(_invoke(scenario.registry, 'orchestrators.read', payload))
            assert legacy['evidence'] is legacy['artifact'] is None
        for change in (
            lambda item: item.update(attempt=item['attempt'] + 1),
            lambda item: item['nested_return']['evidence'].update(size_bytes=1024*1024),
        ):
            with monkeypatch.context() as patch:
                patch.setattr(scenario.fabric, '_outputs_from_events', lambda events:
                              modified_outputs(events, change))
                invalid = _invoke(scenario.registry, 'orchestrators.read', payload)
                assert invalid.status == 400
        with monkeypatch.context() as patch:
            patch.setattr(scenario.fabric.artifact_store, 'read', lambda artifact:
                          raw.replace('"instruction_authority":false', '"instruction_authority":true').encode()
                          if artifact.sha256 == ref['sha256'] else original_read(artifact))
            assert _invoke(scenario.registry, 'orchestrators.read', payload).status == 400
        changed = copy.deepcopy(output)
        changed['attempt'] += 1
        with pytest.raises(ValueError, match='failed verification'):
            read_lifecycle_evidence(changed, scenario.controller._text_artifact)
        with pytest.raises(ValueError, match='failed verification'):
            read_lifecycle_evidence(output, lambda _: raw.replace('"instruction_authority":false', '"instruction_authority":true'))
        malformed = copy.deepcopy(output)
        malformed['nested_return']['evidence']['size_bytes'] = 1024 * 1024
        with pytest.raises(ValueError):
            read_lifecycle_evidence(malformed, lambda _: pytest.fail('Oversized reference must not be read'))
        # Re-reading the saved review uses the same immutable bundle and verdict.
        scenario.controller._observed.clear()
        assert scenario.controller.read('parent-workflow')['status'] == 'accepted'
        assert scenario.calls['continuation'] == scenario.calls['parent-review'] == 1
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)


@pytest.mark.parametrize('legacy', [False, True])
def test_interrupted_output_append_reuses_exact_receipt_before_h3_completion(tmp_path, monkeypatch, legacy):
    scenario = _ReasoningNested(tmp_path)
    original_append = scenario.fabric.event_store.append_command
    if legacy:
        def append_legacy(**kwargs):
            if kwargs['command_id'].startswith('nested-return-'):
                command = copy.deepcopy(kwargs['command'])
                command['nested_return'].pop('evidence', None)
                kwargs = {**kwargs, 'command': command,
                          'events': (HarnessEventSpec('orchestrator.workload.output_recorded', command),)}
            return original_append(**kwargs)
        monkeypatch.setattr(scenario.fabric.event_store, 'append_command', append_legacy)
    resolve = scenario.runtime.nested.resolve_wait
    checked = []
    def resolve_twice(operation_id, workload):
        result = resolve(operation_id, workload)
        if result is None or result.status != 'succeeded':
            return result
        authority = scenario.fabric._operation_authority(operation_id)
        rows = scenario.fabric.event_store.read_correlation(authority.stream_id, workload.workload_id)
        saved, = [e for e in rows if e.event_type == 'orchestrator.workload.output_recorded']
        assert ('evidence' not in saved.payload['nested_return']) == legacy
        assert next(w for w in authority.snapshot().workloads if w.workload_id == workload.workload_id).state == 'waiting_children'
        calls = scenario.calls.copy()
        # Fresh helper, same durable state: simulate re-entry after the H1 append
        # and before H3 has recorded completion. No evidence or model regeneration.
        with monkeypatch.context() as patch:
            patch.setattr('agent_rocko.nested_workflow_evidence.build_lifecycle_evidence',
                          lambda *args: pytest.fail('Persisted return must not be rebuilt'))
            assert NestedWorkflows(scenario.runtime).resolve_wait(operation_id, workload) == result
        assert scenario.fabric.event_store.read_correlation(authority.stream_id, workload.workload_id) == rows
        assert scenario.calls == calls
        checked.append(saved.event_hash)
        return result
    scenario.runtime.nested.resolve_wait = resolve_twice
    try:
        scenario.start()
        assert scenario.done()['state'] == 'delivered'
        assert scenario.controller.read('parent-workflow')['status'] == 'accepted'
        assert len(checked) == 1
        assert scenario.calls['parent'] == scenario.calls['continuation'] == scenario.calls['parent-review'] == 1
        assert scenario.steps == 6
    finally:
        _stop(scenario.runtime)
    _clear(scenario.broker)
