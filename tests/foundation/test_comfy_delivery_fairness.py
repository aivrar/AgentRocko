"""Durable late jobs and busy work cannot starve accepted native output."""
import threading

from agent_rocko.comfy_completion_delivery import ComfyCompletionDelivery
from agent_rocko.comfy_workflow_runtime import _SUBMISSION_FENCES
from agent_rocko.contract_spine.json_value import thaw_json_value
from .test_comfy_api import _server
from .test_comfy_completion_delivery import setup, complete, notes
from .test_orchestration_workflow_runtime import _clear


def test_late_durable_enrollment_without_track_is_discovered_after_empty_restore(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch, enrolled=False)
        try:
            s.delivery.scan_page()
            row = s.comfy.operation_store.load('native-one')
            document = thaw_json_value(row.document)
            document['donor_provenance']['chat_delivery_origin'] = s.origin
            s.comfy.operation_store.save(row.document_id, document, expected_revision=row.revision, command_id='late-enrollment')
            complete(state)
            for _ in range(3):
                s.delivery.scan_page()
            assert len(notes(s)) == 1 and state.prompt_count == 1
        finally:
            _clear(s.broker)


def test_128_valid_unfinished_jobs_cannot_starve_a_later_ready_job(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            row = s.comfy.operation_store.load('native-one')
            for index in range(130):
                document = thaw_json_value(row.document)
                identity = f'aaa-unfinished-{index:03d}'
                document.update(operation_id=identity, job_id='comfy:'+identity, prompt_id=f'pending-{index}')
                s.comfy.operation_store.create(identity, document, document_schema=row.document_schema, document_schema_version=row.document_schema_version, command_id=identity)
            delivery = ComfyCompletionDelivery(s.workflow, s.comfy)
            original = delivery._deliver
            monkeypatch.setattr(delivery, '_deliver', lambda row, **kwargs: original(row, **kwargs) if row.document_id == 'native-one' else False)
            complete(state)
            for _ in range(45):
                delivery.scan_page()
                assert len(delivery._pending) <= 128
            assert len(notes(s)) == 1 and state.prompt_count == 1
        finally:
            _clear(s.broker)


def test_a_delivered_job_is_not_checked_again_until_its_document_changes(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            complete(state)
            for _ in range(3):
                s.delivery.scan_page()
            assert len(notes(s)) == 1
            checked = []
            deliver = s.delivery._deliver
            monkeypatch.setattr(s.delivery, '_deliver', lambda row, **kwargs: checked.append(row.revision) or deliver(row, **kwargs))
            for _ in range(3):
                s.delivery.scan_page()
            assert checked == []
            row = s.comfy.operation_store.load('native-one')
            s.comfy.operation_store.save(row.document_id, thaw_json_value(row.document), expected_revision=row.revision,
                command_id='touch')
            s.delivery.scan_page()
            assert checked == [row.revision + 1] and len(notes(s)) == 1
        finally:
            _clear(s.broker)


def test_held_operation_fence_defers_without_blocking_other_delivery(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            complete(state)
            finished = threading.Event()
            def scan():
                try:
                    s.delivery.scan_page()
                finally:
                    finished.set()
            with _SUBMISSION_FENCES.hold('native-one'):
                thread = threading.Thread(target=scan, daemon=True)
                thread.start()
                before_release = finished.wait(1)
            thread.join(2)
            assert before_release and not thread.is_alive()
            assert not notes(s)
            s.delivery.scan_page()
            assert len(notes(s)) == 1 and state.prompt_count == 1
        finally:
            _clear(s.broker)


def test_a_damaged_record_is_skipped_once_and_later_notices_are_still_delivered(tmp_path, monkeypatch):
    import sqlite3
    import agent_rocko.comfy_completion_delivery as delivery_module

    noted = []
    monkeypatch.setattr(delivery_module, 'note_failure',
                        lambda event, words, **fields: noted.append((event, fields.get('correlation'))))
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            row = s.comfy.operation_store.load('native-one')
            # Sorted before the real job, on the same scanner page.
            for identity in ('aaa-damaged', 'aab-other'):
                document = thaw_json_value(row.document)
                document.update(operation_id=identity, job_id='comfy:'+identity, prompt_id='pending-'+identity)
                s.comfy.operation_store.create(identity, document, document_schema=row.document_schema,
                    document_schema_version=row.document_schema_version, command_id=identity)
            with sqlite3.connect(s.comfy.operation_store.database_path) as connection:
                connection.execute('UPDATE job_documents SET current_sha256=? WHERE document_id=?', ('0'*64, 'aaa-damaged'))
            connection.close()
            delivery = ComfyCompletionDelivery(s.workflow, s.comfy)
            original = delivery._deliver
            monkeypatch.setattr(delivery, '_deliver', lambda row, **kwargs: original(row, **kwargs) if row.document_id == 'native-one' else False)
            complete(state)
            for _ in range(4):
                delivery.scan_page()
            assert len(notes(s)) == 1 and state.prompt_count == 1
            assert 'aaa-damaged' not in delivery._pending and 'aaa-damaged' not in delivery._settled
            assert [entry for entry in noted if entry[0] == 'job_document.saved_record_damaged'] == [
                ('job_document.saved_record_damaged', {'document_id': 'aaa-damaged'})]
        finally:
            _clear(s.broker)
