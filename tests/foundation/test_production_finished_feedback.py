"""Finished-media facts stay usable without reapproving or regenerating work."""
import hashlib
import json

import pytest

from agent_rocko.application_services import ApplicationServiceContext, ApplicationPrincipal, ApplicationServiceError
from agent_rocko.harness_event_store import HarnessEventSpec, session_stream_id
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_production_stage_delivery import scenario  # noqa: F401


@pytest.fixture
def completed(scenario):  # noqa: F811
    s = scenario
    s.worker.responses.extend([
        ('', (ModelToolCall('schema-approve', 'tool_schema', {'tool_id': 'application.vme.production'}),)),
        ('', (ModelToolCall('approve', 'application_vme_production', {'payload': (
            dict(action='approve', production_id='stage-story', expected_review_token=s.row.document['review_token'],
                notes='Structural fixture review.'))}),)),
        ('The production is rendering.', ())])
    assert s.delivery.deliver_one(s.saved, s.notice).document['state'] == 'delivered'
    s.producer._thread.join(10)
    assert not s.producer._thread.is_alive()
    s.finished = s.producer._load('stage-story', 'capsule/rocko')
    assert s.finished.document['state'] == 'completed'
    s.finished_stage, s.finished_notice = s.delivery._publish(s.finished)
    s.delivery.journal.reserve_production_turn(s.delivery.identity(s.finished.document),
        dict(s.finished.document['stage_delivery']), s.finished_notice.as_dict()['stage']['occurrence_id'],
        s.finished_notice.request_id)
    return s


def test_duplicate_approval_explains_saved_completion_without_changing_it(completed):
    s = completed
    before = s.producer._load('stage-story', 'capsule/rocko')
    ctx = ApplicationServiceContext('repeat-approval', ApplicationPrincipal.internal('capsule/rocko', ('vme:render',)))
    payload = dict(action='approve', production_id='stage-story', expected_review_token=before.document['review_token'])
    with pytest.raises(ApplicationServiceError, match='already approved.*completed.*status'):
        s.producer.binding().handler(ctx, payload)
    assert s.producer._load('stage-story', 'capsule/rocko') == before
    with pytest.raises(ApplicationServiceError, match='Review the current production'):
        s.producer.binding().handler(ctx, {**payload, 'expected_review_token': 'bad-token'})
    assert s.producer._load('stage-story', 'capsule/rocko') == before
    assert s.producer._thread is not None and not s.producer._thread.is_alive()


def test_new_completed_context_reports_exact_saved_output_without_repair_instructions(completed):
    s = completed
    capsule = s.fabric._chat_capsule('rocko')
    grants = s.fabric.task_execution_authority._records(capsule, 'stage-task')
    context = s.delivery.system_context(capsule, s.finished_notice)
    assert 'already finished' in context
    assert 'Do not approve, repair' in context
    assert s.finished_notice.as_dict()['stage']['snapshot']['output_artifact_id'] in context
    assert 'Repair real timing/layout problems' not in context
    assert s.fabric.task_execution_authority._records(capsule, 'stage-task') == grants
    assert s.producer._load('stage-story', 'capsule/rocko') == s.finished


@pytest.mark.parametrize('legacy', [True, False])
def test_completed_context_replays_the_exact_already_accepted_guidance(completed, legacy):
    s = completed
    capsule = s.fabric._chat_capsule('rocko')
    context = (s.delivery._legacy_system_context(capsule, s.finished_notice) if legacy
        else s.delivery.system_context(capsule, s.finished_notice))
    s.workflow.store.append_command(command_id='accept-finished-notice', command={},
        stream_id=session_stream_id(capsule.session), stream_kind='session', session=capsule.session,
        operation_id=None, correlation_id=s.finished_notice.request_id,
        events=(HarnessEventSpec('chat.notification.message', {
            'content': s.finished_notice.content, 'system_context_sha256': hashlib.sha256(context.encode()).hexdigest()}),))
    assert s.delivery.system_context(capsule, s.finished_notice) == context
