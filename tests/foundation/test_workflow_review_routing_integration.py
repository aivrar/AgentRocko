"""Workflow review contracts agree across projection, execution and receipts."""

from collections import Counter
from copy import deepcopy
from dataclasses import replace

import pytest

from agent_rocko.harness_event_store import operation_stream_id
from agent_rocko.harness_routing import HarnessRoutingError
from agent_rocko.orchestration_review import REVIEW_OUTPUT_INSTRUCTIONS
from agent_rocko.reviewer_contract import REVIEWER_OUTPUT_INSTRUCTIONS
from .test_orchestration_workflow import _Scenario


WORKFLOW_SKILL = 'evidence.review.workflow'


@pytest.mark.parametrize('mode', ['repair', 'approved'])
def test_workflow_review_contract_matches_projection_execution_and_receipts(tmp_path, monkeypatch, mode):
    scenario = _Scenario(tmp_path, mode=mode)
    fabric = scenario.fabric
    runtime = fabric.harness.runtime
    originals = deepcopy(scenario.workloads)
    by_id = {spec['workload_id']: spec for spec in originals}
    capsules = {item.capsule_id: item for item in fabric.agent_graph.snapshot().capsules}
    bindings, reserves, projections, executions = [], [], [], []
    bind = fabric._recursive_routing_binding
    reserve = fabric._recursive_tool_input_bytes
    project = runtime.recursive_resource_request
    execute = runtime.execute_borrowed_role

    def check_selector(role, kwargs):
        expected = 'orchestration.v2' if role == 'reviewer' else None
        assert kwargs.get('review_contract') == expected

    def observe_binding(capsule, routing_phase, role, **kwargs):
        check_selector(role, kwargs)
        result = bind(capsule, routing_phase, role, **kwargs)
        legacy = runtime.routing_policy.bind(
            routing_phase, result.route,
            core_system_prompt=runtime.system_prompt + '\n\n' + fabric._capsule_system_context(capsule),
        )
        expected_skills = tuple(
            runtime.routing_policy.skill_map[WORKFLOW_SKILL]
            if role == 'reviewer' and skill.skill_id == 'evidence.review' else skill
            for skill in legacy.selected_skills
        )
        assert result.selected_skills == expected_skills
        assert result.phase == routing_phase
        bindings.append((capsule.capsule_id, result.as_dict()))
        return result

    def observe_reserve(capsule, routing_phase, role, provider, **kwargs):
        check_selector(role, kwargs)
        result = reserve(capsule, routing_phase, role, provider, **kwargs)
        reserves.append((capsule.capsule_id, role, kwargs.get('review_contract')))
        return result

    def observe_projection(**kwargs):
        check_selector(kwargs['role'], kwargs)
        assert kwargs['routing_phase'] == by_id[kwargs['workload_id']]['routing_phase']
        result = project(**kwargs)
        projections.append((kwargs['operation_id'], kwargs['workload_id'], kwargs['role'],
                            kwargs.get('review_contract')))
        return result

    def observe_execution(session, **kwargs):
        check_selector(kwargs['role'], kwargs)
        assert kwargs['routing_phase'] == by_id[kwargs['workload_id']]['routing_phase']
        result = execute(session, **kwargs)
        executions.append((kwargs['operation_id'], kwargs['workload_id'], kwargs['role'],
                           kwargs.get('review_contract')))
        return result

    monkeypatch.setattr(fabric, '_recursive_routing_binding', observe_binding)
    monkeypatch.setattr(fabric, '_recursive_tool_input_bytes', observe_reserve)
    monkeypatch.setattr(runtime, 'recursive_resource_request', observe_projection)
    monkeypatch.setattr(runtime, 'execute_borrowed_role', observe_execution)
    scenario.create()
    result = scenario.run()
    assert result['status'] == 'accepted'
    assert len(result['rounds']) == (2 if mode == 'repair' else 1)
    scenario.assert_persisted(result)
    assert scenario.workloads == originals
    assert scenario.counts() == Counter(
        {'wa': 2, 'wb': 1, 'ra': 2, 'rb': 1} if mode == 'repair'
        else {'wa': 1, 'wb': 1, 'ra': 1, 'rb': 1}
    )
    assert projections and executions and reserves and bindings
    assert Counter(projections) == Counter(executions)
    assert Counter(reserves) == Counter(
        (by_id[workload_id]['capsule_id'], role, selector)
        for _, workload_id, role, selector in projections
    )

    for adapter, role in ((scenario.worker, 'worker'), (scenario.reviewer, 'reviewer')):
        assert adapter.requests
        for request in adapter.requests:
            system = '\n\n'.join(message.content for message in request.messages
                                   if message.role == 'system')
            if role == 'reviewer':
                assert REVIEW_OUTPUT_INSTRUCTIONS in system
                assert REVIEWER_OUTPUT_INSTRUCTIONS not in system
            else:
                assert REVIEW_OUTPUT_INSTRUCTIONS not in system
                phase = runtime.routing_policy.phase_map['operation.repository-analysis.worker']
                for skill_id in phase.skill_ids:
                    assert runtime.routing_policy.skill_map[skill_id].instructions in system
        for document in adapter.payloads:
            assignment = document['assignment']
            assert assignment == by_id[assignment['workload_id']]
            if role == 'reviewer':
                assert document['original_workloads'] == originals
            else:
                assert 'original_workloads' not in document

    accepted_counts = Counter()
    for row in result['rounds']:
        for capsule_id in {spec['capsule_id'] for spec in originals}:
            events = runtime.store.read_stream(operation_stream_id(
                capsules[capsule_id].session, row['operation_id'],
            ))
            accepted = {event.correlation_id: event for event in events
                        if event.event_type == 'recursive.model.accepted'}
            started = {event.correlation_id: event for event in events
                       if event.event_type == 'recursive.model.started'}
            assert accepted.keys() == started.keys()
            for correlation_id, event in accepted.items():
                payload = event.payload
                workload_id = payload['workload_id']
                assert by_id[workload_id]['capsule_id'] == capsule_id
                assert payload['routing_phase'] == by_id[workload_id]['routing_phase']
                assert started[correlation_id].payload['workload_id'] == workload_id
                assert started[correlation_id].payload['attempt'] == payload['attempt']
                assert event.sequence < started[correlation_id].sequence
                receipt = payload['routing_receipt']
                candidates = [binding for captured_id, binding in bindings
                              if captured_id == capsule_id]
                assert candidates
                # Compare every binding receipt field, including selected skill metadata.
                assert any(all(receipt[key] == value for key, value in binding.items())
                           for binding in candidates)
                accepted_counts[workload_id] += 1
    assert accepted_counts == scenario.counts()


def test_workflow_missing_review_contract_skill_rejects_create_before_writes(tmp_path, monkeypatch):
    scenario = _Scenario(tmp_path)
    runtime = scenario.fabric.harness.runtime
    policy = runtime.routing_policy
    legacy_policy = replace(
        policy,
        roles=tuple(
            replace(role, allowed_skills=tuple(
                skill_id for skill_id in role.allowed_skills if skill_id != WORKFLOW_SKILL
            )) if role.role_id == 'reviewer.independent' else role
            for role in policy.roles
        ),
        skills=tuple(skill for skill in policy.skills if skill.skill_id != WORKFLOW_SKILL),
    )
    monkeypatch.setattr(runtime, 'routing_policy', legacy_policy)
    scenario.controller._journal(scenario.workflow_id)
    before = {path: path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()}
    writes = []
    append = runtime.store.append_command

    def observe_append(*args, **kwargs):
        writes.append((args, kwargs))
        return append(*args, **kwargs)

    monkeypatch.setattr(runtime.store, 'append_command', observe_append)
    with pytest.raises(HarnessRoutingError, match='evidence.review.workflow'):
        scenario.create()
    assert writes == []
    assert {path: path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()} == before
    assert scenario.worker.requests == []
    assert scenario.reviewer.requests == []
    assert scenario.counts() == Counter()
