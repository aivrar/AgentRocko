"""Real canonical chat, grants, H1/H2 admission and one existing producer effect."""
from dataclasses import replace
import json
import threading
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import (ApplicationPrincipal, ApplicationServiceContext,
    ApplicationServiceBinding, ApplicationCapabilityStatus, ApplicationServiceError, build_application_service_registry)
from agent_rocko.creator_production import CreatorProductionRuntime, SCHEMA
from agent_rocko.job_document_store import DurableJobDocumentStore, JobDocumentConflict
from agent_rocko.harness_event_store import HarnessEventStoreIntegrityError, operation_stream_id
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.model_cancellation import CombinedCancellationSignal, cancellation_deadline_unix_ns
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from agent_rocko.production_stage_delivery import ProductionStageDelivery
from agent_rocko.production_stage_delivery import _StageCancellation
from agent_rocko.production_stage_notice import ProductionStageNotice
from agent_rocko.vme_speech_plan import fingerprint
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from .test_vme_render_runtime import _text_render_runtime, _wait_idle
from .test_orchestration_workflow_runtime import _clear
from .test_workflow_completion_delivery import _execution_context

USER = ApplicationPrincipal.internal('user', ('orchestrators:chat',))


def capsule_session(s):
    return s.fabric._chat_capsule('rocko').session


@pytest.mark.parametrize('expired', [True, False])
def test_fresh_owned_resume_replaces_only_expired_root_without_resetting_history(scenario, monkeypatch, expired):
    s = scenario
    intent = dict(s.row.document['stage_delivery'])
    before = s.delivery.journal.root(intent['root_id'])
    if expired:
        deadline = s.delivery.deadline_unix_ns(before)
        monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: deadline)
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-fresh-resume', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('fresh-resume', 'application_vme_production', {'payload': (
            dict(action='resume', production_id='stage-story'))}),)),
        ('Continuing the saved story.', ())])
    result = s.registry.invoke('orchestrators.chat', ApplicationServiceContext('fresh-send', USER),
        dict(action='send', capsule_id='rocko', request_id='fresh-resume-task', prompt='Continue my saved story.',
            stream=False, execution_policy={'mode': 'full_auto', 'max_effects': 8}))
    assert result.ok and result.result['status'] == 'completed', result
    s.producer._thread.join(10)
    assert not s.producer._thread.is_alive()
    current = s.producer._load('stage-story', 'capsule/rocko')
    assert (current.document['stage_delivery']['root_id'] != intent['root_id']) is expired
    assert current.document['state'] == 'awaiting_review'
    assert current.document['project'] == s.row.document['project']
    assert s.delivery.journal.root(intent['root_id']) == before


def test_expired_root_cannot_enroll_from_fresh_guided_turn(scenario, monkeypatch):
    s = scenario
    before = s.producer._load('stage-story', 'capsule/rocko')
    old_root = s.delivery.journal.root(before.document['stage_delivery']['root_id'])
    deadline = s.delivery.deadline_unix_ns(old_root)
    monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: deadline)
    execute = s.worker.execute
    checked = []
    def inspect(request, **kwargs):
        with pytest.raises(PermissionError, match='fresh Full auto'):
            s.delivery.resume_enrollment(_execution_context(s, request), dict(before.document))
        checked.append(True)
        return execute(request, **kwargs)
    s.worker.execute = inspect
    s.worker.responses.append(('No automatic work was started.', ()))
    result = s.registry.invoke('orchestrators.chat', ApplicationServiceContext('guided-send', USER),
        dict(action='send', capsule_id='rocko', request_id='guided-resume-task', prompt='Continue my story.',
            stream=False, execution_policy={'mode': 'approval_guided', 'max_effects': 0}))
    assert result.ok and checked == [True]
    assert s.producer._load('stage-story', 'capsule/rocko') == before
    assert s.delivery.journal.root(old_root['root_id']) == old_root


@pytest.mark.parametrize('condition', ['stopped', 'expired', 'active'])
def test_fresh_owned_approval_restores_delivery_without_rerunning_saved_work(scenario, monkeypatch, condition):
    s = scenario
    original = s.row
    old_intent = dict(original.document['stage_delivery'])
    old_root = s.delivery.journal.root(old_intent['root_id'])
    if condition == 'stopped':
        s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    elif condition == 'expired':
        deadline = s.delivery.deadline_unix_ns(old_root)
        monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: deadline)
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-fresh-approve', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('fresh-approve', 'application_vme_production', {'payload': (
            dict(action='approve', production_id='stage-story',
                expected_review_token=original.document['review_token'], notes='Exact current record approved.'))}),)),
        ('The saved production is rendering.', ())])
    result = s.registry.invoke('orchestrators.chat', ApplicationServiceContext('fresh-approval-send', USER),
        dict(action='send', capsule_id='rocko', request_id='fresh-approval-task', prompt='Finish the saved reviewed video.',
            stream=False, execution_policy={'mode': 'full_auto', 'max_effects': 8}))
    assert result.ok and result.result['status'] == 'completed', result
    if s.producer._thread is not None:
        s.producer._thread.join(10)
        assert not s.producer._thread.is_alive()
    current = s.producer._load('stage-story', 'capsule/rocko')
    assert current.document['state'] == 'completed', current.document
    assert not current.document.get('stage_auto_stopped', False)
    assert (current.document['stage_delivery']['root_id'] != old_intent['root_id']) is (condition != 'active')
    assert current.document['project'] == original.document['project']
    assert current.document['receipts']['project'] == original.document['receipts']['project']
    assert current.document['review_token'] == original.document['review_token']
    assert s.delivery.journal.root(old_intent['root_id']) == old_root
    # A completed checkpoint can now be published and delivered to the new owner
    # turn. It never replays a worker, speech job or render.
    saved, notice = s.delivery._publish(current)
    s.worker.responses.append(('The completed video is saved in your library.', ()))
    assert s.delivery.deliver_one(saved, notice).document['state'] == 'delivered'
    assert s.producer._load('stage-story', 'capsule/rocko') == current


@pytest.mark.parametrize('condition', ['token', 'project', 'notes', 'busy'])
def test_rejected_approval_never_reenrolls_or_clears_a_stopped_task(scenario, monkeypatch, condition):
    s = scenario
    stopped = s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    called = []
    monkeypatch.setattr(s.delivery, 'resume_enrollment', lambda *_: called.append(True))
    payload = dict(action='approve', production_id='stage-story',
        expected_review_token=stopped.document['review_token'], notes='Current review.')
    if condition == 'token':
        payload['expected_review_token'] = 'not-current'
    elif condition == 'project':
        load = s.producer.authority.load
        monkeypatch.setattr(s.producer.authority, 'load',
            lambda selector: {**load(selector), 'change_token': 'changed'})
    elif condition == 'notes':
        payload['notes'] = 'x' * 2001
    else:
        s.producer._active = 'another-production'
    try:
        with pytest.raises((ValueError, ApplicationServiceError)):
            s.producer.binding().handler(ApplicationServiceContext('rejected-approval',
                ApplicationPrincipal.internal('capsule/rocko', ('vme:projects', 'vme:render'))), payload)
    finally:
        s.producer._active = None
    assert called == []
    assert s.producer._load('stage-story', 'capsule/rocko') == stopped


@pytest.mark.parametrize('owner', ['capsule/rocko', 'capsule/another-owner'])
def test_expired_root_needs_live_owned_origin_before_replacement(scenario, monkeypatch, owner):
    s = scenario
    before = s.producer._load('stage-story', 'capsule/rocko')
    root = s.delivery.journal.root(before.document['stage_delivery']['root_id'])
    deadline = s.delivery.deadline_unix_ns(root)
    monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: deadline)
    context = ApplicationServiceContext('unbound-resume', ApplicationPrincipal.internal(owner, ('vme:projects',)))
    with pytest.raises(PermissionError):
        s.delivery.resume_enrollment(context, dict(before.document))
    assert s.producer._load('stage-story', 'capsule/rocko') == before
    assert s.delivery.journal.root(root['root_id']) == root


def replace_enrollment(s):
    """An owned stop followed by a new canonical Full auto resume request."""
    owner = ApplicationServiceContext('owner-stop', ApplicationPrincipal.internal(
        'capsule/rocko', ('vme:projects', 'vme:render')))
    s.producer.binding().handler(owner, dict(action='cancel', production_id='stage-story'))
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-resume', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('resume-production', 'application_vme_production', {'payload': (
            dict(action='resume', production_id='stage-story'))}),)),
        ('Continuing the saved story.', ())])
    result = s.registry.invoke('orchestrators.chat', ApplicationServiceContext('replacement-send', USER),
        dict(action='send', capsule_id='rocko', request_id='replacement-task',
            prompt='Resume the saved story.', stream=False,
            execution_policy={'mode': 'full_auto', 'max_effects': 8}))
    assert result.ok and result.result['status'] == 'completed', result
    s.producer._thread.join(10)
    assert not s.producer._thread.is_alive()
    current = s.producer._load('stage-story', 'capsule/rocko')
    assert current.document['stage_delivery']['root_id'] != s.row.document['stage_delivery']['root_id']
    assert not current.document['stage_auto_stopped']
    return current


@pytest.fixture
def scenario(tmp_path, request, monkeypatch):
    if hasattr(request, 'param'):
        monkeypatch.setattr('agent_rocko.task_execution_authorization._POLICY_VERSION', request.param)
    worker = _ToolExecutor([('Background production is saved.', ())])
    fabric, broker, _ = _mediated_chat_fabric(tmp_path/'chat', worker)
    # Full auto owner/stage work must have a matching finite H2 test lease.
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    workflow = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    render, _, current = _text_render_runtime(tmp_path/'render', owner_instance_id='stage-test')
    producer = CreatorProductionRuntime(SimpleNamespace(artifacts=render.artifacts, load=render.project_loader),
        SimpleNamespace(_id=lambda value: value), render, DurableJobDocumentStore(tmp_path/'production.sqlite3'))
    producer.bind(ApplicationServiceBinding('tts.manage', lambda *_: {}, lambda: None))
    delivery = ProductionStageDelivery(workflow, producer)
    producer.stage_delivery = delivery
    workflow.delivery.bind_production_stage(delivery)
    actual_binding = producer.binding(fabric=fabric)
    binding = ApplicationServiceBinding('vme.production', actual_binding.handler,
        lambda: ApplicationCapabilityStatus('vme.production', 'available', 'ready', 'verified', True))
    registry = build_application_service_registry((*build_orchestrator_application_service_bindings(fabric, workflow_runtime=workflow), binding))
    fabric.reconcile_capabilities(registry, refresh_source=False)
    s = SimpleNamespace(worker=worker, fabric=fabric, broker=broker, workflow=workflow,
        producer=producer, delivery=delivery, render=render, registry=registry)
    execute = worker.execute

    def first(request, **kwargs):
        context = _execution_context(s, SimpleNamespace(request_id='stage-task'))
        identity = dict(production_id='stage-story', owner_id='capsule/rocko', request_sha256='a'*64)
        intent = delivery.enroll(context, identity)
        project = {'kind': 'named', 'name': 'Title'}
        loaded = render.project_loader(project)
        review = dict(project=project, revision=loaded['revision'], change_token=loaded['change_token'],
            audio=[], warnings=[], perceptual_review='required', render_requested=True)
        s.row = producer.store.create('production:stage-story', dict(**identity,
            project=project, state='awaiting_review', stage='review', failure=None,
            review=review, review_token=fingerprint(review), approved_review=None,
            receipts={'project': {}, 'scripts_removed': {}}, stage_delivery=intent,
            prepared=dict(script_ids=[], document=loaded['project'], timeout_seconds=20,
                plan={'production': {'shots': []}}, render=True, warnings=[])),
            document_schema=SCHEMA, document_schema_version=1, command_id='stage-story-create')
        # Producer owner is inactive before delivery; the original chat is still
        # active here, so even a released production cannot wake prematurely.
        s.saved, s.notice = delivery._publish(s.row)
        with pytest.raises(Exception, match='session_busy'):
            delivery.journal.reserve_production_turn(delivery.identity(s.row.document), intent,
                s.notice.as_dict()['stage']['occurrence_id'], s.notice.request_id)
            delivery.validate_notice(fabric._chat_capsule('rocko').session, s.notice)
        result = execute(request, **kwargs)
        worker.execute = execute
        return result

    worker.execute = first
    result = registry.invoke('orchestrators.chat', ApplicationServiceContext('send', USER),
        dict(action='send', capsule_id='rocko', request_id='stage-task', prompt='Finish this saved production.', stream=False,
            execution_policy={'mode':'full_auto','max_effects':8}))
    assert result.ok and result.result['status'] == 'completed', result
    try:
        yield s
    finally:
        workflow.delivery.request_stop()
        for thread in delivery.threads():
            thread.join(5)
        assert producer.shutdown()['clean']
        assert render.shutdown()['clean']
        _clear(broker)


def test_stop_latch_preserves_latest_receipt_and_survives_inflight_producer_save(scenario):
    s = scenario
    latest = s.producer._save(s.row, failure='Saved checkpoint')
    stopped = s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    assert stopped.document['failure'] == 'Saved checkpoint'
    assert stopped.document['stage_auto_stopped'] is True
    # The producer retained the row from immediately before cancellation.
    saved = s.producer._save(latest, state='paused', failure='Stopped')
    assert saved.document['stage_auto_stopped'] is True
    assert saved.document['receipts'] == latest.document['receipts']
    assert s.producer._latch_stage_stop('stage-story', 'capsule/rocko').revision == saved.revision
    # Only the stop marker can be merged; genuinely stale work is still fenced.
    with pytest.raises(JobDocumentConflict):
        s.producer._save(latest, failure='Stale work')


def test_busy_resume_cannot_change_stage_enrollment(scenario, monkeypatch):
    s = scenario
    s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    before = s.producer._load('stage-story', 'capsule/rocko')
    s.producer._active = 'another-story'
    def unexpected(*_args):
        pytest.fail('Busy resume must not enroll an additional root')
    monkeypatch.setattr(s.delivery, 'enroll', unexpected)
    try:
        with pytest.raises(ApplicationServiceError, match='running or shutting down'):
            s.producer.binding().handler(ApplicationServiceContext('busy-resume',
                ApplicationPrincipal.internal('capsule/rocko', ('vme:projects', 'vme:render'))),
                dict(action='resume', production_id='stage-story'))
        after = s.producer._load('stage-story', 'capsule/rocko')
        assert after.revision == before.revision and after.document == before.document
    finally:
        s.producer._active = None


def test_shared_delivery_restart_reopens_stage_admission_only_after_shutdown(scenario, monkeypatch):
    s = scenario
    monkeypatch.setattr(s.workflow.delivery, '_loop', lambda: s.workflow.delivery._stop.wait())
    s.workflow.delivery.start()
    s.workflow.delivery.stop(5)
    assert s.delivery._stop.is_set()
    s.workflow.delivery.start()
    assert not s.delivery._stop.is_set()
    s.workflow.delivery.stop(5)


def test_stage_returns_to_owner_runs_exact_approved_effect_and_deduplicates_after_restart(scenario):
    s = scenario
    token = s.row.document['review_token']
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-production', 'tool_schema', {'tool_id':'application.vme.production'}),)),
        ('', (ModelToolCall('approve-production', 'application_vme_production', {'payload':(
            dict(action='approve', production_id='stage-story', expected_review_token=token, notes='Fixture review of exact saved project.'))}),)),
        ('The reviewed production is rendering.', ())])
    result = s.delivery.deliver_one(s.saved, s.notice)
    assert result.document['state'] == 'delivered', result.document
    s.producer._thread.join(10)
    status = s.producer.status('stage-story', 'capsule/rocko')
    assert status['state'] == 'completed', status
    operation_id = s.producer._render_ids(s.producer._load('stage-story', 'capsule/rocko'))[-1]
    _wait_idle(s.render, operation_id)
    assert s.render.operation(operation_id, 'capsule/rocko')['state'] == 'completed'
    assert len(s.worker.requests) == 4
    grants = s.fabric.task_execution_authority.status(USER, capsule_id='rocko')['grants']
    assert len(grants) == 1 and grants[0]['request_id'] == 'stage-task' and grants[0]['effects_used'] == 1
    root = s.workflow.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
    assert len(root['production_turns']) == 1
    notification_operation, _, _ = s.fabric._chat_tool_operation_ids('rocko', s.notice.request_id)
    operation_events = s.workflow.store.read_stream(operation_stream_id(capsule_session(s), notification_operation))
    budgets = [e.payload for e in operation_events if e.event_type == 'mediated_model_turn.budget_started']
    assert budgets and budgets[0]['parent_deadline_unix_ns'] == s.delivery.deadline_unix_ns(root)
    restarted = ProductionStageDelivery(s.workflow, s.producer)
    assert restarted.deliver_one(s.saved, s.notice).document['state'] == 'delivered'
    assert len(s.worker.requests) == 4
    transcript = s.fabric.transcript(capsule_id='rocko')
    notice = transcript['turns'][-1]['notification']
    assert notice['production_id'] == 'stage-story' and 'workflow_id' not in notice
    assert notice['status'] == 'awaiting_review'


@pytest.mark.parametrize('change', ['revoked', 'expired', 'stopped', 'changed_review', 'wrong_owner', 'unreserved'])
def test_changed_or_untrusted_stage_cannot_start_a_model(scenario, monkeypatch, change):
    s = scenario
    capsule = s.fabric._chat_capsule('rocko')
    if change == 'revoked':
        s.fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='stage-task')
    elif change == 'expired':
        root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
        monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: root['expires_at_ns']+1)
    elif change in {'stopped', 'changed_review'}:
        s.producer._save(s.row, **({'stage_auto_stopped': True} if change == 'stopped' else {'review_token': 'b'*64}))
    elif change == 'wrong_owner':
        capsule = replace(capsule, session=replace(capsule.session, session_id='foreign'))
    elif change == 'unreserved':
        root_id = s.row.document['stage_delivery']['root_id']
        events = s.delivery.journal._events('root', root_id)
        # New occurrence has no reservation, even though the original one does.
        assert events
        row = s.producer._save(s.row, review_token='c'*64)
        _saved, s.notice = s.delivery._publish(row)
    with pytest.raises((PermissionError, ValueError)):
        s.delivery.validate_notice(capsule.session, s.notice)
    assert len(s.worker.requests) == 1


def test_current_stage_source_cannot_be_forged_or_mutated(scenario):
    s = scenario
    source = s.notice.as_dict()['source']
    event = s.delivery.store.read_event(source['stream_id'], source['event_id'])
    with pytest.raises(HarnessEventStoreIntegrityError):
        ProductionStageNotice(event=replace(event, event_hash='f'*64))
    with pytest.raises(HarnessEventStoreIntegrityError):
        ProductionStageNotice(event=replace(event, event_type='workflow.completion'))
    value = s.notice.as_dict()
    value['stage']['snapshot']['review_token'] = 'fake'
    assert s.notice.as_dict()['stage']['snapshot']['review_token'] != 'fake'


def test_unchanged_review_reuses_occurrence_and_new_review_has_one_new_bounded_turn(scenario):
    s = scenario
    first, notice = s.delivery._publish(s.producer._load('stage-story', 'capsule/rocko'))
    assert first.document_id == s.saved.document_id and notice == s.notice
    row = s.producer._save(s.row, review_token='b'*64)
    second, next_notice = s.delivery._publish(row)
    assert second.document_id != first.document_id
    intent = row.document['stage_delivery']
    s.delivery.journal.reserve_production_turn(s.delivery.identity(row.document), dict(intent),
        next_notice.as_dict()['stage']['occurrence_id'], next_notice.request_id)
    assert len(s.delivery.journal.root(intent['root_id'])['production_turns']) == 2


def test_saved_cancellation_after_approval_pause_is_reconciled_and_latches_stop(scenario):
    s = scenario
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-production', 'tool_schema', {'tool_id':'application.vme.production'}),)),
        ('', (ModelToolCall('forget-production', 'application_vme_production', {'payload':(
            dict(action='forget', production_id='stage-story', confirmation='forget:stage-story'))}),))])
    waiting = s.delivery.deliver_one(s.saved, s.notice)
    assert waiting.document['state'] == 'waiting_approval'
    assert s.fabric.cancel_chat(capsule_id='rocko', request_id=s.notice.request_id)['status'] == 'cancelled'
    reconciled = s.delivery.deliver_one(waiting, s.notice)
    assert reconciled.document['state'] == 'cancelled'
    assert s.producer._load('stage-story', 'capsule/rocko').document['stage_auto_stopped']
    assert len(s.worker.requests) == 3
    s.delivery.scan_page()
    assert not s.delivery.threads(), 'Explicit stop suppresses later automatic occurrences'


def test_cancel_committed_between_lineage_read_and_lock_is_not_missed(scenario, monkeypatch):
    s = scenario
    original = s.delivery._state
    def state(notice):
        stale, root = original(notice)
        current = s.producer._load('stage-story', 'capsule/rocko')
        s.producer._save(current, stage_auto_stopped=True)
        return stale, root
    monkeypatch.setattr(s.delivery, '_state', state)
    with pytest.raises(PermissionError, match='explicitly stopped'):
        s.delivery.validate_notice(s.fabric._chat_capsule('rocko').session, s.notice)
    assert len(s.worker.requests) == 1


@pytest.mark.parametrize('change', ['revoked', 'expired', 'stopped', 'shutdown'])
def test_active_model_signal_observes_original_expiry_and_dynamic_stops(scenario, monkeypatch, change):
    s = scenario
    root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
    signal = _StageCancellation(s.delivery, s.row, root)
    assert not signal.is_set()
    if change == 'revoked':
        s.fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='stage-task')
    elif change == 'expired':
        monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: signal.deadline_unix_ns)
    elif change == 'stopped':
        s.producer._save(s.row, stage_auto_stopped=True)
    else:
        s.delivery.request_stop()
    signal._next_check = 0  # Advance the bounded checking interval without sleeping.
    assert signal.is_set()


@pytest.mark.parametrize('path', ['saved_receipt', 'notify_exception'])
def test_old_cancel_settlement_does_not_stop_new_authorized_enrollment(scenario, monkeypatch, path):
    s = scenario
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-production', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('forget-production', 'application_vme_production', {'payload': (
            dict(action='forget', production_id='stage-story', confirmation='forget:stage-story'))}),))])
    if path == 'saved_receipt':
        waiting = s.delivery.deliver_one(s.saved, s.notice)
        assert waiting.document['state'] == 'waiting_approval'
        s.fabric.cancel_chat(capsule_id='rocko', request_id=s.notice.request_id)
        state = s.delivery._state
        def replacement(notice):
            old = state(notice)
            monkeypatch.setattr(s.delivery, '_state', state)
            replace_enrollment(s)
            return old
        monkeypatch.setattr(s.delivery, '_state', replacement)
        final = s.delivery.deliver_one(waiting, s.notice)
    else:
        notify = s.fabric.notify
        def lost_response(**kwargs):
            outcome = notify(**kwargs)
            assert outcome['status'] == 'waiting_approval'
            s.fabric.cancel_chat(capsule_id='rocko', request_id=s.notice.request_id)
            replace_enrollment(s)
            raise OSError('Old cancelled notification response lost')
        monkeypatch.setattr(s.fabric, 'notify', lost_response)
        final = s.delivery.deliver_one(s.saved, s.notice)
    assert final.document['state'] == 'cancelled'
    current = s.producer._load('stage-story', 'capsule/rocko')
    assert not current.document['stage_auto_stopped']
    _saved, fresh = s.delivery._publish(current)
    s.delivery.journal.reserve_production_turn(s.delivery.identity(current.document),
        dict(current.document['stage_delivery']), fresh.as_dict()['stage']['occurrence_id'], fresh.request_id)
    s.delivery.validate_notice(capsule_session(s), fresh)


def test_active_signal_stays_bound_to_original_root_after_authorized_resume(scenario):
    s = scenario
    root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
    signal = _StageCancellation(s.delivery, s.row, root)
    replacement = replace_enrollment(s)
    s.fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='stage-task')
    assert signal.is_set() and signal.reason == 'caller_cancelled'
    assert not s.producer._load('stage-story', 'capsule/rocko').document['stage_auto_stopped']
    new_root = s.delivery.journal.root(replacement.document['stage_delivery']['root_id'])
    s.delivery._check_grant(new_root)


def test_exact_deadline_and_explicit_stop_cause_survive_common_wrappers(scenario, monkeypatch):
    s = scenario
    root = s.delivery.journal.root(s.row.document['stage_delivery']['root_id'])
    signal = _StageCancellation(s.delivery, s.row, root)
    expected = s.delivery.deadline_unix_ns(root)
    combined = CombinedCancellationSignal(signal)
    context = ApplicationServiceContext('wrapped-stage', USER, cancel_signal=combined)
    assert cancellation_deadline_unix_ns(combined) == expected
    assert cancellation_deadline_unix_ns(context.effective_cancellation) == expected
    monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: expected)
    assert combined.is_set() and combined.reason == 'workflow_deadline'
    s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    assert combined.is_set() and combined.reason == 'cancelled'


def test_a_completed_production_with_a_terminal_stage_is_published_once_per_revision(tmp_path):
    store = DurableJobDocumentStore(tmp_path/'productions.sqlite3')
    document = dict(production_id='done', owner_id='capsule/rocko', state='completed',
                    stage_delivery={'root_id': 'workflow-root-x', 'schema_version': 1})
    store.create('production:done', document, document_schema=SCHEMA, document_schema_version=1, command_id='done-create')
    workflow = SimpleNamespace(controller=SimpleNamespace(fabric=SimpleNamespace()), store=None,
                               delivery=SimpleNamespace(journal=None))
    delivery = ProductionStageDelivery(workflow, SimpleNamespace(store=store, _lock=threading.Lock(), _active=None))
    published = []
    def publish(row):
        published.append(row.revision)
        return SimpleNamespace(document={'state': 'blocked'}), None
    delivery._publish = publish
    delivery._scan_resumes = lambda: False
    for _ in range(3):
        delivery.scan_page()
    assert published == [1]
    store.save('production:done', document, expected_revision=1, command_id='done-touch')
    delivery.scan_page()
    assert published == [1, 2]
    store.save('production:done', {**document, 'state': 'awaiting_review'}, expected_revision=2, command_id='done-review')
    delivery.scan_page()
    delivery.scan_page()
    assert published == [1, 2, 3, 3]


def _completed_saved_production(s):
    owner = ApplicationServiceContext('fixture-approve', ApplicationPrincipal.internal(
        'capsule/rocko', ('vme:projects', 'vme:render')))
    s.producer.binding().handler(owner, dict(action='approve', production_id='stage-story',
        expected_review_token=s.row.document['review_token'], notes='Fixture review.'))
    s.producer._thread.join(10)
    assert not s.producer._thread.is_alive()
    row = s.producer._load('stage-story', 'capsule/rocko')
    assert row.document['state'] == 'completed'
    return row


@pytest.mark.parametrize('condition', ['stopped', 'expired', 'active'])
def test_completed_resume_delivers_once_without_replaying_any_children(scenario, monkeypatch, condition):
    s = scenario
    original = _completed_saved_production(s)
    intent = dict(original.document['stage_delivery'])
    old_root = s.delivery.journal.root(intent['root_id'])
    if condition == 'stopped':
        s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    elif condition == 'expired':
        deadline = s.delivery.deadline_unix_ns(old_root)
        monkeypatch.setattr('agent_rocko.production_stage_delivery.time.time_ns', lambda: deadline)

    def no_launch(*_args, **_kwargs):
        pytest.fail('A completed production must never launch or render again')
    monkeypatch.setattr(s.producer, '_launch', no_launch)
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-terminal-resume', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('terminal-resume', 'application_vme_production', {'payload': (
            dict(action='resume', production_id='stage-story'))}),)),
        ('The saved video is already complete.', ())])
    result = s.registry.invoke('orchestrators.chat', ApplicationServiceContext('terminal-send', USER),
        dict(action='send', capsule_id='rocko', request_id='terminal-resume-task',
            prompt='Report my finished saved video; do not render it again.', stream=False,
            execution_policy={'mode': 'full_auto', 'max_effects': 8}))
    assert result.ok and result.result['status'] == 'completed', result
    current = s.producer._load('stage-story', 'capsule/rocko')
    assert not current.document.get('stage_auto_stopped', False)
    assert (current.document['stage_delivery']['root_id'] != intent['root_id']) is (condition != 'active')
    assert {k: v for k, v in current.document.items() if k not in {'stage_delivery', 'stage_auto_stopped'}} == {
        k: v for k, v in original.document.items() if k not in {'stage_delivery', 'stage_auto_stopped'}}
    assert s.delivery.journal.root(intent['root_id']) == old_root
    saved, notice = s.delivery._publish(current)
    s.worker.responses.append(('Your finished video is in the Media Library.', ()))
    delivered = s.delivery.deliver_one(saved, notice)
    assert delivered.document['state'] == 'delivered', delivered.document
    calls = len(s.worker.requests)
    owner = ApplicationServiceContext('repeat-terminal-resume', ApplicationPrincipal.internal(
        'capsule/rocko', ('vme:projects', 'vme:render')))
    s.producer.binding().handler(owner, dict(action='resume', production_id='stage-story'))
    assert s.producer._load('stage-story', 'capsule/rocko') == current
    same, same_notice = s.delivery._publish(current)
    assert same_notice == notice and same.document_id == delivered.document_id
    assert s.delivery.deliver_one(same, same_notice).document['state'] == 'delivered'
    assert len(s.worker.requests) == calls


@pytest.mark.parametrize('condition', ['unbound', 'foreign', 'revoked', 'guided'])
def test_completed_recovery_requires_owned_valid_authority(scenario, monkeypatch, condition):
    s = scenario
    original = _completed_saved_production(s)
    stopped = s.producer._latch_stage_stop('stage-story', 'capsule/rocko')
    if condition == 'revoked':
        # An active enrollment cannot be silently replaced when revoked.
        stopped = s.producer._save(stopped, stage_auto_stopped=False)
        s.fabric.task_execution_authority.revoke(USER, capsule_id='rocko', request_id='stage-task')
    if condition != 'guided':
        owner = 'capsule/other' if condition == 'foreign' else 'capsule/rocko'
        context = ApplicationServiceContext('unbound-terminal', ApplicationPrincipal.internal(
            owner, ('vme:projects', 'vme:render')))
        with pytest.raises((PermissionError, ApplicationServiceError)):
            s.producer.binding().handler(context, dict(action='resume', production_id='stage-story'))
    else:
        execute = s.worker.execute
        checked = []
        def inspect(request, **kwargs):
            with pytest.raises(PermissionError, match='fresh Full auto'):
                s.producer.binding().handler(_execution_context(s, request),
                    dict(action='resume', production_id='stage-story'))
            checked.append(True)
            return execute(request, **kwargs)
        s.worker.execute = inspect
        s.worker.responses.append(('Nothing restarted.', ()))
        result = s.registry.invoke('orchestrators.chat', ApplicationServiceContext('guided-terminal', USER),
            dict(action='send', capsule_id='rocko', request_id='guided-terminal-task', prompt='Report the saved video.',
                stream=False, execution_policy={'mode': 'approval_guided', 'max_effects': 0}))
        assert result.ok and checked == [True], result
    assert s.producer._load('stage-story', 'capsule/rocko') == stopped
    assert stopped.document['receipts'] == original.document['receipts']


def test_a_damaged_production_or_stage_record_is_skipped_once_and_the_rest_still_published(tmp_path, monkeypatch):
    import sqlite3
    import agent_rocko.production_stage_delivery as delivery_module
    from agent_rocko.production_stage_delivery import STAGE_SCHEMA

    noted = []
    monkeypatch.setattr(delivery_module, 'note_failure',
                        lambda event, words, **fields: noted.append((event, fields.get('correlation'))))
    store = DurableJobDocumentStore(tmp_path/'productions.sqlite3')
    document = dict(production_id='done', owner_id='capsule/rocko', state='completed',
                    stage_delivery={'root_id': 'workflow-root-x', 'schema_version': 1})
    for ident in ('production:a-damaged', 'production:done'):
        store.create(ident, document, document_schema=SCHEMA, document_schema_version=1, command_id=ident + '-create')
    for ident in ('production-stage:a-damaged', 'production-stage:b-settled'):
        store.create(ident, {'state': 'delivered'}, document_schema=STAGE_SCHEMA, document_schema_version=1,
                     command_id=ident + '-create')
    with sqlite3.connect(tmp_path/'productions.sqlite3') as connection:
        for ident in ('production:a-damaged', 'production-stage:a-damaged'):
            connection.execute('UPDATE job_documents SET current_sha256=? WHERE document_id=?', ('0'*64, ident))
    connection.close()
    workflow = SimpleNamespace(controller=SimpleNamespace(fabric=SimpleNamespace()), store=None,
                               delivery=SimpleNamespace(journal=None))
    delivery = ProductionStageDelivery(workflow, SimpleNamespace(store=store, _lock=threading.Lock(), _active=None))
    published = []
    def publish(row):
        published.append(row.document_id)
        return SimpleNamespace(document={'state': 'blocked'}), None
    delivery._publish = publish
    for _ in range(3):
        delivery.scan_page()
    assert published == ['production:done']  # Once per revision, as without the damaged records.
    assert {event for event, _ in noted} == {'job_document.saved_record_damaged'}
    assert sorted(correlation['document_id'] for _, correlation in noted) == [
        'production-stage:a-damaged', 'production:a-damaged']
    assert 'production:a-damaged' not in delivery._finished
