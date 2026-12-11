"""Background maintenance delivers exact host evidence without another model call."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko.context_checkpoint import build_verified_context_checkpoint
from agent_rocko.context_semantic_memory import quote_source
from agent_rocko.harness_context import RUNTIME_RESULT_PREFIX, project_harness_context
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.runtime_update_delivery import RuntimeUpdateDelivery, EVENT
from agent_rocko.runtime_update_jobs import RuntimeUpdateJobs
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from .test_workflow_completion_delivery import _execution_context
from .test_runtime_update_controls import Work, finish
from .test_orchestration_workflow_runtime import _clear


def setup(tmp_path, monkeypatch, during=None):
    worker = _ToolExecutor((('Update accepted; I will report its saved outcome.', ()),))
    fabric, broker, _ = _mediated_chat_fabric(tmp_path / 'chat', worker)
    workflow = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    work = Work()
    work.release.set()
    jobs = RuntimeUpdateJobs(tmp_path / 'jobs', inventory=None, cli_updates=work)
    delivery = RuntimeUpdateDelivery(workflow, jobs, None)
    s = SimpleNamespace(fabric=fabric, broker=broker, workflow=workflow, jobs=jobs, delivery=delivery, worker=worker)
    original = worker.execute
    def execute(request, **kwargs):
        s.context = _execution_context(s, SimpleNamespace(request_id='update-request'))
        s.origin = delivery.origin(s.context)
        if during:
            during(s)
        return original(request, **kwargs)
    monkeypatch.setattr(worker, 'execute', execute)
    fabric.chat(capsule_id='rocko', request_id='update-request', prompt='Update the selected CLI.')
    s.stream = session_stream_id(fabric._chat_capsule('rocko').session)
    return s


def submit(s):
    row = s.jobs.submit('cli_update', owner_id='capsule/rocko', operation_id='notice-one',
                        component_ids=['cli.grok'], confirmed=True, origin=s.origin)
    return finish(s.jobs, row['job_id'])


def notes(s):
    return [event for event in s.fabric.event_store.read_correlation(s.stream, 'update-request') if event.event_type == EVENT]


def test_notice_waits_for_turn_and_lease_then_projects_in_transcript_and_checkpoint(tmp_path, monkeypatch):
    def during(s):
        s.job = submit(s)
        s.delivery.scan_page()
        assert not [event for event in s.fabric.event_store.read_correlation(s.origin['stream_id'], 'update-request') if event.event_type == EVENT]
    s = setup(tmp_path, monkeypatch, during)
    try:
        with s.fabric.event_store.acquire_execution_lease(s.stream):
            s.delivery.scan_page()
        assert not notes(s)
        s.delivery.scan_page()
        s.delivery.scan_page()
        note, = notes(s)
        assert len(s.worker.requests) == 1
        turn = s.fabric.transcript(capsule_id='rocko')['turns'][0]
        assert turn['runtime_results'][0]['content'] == note.payload['content']
        assert turn['runtime_results'][0]['sequence'] > turn['assistant']['sequence']
        notice = json.loads(note.payload['content'])
        assert notice['permissions_changed'] is notice['instruction_authority'] is False
        assert quote_source(note) is None
        projected = project_harness_context((note,), max_bytes=8192)
        assert projected.messages[0].content.startswith(RUNTIME_RESULT_PREFIX)
        checkpoint = build_verified_context_checkpoint((note,), checkpoint_id='runtime-evidence', capsule_id='rocko',
            operation_id=None, parent_checkpoint_id=None, created_at_ns=note.occurred_at_ns + 1,
            trigger='high_watermark', summary='', max_projected_bytes=8192)
        assert checkpoint is not None
    finally:
        s.jobs.stop()
        _clear(s.broker)


def test_append_before_marker_loss_restarts_once_and_foreign_origin_never_delivers(tmp_path, monkeypatch):
    s = setup(tmp_path, monkeypatch)
    try:
        row = submit(s)
        save = s.jobs.store.save
        failed = False
        def fail_once(*args, **kwargs):
            nonlocal failed
            if kwargs['command_id'].startswith('runtime-notice-recorded-') and not failed:
                failed = True
                raise OSError('lost receipt')
            return save(*args, **kwargs)
        monkeypatch.setattr(s.jobs.store, 'save', fail_once)
        s.delivery.scan_page()
        assert len(notes(s)) == 1
        restarted = RuntimeUpdateDelivery(s.workflow, s.jobs, None)
        restarted.scan_page()
        restarted.scan_page()
        assert len(notes(s)) == len(s.worker.requests) == 1
        assert s.jobs.status(row['job_id'])['chat_delivery_receipt']['event_hash'] == notes(s)[0].event_hash
        with pytest.raises(ValueError, match='saved owner'):
            s.jobs.submit('cli_update', owner_id='capsule/other', operation_id='foreign',
                component_ids=['cli.grok'], confirmed=True, origin=s.origin)
    finally:
        s.jobs.stop()
        _clear(s.broker)


def test_a_damaged_record_is_skipped_once_the_notice_is_delivered_and_stop_still_works(tmp_path, monkeypatch):
    import sqlite3
    import agent_rocko.runtime_update_delivery as delivery_module
    from agent_rocko.runtime_update_jobs import SCHEMA

    noted = []
    monkeypatch.setattr(delivery_module, 'note_failure',
                        lambda event, words, **fields: noted.append((event, fields.get('correlation'))))
    s = setup(tmp_path, monkeypatch)
    try:
        row = submit(s)
        # Sorted before the real job; a terminal record with a delivery origin, then damaged.
        s.jobs.store.create('runtime-update-0', {**{key: value for key, value in row.items()
                                                    if key not in {'revision', 'active'}}, 'job_id': 'runtime-update-0'},
                            document_schema=SCHEMA, document_schema_version=1, command_id='create-damaged')
        with sqlite3.connect(s.jobs.store.database_path) as connection:
            connection.execute('UPDATE job_documents SET current_sha256=? WHERE document_id=?', ('0' * 64, 'runtime-update-0'))
        connection.close()
        for _ in range(3):
            s.delivery.scan_page()
        note, = notes(s)
        assert json.loads(note.payload['content'])['job_id'] == row['job_id']
        assert noted == [('job_document.saved_record_damaged', {'document_id': 'runtime-update-0'})]
        assert not any(key[1] == 'runtime-update-0' for key in s.delivery._seen)
    finally:
        assert s.jobs.stop() == {'stopped': True, 'active_updates': 0}
        _clear(s.broker)


def test_stale_origin_job_gives_up_once_and_does_not_retry_forever(tmp_path, monkeypatch):
    import agent_rocko.runtime_update_delivery as delivery_module
    from agent_rocko.log_failure import failure_fields

    # Issue #11: 'runtime_update.*' must not falsely match 'time_up' inside 'run[time_up]date'.
    assert failure_fields(ValueError('stale'), code='runtime_update.notice_undeliverable')['failure']['kind'] == 'input'
    assert failure_fields(ValueError('stale'), code='runtime_update.notice_not_delivered')['failure']['kind'] == 'input'
    assert failure_fields(ValueError('timeout'), code='job.time_up')['failure']['kind'] == 'clock'

    noted = []
    monkeypatch.setattr(
        delivery_module,
        'note_failure',
        lambda event, words, **fields: noted.append((event, fields.get('kind'), fields.get('code'), fields.get('correlation'))),
    )
    s = setup(tmp_path, monkeypatch)
    try:
        stale_origin = {**s.origin, 'stream_id': 'session-stream-from-before-fresh-birth'}
        row = s.jobs.submit(
            'cli_update',
            owner_id='capsule/rocko',
            operation_id='stale-origin-job',
            component_ids=['cli.grok'],
            confirmed=True,
            origin=stale_origin,
        )
        finish(s.jobs, row['job_id'])
        # Multiple scans must only note the permanent give-up ONCE (no infinite retry loop).
        for _ in range(5):
            s.delivery.scan_page()
        assert noted == [(
            'runtime_update.delivery_given_up',
            'input',
            'runtime_update.notice_undeliverable',
            {'job_id': row['job_id']},
        )]
        assert len(s.delivery.failures) == 1
        assert not any(key[1] == row['job_id'] for key in s.delivery._seen)
        saved_row = s.jobs.store.load(row['job_id'])
        marker = saved_row.document.get('chat_delivery_refusal')
        assert isinstance(marker, dict) and marker.get('reason') == 'PermanentDeliveryError'
        assert len(marker.get('document_sha256', '')) == 64
        listed = [item for item in s.jobs.list()['jobs'] if item['job_id'] == row['job_id']]
        assert listed and 'chat_delivery_refusal' not in listed[0]

        # Fresh scanner after restart must stay completely quiet while document is unchanged.
        restarted = delivery_module.RuntimeUpdateDelivery(s.workflow, s.jobs, None)
        for _ in range(3):
            restarted.scan_page()
        assert len(noted) == 1 and not restarted.failures

        # Repairing the origin changes the document fingerprint, delivering once and clearing the marker.
        repaired = dict(saved_row.document)
        repaired['chat_delivery_origin'] = dict(s.origin)
        s.jobs.store.save(row['job_id'], repaired, expected_revision=saved_row.revision, command_id='repair-origin')
        restarted.scan_page()
        assert len(notes(s)) == 1
        final_row = s.jobs.store.load(row['job_id'])
        assert 'chat_delivery_refusal' not in final_row.document
        assert 'chat_delivery_receipt' in final_row.document
    finally:
        s.jobs.stop()
        _clear(s.broker)
