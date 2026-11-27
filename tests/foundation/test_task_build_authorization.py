"""Task authority remains user-owned, bounded, and independent of model text."""
from dataclasses import replace
import hashlib
import json
import time
from types import MappingProxyType, SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.mediated_tool_contracts import MediatedToolApproval, MediatedToolGrantRefused, MediatedToolPermissionDenied
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.task_build_authorization import TaskBuildAuthorization, validate_build_options
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_runtime import _clear
from .test_production_behavioral_gate import authority as production_authority
from .test_orchestrator_fabric import _create_route_bound_capsule
from .test_workflow_task_requirements import create_from_user


@pytest.fixture
def task(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    authority = TaskBuildAuthorization(runtime)
    return scenario, runtime, authority


def _grant(task, *, maximum=1, request='requirements-user', prompt='Build a tested isolated candidate.'):
    scenario, _, authority = task
    return authority.grant(ApplicationPrincipal.internal('user', ('orchestrators:chat',)),
        capsule_id='rocko', request_id=request, prompt=prompt, options={'max_candidates': maximum})


def _invocation(scenario, document, payload):
    operation_id = scenario.controller.read(scenario.workflow_id)['current_operation_id']
    snapshot = scenario.fabric._operation_authority(operation_id).snapshot()
    workload = next(w for w in snapshot.workloads if w.workload_id == document['assignment']['workload_id'])
    encoded = json.dumps(payload, sort_keys=True)
    return SimpleNamespace(operation_id=operation_id, workload_id=workload.workload_id,
        workload_attempt=workload.attempt, lease_id=workload.lease_id,
        fencing_token=workload.fencing_token, tool_id='application.self_build.manage.effects',
        invocation_id='grant-check-' + hashlib.sha256(encoded.encode()).hexdigest(),
        invocation_sha256=hashlib.sha256((operation_id + workload.workload_id + encoded).encode()).hexdigest(),
        arguments={'payload_json': encoded})


def test_grant_is_exact_durable_and_cannot_be_added_to_existing_request(task):
    scenario, runtime, authority = task
    original = _grant(task)
    assert _grant((scenario, runtime, TaskBuildAuthorization(runtime))) == original
    with pytest.raises(MediatedToolPermissionDenied, match='different'):
        _grant(task, maximum=2)
    with pytest.raises(MediatedToolPermissionDenied, match='different'):
        _grant(task, prompt='An unrelated task')
    create_from_user(scenario, runtime, 'Build a tested isolated candidate.')
    # A separate, already accepted request never gets retroactive authority.
    capsule = scenario.fabric._chat_capsule('rocko')
    scenario.fabric.event_store.append_command(command_id='ungranted-chat', command={},
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id='ungranted-chat',
        events=(HarnessEventSpec('chat.user.message', {'content': 'Earlier task'}),))
    with pytest.raises(MediatedToolPermissionDenied, match='existing chat'):
        _grant(task, request='ungranted-chat', prompt='Earlier task')


@pytest.mark.parametrize('principal', [
    ApplicationPrincipal.internal('capsule/rocko', ('orchestrators:chat',)),
    ApplicationPrincipal.internal('system', ('orchestrators:chat',)),
    ApplicationPrincipal('user', 'http', ('orchestrators:chat',), True, True),
    ApplicationPrincipal('user', 'http', ('orchestrators:chat',), False, False),
])
def test_models_remote_and_unauthenticated_requests_cannot_grant(task, principal):
    scenario, _, authority = task
    with pytest.raises(MediatedToolPermissionDenied, match='explicit local user'):
        authority.grant(principal, capsule_id='rocko', request_id='denied', prompt='Build',
            options={'max_candidates': 1})
    assert authority._records(scenario.fabric._chat_capsule('rocko'), 'denied') == ()


@pytest.mark.parametrize('options', [None, {}, {'max_candidates': True}, {'max_candidates': -1},
    {'max_candidates': 9}, {'max_candidates': 1.0}, {'max_candidates': 1, 'promotion': True}])
def test_task_options_have_a_finite_strict_candidate_bound(options):
    with pytest.raises(ValueError):
        validate_build_options(options)


@pytest.mark.parametrize('field', ['review_candidate_ids', 'qualify_candidate_ids'])
@pytest.mark.parametrize('ids', ['candidate-one', [None], ['a', 'a'], ['a b'], ['a' * 193],
                                [str(i) for i in range(9)]])
def test_saved_review_ids_have_closed_finite_bounds(ids, field):
    with pytest.raises(ValueError, match=field):
        validate_build_options({'max_candidates': 1, field: ids})


@pytest.mark.parametrize('origin_kind', ['chat', 'manual'])
def test_saved_candidate_checks_require_exact_explicit_permission_and_allow_no_new_builds(task, monkeypatch, origin_kind):
    scenario, runtime, authority = task
    journal = {'candidate_id': 'saved-candidate', 'request_sha256': 'f' * 64,
               'candidate_qualification': {'delta': {'proposer_id': 'capsule/earlier-author'}}}
    monkeypatch.setattr(scenario.fabric.self_build, 'candidate', lambda _id: journal)
    options = {'max_candidates': 0, 'qualify_candidate_ids': ['saved-candidate']}
    principal = ApplicationPrincipal.internal('user', ('orchestrators:chat', 'orchestrators:manage'))
    if origin_kind == 'chat':
        kwargs = dict(capsule_id='rocko', request_id='requirements-user', prompt='Check saved work.', options=options)
        first = authority.grant(principal, **kwargs)
        assert TaskBuildAuthorization(runtime).grant(principal, **kwargs) == first
        suffix = authority.context_suffix(scenario.fabric._chat_capsule('rocko'), 'requirements-user')
        assert 'Zero new candidates' in suffix and 'including reasoning and tool-call JSON' in suffix
        assert 'operation.repository-self-build.worker' in suffix
        assert 'capsule_kind=sub_orchestrator' in suffix
        assert 'can_create_children=false' in suffix and 'max_descendant_depth=0' in suffix
        assert 'operation.repository-author.worker' not in suffix
        create_from_user(scenario, runtime, 'Check saved work.')
        with pytest.raises(MediatedToolPermissionDenied, match='different isolated-build authority'):
            authority.grant(principal, **{**kwargs, 'options': {**options, 'qualify_candidate_ids': ['different']}})
    else:
        from .test_manual_workflow_builds import create_manual
        create_manual(scenario, runtime)
        first = authority.grant_workflow(principal, workflow_id=scenario.workflow_id, options=options)
        assert TaskBuildAuthorization(runtime).grant_workflow(principal, workflow_id=scenario.workflow_id, options=options) == first
        status = authority.workflow_status(scenario.workflow_id)
        assert status['max_candidates'] == 0 and status['qualify_candidate_ids'] == ['saved-candidate']
    original_worker = scenario.worker.reply
    checked = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            for action in ('qualify', 'baseline'):
                invocation = _invocation(scenario, document, {'action': action, 'candidate_id': 'saved-candidate'})
                approval = authority.authorize(invocation)
                assert approval and TaskBuildAuthorization(runtime).authorize(invocation, previous=approval) == approval
                with pytest.raises(MediatedToolGrantRefused, match='outside this task'):  # B2: a refused call.
                    authority.authorize(_invocation(scenario, document, {'action': action, 'candidate_id': 'unlisted'}))
                with monkeypatch.context() as expired:
                    expired.setattr('agent_rocko.task_build_authorization.time', SimpleNamespace(time_ns=lambda: approval.expires_at_ns))
                    with pytest.raises(MediatedToolPermissionDenied, match='grant expired'):
                        authority.authorize(invocation, previous=approval)
                checked.append(action)
            with pytest.raises(MediatedToolPermissionDenied, match='outside this task'):
                authority.authorize(_invocation(scenario, document, {'action': 'review', 'candidate_id': 'saved-candidate'}))
            for action in ('assess', 'propose', 'prepare', 'prepare_saved'):
                with pytest.raises(MediatedToolPermissionDenied, match='no new candidates'):
                    authority.authorize(_invocation(scenario, document, {'action': action}))
        return original_worker(document)

    scenario.worker.reply = worker
    assert scenario.run()['status'] == 'accepted'
    assert checked == ['qualify', 'baseline']
    _clear(scenario.broker)


@pytest.mark.parametrize('origin_kind', ['chat', 'manual'])
def test_explicit_saved_review_permission_is_exact_and_cannot_authorize_builds(task, monkeypatch, origin_kind):
    scenario, runtime, authority = task
    journal = {'candidate_id': 'saved-candidate', 'request_sha256': 'f' * 64,
               'candidate_qualification': {'delta': {'proposer_id': 'capsule/earlier-author'}}}
    monkeypatch.setattr(scenario.fabric.self_build, 'candidate', lambda _id: journal)
    options = {'max_candidates': 1, 'review_candidate_ids': ['saved-candidate']}
    if origin_kind == 'chat':
        grant_args = dict(capsule_id='rocko', request_id='requirements-user', prompt='Review saved work.', options=options)
        principal = ApplicationPrincipal.internal('user', ('orchestrators:chat',))
        first = authority.grant(principal, **grant_args)
        assert TaskBuildAuthorization(runtime).grant(principal, **grant_args) == first
        context = authority.context_suffix(scenario.fabric._chat_capsule('rocko'), 'requirements-user')
        assert 'final response must be exactly' in context and 'do not add a prose summary' in context
        create_from_user(scenario, runtime, 'Review saved work.')
        with pytest.raises(MediatedToolPermissionDenied, match='different isolated-build authority'):
            authority.grant(principal, **{**grant_args, 'options': {**options, 'review_candidate_ids': ['different']}})
    else:
        from .test_manual_workflow_builds import create_manual
        create_manual(scenario, runtime)
        principal = ApplicationPrincipal.internal('user', ('orchestrators:manage',))
        first = authority.grant_workflow(principal, workflow_id=scenario.workflow_id, options=options)
        assert TaskBuildAuthorization(runtime).grant_workflow(principal,
            workflow_id=scenario.workflow_id, options=options) == first
        assert authority.workflow_status(scenario.workflow_id)['review_candidate_ids'] == ['saved-candidate']
    original_worker, original_reviewer = scenario.worker.reply, scenario.reviewer.reply
    checked = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            for action in ('qualify', 'baseline'):
                with pytest.raises(MediatedToolPermissionDenied, match='outside this task'):
                    authority.authorize(_invocation(scenario, document, {'action': action, 'candidate_id': 'saved-candidate'}))
            with pytest.raises(MediatedToolPermissionDenied, match='independent reviewer'):
                authority.authorize(_invocation(scenario, document, {'action': 'review', 'candidate_id': 'saved-candidate'}))
        return original_worker(document)

    def reviewer(document):
        if document['assignment']['workload_id'] == 'ra':
            invocation = _invocation(scenario, document, {'action': 'review', 'candidate_id': 'saved-candidate'})
            approval = authority.authorize(invocation)
            assert approval is not None
            assert TaskBuildAuthorization(runtime).authorize(invocation, previous=approval) == approval
            with pytest.raises(MediatedToolPermissionDenied, match='outside this task'):
                authority.authorize(_invocation(scenario, document, {'action': 'review', 'candidate_id': 'unlisted'}))
            caller = authority._task(invocation)[3]
            journal['candidate_qualification']['delta']['proposer_id'] = 'capsule/' + caller
            with pytest.raises(MediatedToolPermissionDenied, match='independent reviewer'):
                authority.authorize(invocation)
            journal['candidate_qualification']['delta']['proposer_id'] = 'capsule/earlier-author'
            with monkeypatch.context() as expired:
                expired.setattr('agent_rocko.task_build_authorization.time', SimpleNamespace(time_ns=lambda: approval.expires_at_ns))
                with pytest.raises(MediatedToolPermissionDenied, match='grant expired'):
                    authority.authorize(invocation, previous=approval)
            checked.append(approval)
        return original_reviewer(document)

    scenario.worker.reply, scenario.reviewer.reply = worker, reviewer
    result = scenario.run()
    assert result['status'] == 'accepted', result
    assert len(checked) == 1
    _clear(scenario.broker)


@pytest.mark.parametrize('origin_kind', ['chat', 'manual'])
@pytest.mark.parametrize('structured', [False, True])
def test_owned_workflow_inherits_grant_but_cannot_cross_candidate_or_reviewer_boundaries(
        task, production_authority, monkeypatch, origin_kind, structured):
    if structured:
        original_invocation = _invocation

        def structured_invocation(*args):
            value = original_invocation(*args)
            value.arguments = {'payload': json.loads(value.arguments['payload_json'])}
            return value

        monkeypatch.setitem(globals(), '_invocation', structured_invocation)
    scenario, runtime, authority = task
    if origin_kind == 'chat':
        _grant(task)
    _create_route_bound_capsule(scenario.fabric, capsule_id='build-author',
        capsule_kind='sub_orchestrator', model_route_ref='model-route:worker')
    scenario.workloads = [dict(w, capsule_id='build-author') if w['workload_id'] == 'wa' else w
                          for w in scenario.workloads]
    if origin_kind == 'chat':
        create_from_user(scenario, runtime, 'Build a tested isolated candidate.')
        grant_request = 'requirements-user'
    else:
        from .test_manual_workflow_builds import create_manual
        create_manual(scenario, runtime)
        authority.grant_workflow(ApplicationPrincipal.internal('user', ('orchestrators:manage',)),
            workflow_id=scenario.workflow_id, options={'max_candidates': 1})
        grant_request = authority._workflow_request(scenario.workflow_id)
    built, digest = production_authority
    monkeypatch.setattr(scenario.fabric, 'self_build', built)
    approvals, receipts = [], []
    original_worker, original_reviewer = scenario.worker.reply, scenario.reviewer.reply

    def worker(document):
        if document['assignment']['workload_id'] != 'wa':
            return original_worker(document)
        proposal = {'proposer_capsule_id': 'build-author', 'gap_assessment_sha256': digest,
                    'arguments': {'changes': []}}
        request_hash = hashlib.sha256(json.dumps(proposal, sort_keys=True,
            ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        prepare = _invocation(scenario, document, {'action': 'prepare', 'proposal': proposal,
            'expected_request_sha256': request_hash})
        approval = authority.authorize(prepare)
        approvals.append(approval)
        assert TaskBuildAuthorization(runtime).authorize(prepare, previous=approval) == approval
        typed_prepare = SimpleNamespace(**vars(prepare))
        typed_prepare.tool_id = 'application.self_build.prepare'
        typed_prepare.arguments = MappingProxyType({
            'proposal': MappingProxyType({**proposal, 'arguments': MappingProxyType({'changes': ()})}),
            'expected_request_sha256': request_hash})
        typed_approval = authority.authorize(typed_prepare)
        assert typed_approval is not None
        assert TaskBuildAuthorization(runtime).authorize(typed_prepare, previous=typed_approval) == typed_approval
        forged = replace(approval, task_grant={**dict(approval.task_grant), 'event_hash': 'e' * 64})
        with pytest.raises(MediatedToolPermissionDenied, match='different task grant'):
            authority.authorize(prepare, previous=forged)
        stale = SimpleNamespace(**{**vars(prepare), 'fencing_token': prepare.fencing_token + 1})
        with pytest.raises(PermissionError, match='ownership mismatch'):
            authority.authorize(stale)
        with monkeypatch.context() as expired:
            expired.setattr('agent_rocko.task_build_authorization.time',
                SimpleNamespace(time_ns=lambda: approval.expires_at_ns))
            with pytest.raises(MediatedToolPermissionDenied, match='grant expired'):
                authority.authorize(prepare, previous=approval)
        # This fixture exercises grant ownership; production H4 separately
        # validates and builds real proposals in its integration suite.
        receipts.append({'request_sha256': request_hash})
        monkeypatch.setattr(scenario.fabric.self_build, 'candidate', lambda _id: receipts[0])
        assert authority.authorize(_invocation(scenario, document,
            {'action': 'qualify', 'candidate_id': 'owned-candidate'})) is not None
        baseline = _invocation(scenario, document, {'action': 'baseline', 'candidate_id': 'owned-candidate'})
        baseline.tool_id = 'application.self_build.baseline'
        baseline.arguments = {'candidate_id': 'owned-candidate'}
        baseline_approval = authority.authorize(baseline)
        assert baseline_approval is not None
        assert authority.authorize(baseline, previous=baseline_approval) == baseline_approval
        receipts[0] = {'request_sha256': 'e' * 64}
        with pytest.raises(MediatedToolPermissionDenied, match='outside this task'):
            authority.authorize(baseline)
        receipts[0] = {'request_sha256': request_hash}
        with pytest.raises(MediatedToolPermissionDenied, match='independent reviewer') as identity:
            authority.authorize(_invocation(scenario, document, {'action': 'review', 'candidate_id': 'owned-candidate'}))
        assert not isinstance(identity.value, MediatedToolGrantRefused)  # B2: an identity check still ends the turn.
        with pytest.raises(MediatedToolPermissionDenied, match='proposer differs'):
            authority.authorize(_invocation(scenario, document, {'action': 'propose', 'proposer_capsule_id': 'rocko'}))
        typed = _invocation(scenario, document, {'action': 'propose'})
        typed.tool_id = 'application.self_build.propose'
        typed.arguments = {'operation_id': 'typed-candidate', 'gap_assessment_sha256': 'a' * 64,
            'changes': [{'path': 'src/example.py', 'action': 'add', 'after_content': 'VALUE = 42\n'}]}
        assert authority.authorize(typed) is not None
        typed.arguments['proposer_capsule_id'] = 'rocko'
        with pytest.raises(MediatedToolPermissionDenied, match='fixed to the calling author'):
            authority.authorize(typed)
        other = {**proposal, 'arguments': {'changes': ['second-candidate']}}
        other_hash = hashlib.sha256(json.dumps(other, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        with pytest.raises(MediatedToolPermissionDenied, match='candidate limit'):
            authority.authorize(_invocation(scenario, document,
                {'action': 'prepare', 'proposal': other, 'expected_request_sha256': other_hash}))
        assert authority.authorize(_invocation(scenario, document,
            {'action': 'promotion_handoff', 'candidate_id': 'owned-candidate'})) is None
        return original_worker(document)

    def reviewer(document):
        if document['assignment']['workload_id'] == 'ra':
            invocation = _invocation(scenario, document, {'action': 'review', 'candidate_id': 'owned-candidate'})
            assert authority.authorize(invocation) is not None
            receipts[0] = {'request_sha256': 'f' * 64}
            with pytest.raises(MediatedToolPermissionDenied, match='outside this task'):
                authority.authorize(invocation)
        return original_reviewer(document)

    scenario.worker.reply, scenario.reviewer.reply = worker, reviewer
    outcome = scenario.run()
    assert outcome['status'] == 'accepted', json.dumps(outcome, indent=2)
    assert len(approvals) == 1
    assert len(authority._records(scenario.fabric._chat_capsule('rocko'), grant_request)) == 2
    _clear(scenario.broker)


def test_mediated_auto_approval_uses_exact_receipts_and_never_reauthorizes_terminal_effect(tmp_path):
    from .test_mediated_tool_execution import _environment, _executor, _fixture_registry
    env = _environment(tmp_path)
    writes, decisions = [], []
    registry = _fixture_registry(lambda _context, args: writes.append(args['value']) or args, effect='workspace_write')
    executor = _executor(env, registry)
    invocation = env.invocation('auto-exact', tool_id='fixture.operation', arguments={'value': 4})
    now = time.time_ns()
    approval = MediatedToolApproval('fixture-task-approval', invocation.invocation_sha256, 'user',
        now, now + 10**9, task_grant={'stream_id': 'session/test', 'event_id': 'test-grant', 'event_hash': 'a' * 64})

    class FixtureAuthority:
        def authorize(self, current, *, previous=None):
            assert current == invocation
            assert previous is None or previous == approval
            decisions.append(previous is None)
            return approval

    executor.task_approval_authority = FixtureAuthority()
    outcome = executor.execute(invocation, env.binding)
    assert outcome.receipt.approval_id == approval.approval_id and writes == [4]
    assert decisions.count(True) == 1
    executor.task_approval_authority = None
    replay = executor.execute(invocation, env.binding)
    assert replay == replace(outcome, receipt=replace(outcome.receipt, replayed=True))
    assert writes == [4]


def test_candidate_reservations_cannot_race_past_the_user_limit(task, production_authority, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from agent_rocko.harness_event_store import HarnessExecutionLeaseUnavailable
    scenario, runtime, authority = task
    _grant(task)
    _create_route_bound_capsule(scenario.fabric, capsule_id='build-author',
        capsule_kind='sub_orchestrator', model_route_ref='model-route:worker')
    scenario.workloads = [dict(w, capsule_id='build-author') if w['workload_id'] == 'wa' else w
                          for w in scenario.workloads]
    create_from_user(scenario, runtime, 'Build a tested isolated candidate.')
    original = scenario.worker.reply
    built, digest = production_authority
    monkeypatch.setattr(scenario.fabric, 'self_build', built)
    decisions = []

    def worker(document):
        if document['assignment']['workload_id'] == 'wa':
            def reserve(index):
                proposal = {'proposer_capsule_id': 'build-author', 'gap_assessment_sha256': digest,
                            'arguments': {'changes': [index]}}
                request_hash = hashlib.sha256(json.dumps(proposal, sort_keys=True,
                    separators=(',', ':')).encode()).hexdigest()
                invocation = _invocation(scenario, document, {'action': 'prepare', 'proposal': proposal,
                    'expected_request_sha256': request_hash})
                try:
                    return authority.authorize(invocation)
                except (MediatedToolPermissionDenied, HarnessExecutionLeaseUnavailable):
                    return None
            with ThreadPoolExecutor(max_workers=2) as pool:
                decisions.extend(pool.map(reserve, (1, 2)))
        return original(document)

    scenario.worker.reply = worker
    result = scenario.run()
    assert result['status'] == 'accepted', json.dumps(result)
    assert len(decisions) == 2 and sum(value is not None for value in decisions) == 1
    assert len(authority._records(scenario.fabric._chat_capsule('rocko'), 'requirements-user')) == 2
    _clear(scenario.broker)


@pytest.mark.parametrize('allowed', [False, True])
def test_chat_api_accepts_explicit_user_options_before_dispatch(task, monkeypatch, allowed):
    from agent_rocko.application_services import ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    scenario, runtime, _ = task
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    calls = []

    def stop_before_dispatch(**kwargs):
        calls.append(kwargs)
        if 'prepare_task' in kwargs:
            session = scenario.fabric._chat_capsule(kwargs['capsule_id']).session
            with scenario.fabric.event_store.acquire_execution_lease(session_stream_id(session)) as lease:
                kwargs['prepare_task'](lease)
        raise RuntimeError('fixture stops before model dispatch')

    monkeypatch.setattr(scenario.fabric, 'chat', stop_before_dispatch)
    payload = {'action': 'send', 'capsule_id': 'rocko', 'request_id': 'api-grant',
        'prompt': 'Build a tested candidate', 'stream': False}
    if allowed:
        payload['isolated_builds'] = {'max_candidates': 3}
    result = registry.invoke('orchestrators.chat', ApplicationServiceContext('request',
        ApplicationPrincipal.internal('user', ('orchestrators:chat',))), payload)
    assert result.status == 409, result.error_code
    assert len(calls) == 1
    records = scenario.fabric.task_build_authority._records(scenario.fabric._chat_capsule('rocko'), 'api-grant')
    assert len(records) == int(allowed)
    if allowed:
        assert records[0].payload['options'] == {'max_candidates': 3}


def _send(task, monkeypatch, payload, patch=None):
    """One chat send through the real service, stopped before the model runs (Source133)."""
    from agent_rocko.application_services import ApplicationServiceContext, build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    scenario, runtime, _ = task
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(
        scenario.fabric, workflow_runtime=runtime))
    granted = []
    monkeypatch.setattr(scenario.fabric.task_execution_authority, 'grant',
                        lambda *_, **kwargs: granted.append(('execution', kwargs['options'])))
    monkeypatch.setattr(scenario.fabric.task_workspace_authority, 'grant',
                        lambda *_, **kwargs: granted.append(('workspace', kwargs['options'])))
    if patch is not None:
        patch(scenario)
    calls = []

    def stop_before_dispatch(**kwargs):
        calls.append(kwargs)
        if 'prepare_task' in kwargs:
            session = scenario.fabric._chat_capsule(kwargs['capsule_id']).session
            with scenario.fabric.event_store.acquire_execution_lease(session_stream_id(session)) as lease:
                kwargs['prepare_task'](lease)
        raise RuntimeError('fixture stops before model dispatch')

    monkeypatch.setattr(scenario.fabric, 'chat', stop_before_dispatch)
    result = registry.invoke('orchestrators.chat', ApplicationServiceContext('request',
        ApplicationPrincipal.internal('user', ('orchestrators:chat',))), {'action': 'send', 'capsule_id': 'rocko',
        'request_id': 'full-auto-build', 'prompt': 'Improve Agent Rocko itself with a self-build candidate.',
        'stream': False, **payload})
    assert len(calls) == 1
    records = scenario.fabric.task_build_authority._records(scenario.fabric._chat_capsule('rocko'), 'full-auto-build')
    return result, granted, [record.payload['options'] for record in records]


FULL_AUTO = {'mode': 'full_auto', 'max_effects': 8}


@pytest.mark.parametrize('payload,expected', [
    ({'execution_policy': FULL_AUTO}, [{'max_candidates': 3, 'full_auto': True}]),
    ({'execution_policy': FULL_AUTO, 'isolated_builds': {'max_candidates': 1}}, [{'max_candidates': 1}]),
    ({'execution_policy': {'mode': 'approval_guided', 'max_effects': 0}}, []),
    ({}, []),
], ids=['full-auto', 'full-auto-count', 'ask-first', 'no-mode'])
def test_full_auto_covers_self_build_candidates_without_the_checkbox(task, monkeypatch, payload, expected):
    result, _, options = _send(task, monkeypatch, payload)
    assert result.status == 409 and options == expected  # 409: the fixture stops before the model runs.


def test_workspace_edits_and_builds_can_share_one_message(task, monkeypatch):
    result, granted, options = _send(task, monkeypatch, {'workspace_task': {'experiment_id': 'shared'},
                                                         'isolated_builds': {'max_candidates': 2}})
    assert result.status == 409, result.error_code
    assert granted == [('workspace', {'experiment_id': 'shared'})] and options == [{'max_candidates': 2}]


def test_a_refused_full_auto_build_grant_does_not_stop_the_request(task, monkeypatch):
    def refuse(scenario):
        def denied(*_, **__):
            raise MediatedToolPermissionDenied('an existing chat request cannot gain isolated-build authority')
        monkeypatch.setattr(scenario.fabric.task_build_authority, 'grant', denied)
    result, granted, options = _send(task, monkeypatch, {'execution_policy': FULL_AUTO}, refuse)
    assert result.error_message == 'fixture stops before model dispatch', result.error_message
    assert granted == [('execution', FULL_AUTO)] and options == []


def test_an_explicit_build_grant_that_is_refused_still_stops_the_request(task, monkeypatch):
    def refuse(scenario):
        def denied(*_, **__):
            raise MediatedToolPermissionDenied('refused')
        monkeypatch.setattr(scenario.fabric.task_build_authority, 'grant', denied)
    result, _, options = _send(task, monkeypatch, {'execution_policy': FULL_AUTO, 'isolated_builds': {'max_candidates': 1}},
                               refuse)
    # The fixture's own stop is also a 409, so the message tells which one stopped the request.
    assert result.error_message == 'refused' and options == [], (result.status, result.error_message)


@pytest.mark.parametrize('flag', [False, 1, 'yes', None])
def test_the_full_auto_mark_is_only_true(flag):
    with pytest.raises(ValueError):
        validate_build_options({'max_candidates': 3, 'full_auto': flag})


def test_a_full_auto_grant_tells_the_model_when_to_use_it(task):
    scenario, _, authority = task
    principal = ApplicationPrincipal.internal('user', ('orchestrators:chat',))
    authority.grant(principal, capsule_id='rocko', request_id='full-auto', prompt='Fix it.',
                    options={'max_candidates': 3, 'full_auto': True})
    authority.grant(principal, capsule_id='rocko', request_id='checkbox', prompt='Fix it.',
                    options={'max_candidates': 3})
    capsule = scenario.fabric._chat_capsule('rocko')
    automatic, chosen = authority.context_suffix(capsule, 'full-auto'), authority.context_suffix(capsule, 'checkbox')
    assert 'Use it only when the user asks to change Agent Rocko itself.' in automatic
    assert 'permits only' not in automatic and 'permits only the candidate actions' in chosen
    assert 'up to 3 candidates' in automatic and 'operation.repository-author.worker' in automatic


@pytest.mark.parametrize('project', [False, True], ids=['private-view', 'project-copy'])
def test_a_private_view_keeps_self_build_and_a_project_copy_does_not_offer_self_build(task, monkeypatch, tmp_path, project):
    fabric = task[0].fabric
    capsule = SimpleNamespace(capsule_id='author', capability_ids=('self_build.manage', 'git.read', 'repository.read'))
    monkeypatch.setattr(fabric, 'capsule_workspace_root', lambda _: tmp_path / 'private')
    monkeypatch.setattr('agent_rocko.workspace_session_bindings.capsule_workspace_context',
                        lambda *_: {'experiment_id': 'copy'} if project else None)
    assert fabric.workspace_capability_ids(capsule) == (
        ('repository.read',) if project else ('self_build.manage', 'repository.read'))


def test_full_auto_text_no_longer_forbids_self_build_but_saved_versions_keep_theirs():
    from agent_rocko.task_execution_authorization import _POLICY_VERSION, _context_text
    assert _POLICY_VERSION >= 66  # 67 adds Full auto install (Source135).
    assert 'No AR-source editing' not in _context_text(8, 66)
    assert 'own source are made as isolated self-build candidates' in _context_text(8, 66)
    assert 'No AR-source editing, promotion or broader permissions are granted.' in _context_text(8, 65)


@pytest.mark.parametrize('structured', [False, True])
def test_non_candidate_handoff_keeps_exact_approval_instead_of_crashing(structured):
    authority = object.__new__(TaskBuildAuthorization)
    authority._task = lambda _: pytest.fail('promotion must not use a build grant')
    payload = {'action': 'promotion_handoff', 'candidate_id': 'saved', 'checkpoint_id': 'checkpoint'}
    arguments = {'payload': payload} if structured else {'payload_json': json.dumps(payload)}
    invocation = SimpleNamespace(tool_id='application.self_build.manage.effects', arguments=arguments)
    try:
        assert authority.authorize(invocation) is None
    except KeyError as exc:
        pytest.fail('structured approval request crashed instead of preserving exact approval: ' + str(exc))
    with pytest.raises(MediatedToolPermissionDenied, match='cannot authorize this action'):
        authority.authorize(invocation, previous=object())


@pytest.mark.parametrize('arguments', [
    {}, {'payload': None}, {'payload_json': None}, {'payload': []},
    {'payload': {'action': 'assess'}, 'payload_json': '{}'},
    {'payload': {'action': 'assess', 'value': float('nan')}},
    {'payload': {'action': 'assess', 'value': 'x' * 32768}},
])
def test_malformed_build_envelopes_report_invalid_arguments_before_authority(arguments):
    from agent_rocko.mediated_tool_contracts import MediatedToolInvalidArguments
    authority = object.__new__(TaskBuildAuthorization)
    authority._task = lambda _: pytest.fail('invalid arguments must not reach task authority')
    invocation = SimpleNamespace(tool_id='application.self_build.manage.effects', arguments=arguments)
    with pytest.raises(MediatedToolInvalidArguments):
        authority.authorize(invocation)
