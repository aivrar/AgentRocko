"""Actual model/tool chat creates a sealed candidate under a user task grant."""
from dataclasses import replace
import json
import sys
from pathlib import Path

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.resource_contracts import ResourceVector
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


@pytest.mark.parametrize('execute_checks', [False, pytest.param(True,
    marks=pytest.mark.skipif(sys.platform != 'linux', reason='behavioral qualification requires Linux bubblewrap'))])
def test_user_authorized_chat_prepares_real_candidate_without_operator_approval(tmp_path, execute_checks):
    changes = [
        {'path': 'src/agent_rocko/task_grant_fixture.py', 'action': 'add', 'after_content': 'VALUE = 38\n'},
        {'path': 'src/agent_rocko/self_build_tests/test_task_grant_fixture.py', 'action': 'add',
         'after_content': 'import unittest\nclass Check(unittest.TestCase):\n'
             '    def test_value(self):\n'
             '        from agent_rocko.task_grant_fixture import VALUE\n'
             '        self.assertEqual(VALUE, 38)\n'},
    ]
    observed = []

    class Worker(_ToolExecutor):
        def execute(self, request, **kwargs):
            if not self.requests:
                self.responses.append(('', (ModelToolCall('grant-discover', 'tool_schema',
                    {'tool_id': 'application.self_build.manage.effects'}),)))
                return super().execute(request, **kwargs)
            step = len(self.requests) - 1
            if step:
                tool = json.loads(next(message.content for message in reversed(request.messages)
                    if message.role == 'tool'))
                assert tool['status'] == 'succeeded', tool
                actual = tool['result']['result']
                observed.append(actual)
            if step == 0:
                payload = {'action': 'assess', 'assessment_id': 'grant-chat-assessment',
                    'capability_id': 'fixture.task-grant', 'requirement_ids': ['fixture.tested-value']}
            elif step == 1:
                payload = {'action': 'propose', 'operation_id': 'grant-chat-candidate',
                    'proposer_capsule_id': 'rocko', 'gap_assessment_sha256': actual['assessment_sha256'],
                    'changes': changes}
            elif step == 2:
                payload = {'action': 'prepare', 'proposal': actual['proposal'],
                    'expected_request_sha256': actual['request_sha256'], 'approval_id': 'grant-chat-prepare'}
            elif step == 3 and execute_checks:
                payload = {'action': 'qualify', 'candidate_id': actual['candidate_id']}
            else:
                assert step == 3 + int(execute_checks)
                assert (actual['qualification_outcome']['accepted'] is True if execute_checks
                        else actual['source_repository_unchanged'] is True)
                self.responses.append(('Candidate saved; independent review remains pending.', ()))
                return super().execute(request, **kwargs)
            self.responses.append(('', (ModelToolCall('grant-chat-' + str(step),
                'application_self_build_manage_effects', {'payload': (payload)}),)))
            return super().execute(request, **kwargs)

    worker = Worker(())
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, worker)
    # This integration case seals the actual source tree. Use the production
    # lease duration, not the shared unit fixture's one-minute fake-model lease.
    fabric.harness.runtime.resource_governor.lease_duration_ns = 60 * 60 * 1_000_000_000
    # Charge the real fixed evaluator's memory to H2, alongside the borrowed
    # test model slot, using the same resource shape as the production fixture.
    if execute_checks:
        fabric.self_build.qualification_resources = ResourceVector(100, 256 * 1024 * 1024, 1, 0, 0, {})
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    # This fixture indexes the whole checkout, including tests and docs absent from the installation.
    graph = fabric.implementation_graph
    graph.policy = replace(graph.policy, max_refresh_seconds=600)
    fabric.reconcile_capabilities(services)
    request = {'action': 'send', 'capsule_id': 'rocko', 'request_id': 'task-grant-chat',
        'prompt': 'Create an isolated tested candidate for VALUE=38.', 'stream': False,
        'isolated_builds': {'max_candidates': 1}}
    response = services.invoke('orchestrators.chat', ApplicationServiceContext('grant-chat-api',
        ApplicationPrincipal.internal('user', ('orchestrators:chat',))), request)
    assert response.ok, json.dumps({'response': response.as_dict(),
        'visible_tools': [[tool.name for tool in r.tools] for r in worker.requests]}, indent=2)
    assert response.result['status'] == 'completed', response.as_dict()
    assert len(worker.requests) == 5 + int(execute_checks) and len(observed) == 3 + int(execute_checks)
    candidate_id = observed[-1]['candidate_id']
    journal = fabric.self_build.candidate(candidate_id)
    assert (journal['qualification_outcome']['accepted'] is True if execute_checks
            else journal['qualification_outcome'] is None)
    sealed = fabric.self_build.assembler.load_candidate(candidate_id)
    for change in changes:
        assert not (fabric.source_root / change['path']).exists()
        assert (Path(sealed.immutable_path) / change['path']).read_text() == change['after_content']
    operation_id, _, _ = fabric._chat_tool_operation_ids('rocko', request['request_id'])
    events = fabric.event_store.read_stream(fabric._operation_authority(operation_id).stream_id)
    approvals = [e for e in events if e.event_type == 'mediated_tool.approved']
    assert len(approvals) == 3 + int(execute_checks)
    grant = fabric.task_build_authority._records(fabric._chat_capsule('rocko'), request['request_id'])[0]
    assert all(e.payload['approval']['task_grant']['event_hash'] == grant.event_hash for e in approvals)
    # Source156 (P135O finding a): the candidate's approval names the grant, not the capsule that wrote the change.
    approval = journal['approval']
    assert approval['approved_by'] == 'task-grant/' + grant.event_id
    assert approval['task_grant'] == {'stream_id': grant.stream_id, 'event_id': grant.event_id, 'event_hash': grant.event_hash}
    assert approval['authored_by'].startswith('capsule/') and approval['authored_by'] != approval['approved_by']
    before = len(events)
    replay = services.invoke('orchestrators.chat', ApplicationServiceContext('grant-chat-replay',
        ApplicationPrincipal.internal('user', ('orchestrators:chat',))), request)
    assert replay.ok and replay.result['replayed'] is True
    assert len(worker.requests) == 5 + int(execute_checks)
    assert len(fabric.event_store.read_stream(fabric._operation_authority(operation_id).stream_id)) == before
    assert broker.snapshot()['active_count'] == 0
    canonical = fabric.event_store.read_correlation(session_stream_id(fabric._chat_capsule('rocko').session), request['request_id'])
    assert not any(e.event_type == 'model.execution.paused' for e in canonical)
