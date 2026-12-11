"""Accepted native work is collected once and reaches its exact original chat."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.application_services import ApplicationPrincipal
from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_completion_delivery import ComfyCompletionDelivery
from agent_rocko.contract_spine.json_value import thaw_json_value
from agent_rocko.harness_event_store import session_stream_id
from agent_rocko.orchestration_workflow import OrchestrationWorkflowController
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from agent_rocko.render_completion_delivery import MEDIA_EVENT
from .test_comfy_api import WORKFLOW, _server
from .test_comfy_workflow_runtime import _runtime, _assert_no_artifact_residue
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric
from .test_orchestration_workflow_runtime import _clear
from .test_workflow_completion_delivery import _execution_context


def setup(tmp_path, port, monkeypatch, *, during=None, enrolled=True):
    worker = _ToolExecutor((('Native creative work accepted.', ()),))
    fabric, broker, _ = _mediated_chat_fabric(tmp_path/'chat', worker)
    workflow = BoundedWorkflowRuntime(OrchestrationWorkflowController(fabric))
    comfy, _ = _runtime(tmp_path/'comfy', port)
    delivery = ComfyCompletionDelivery(workflow, comfy)
    workflow.delivery.bind_comfy_completion(delivery)
    bindings = build_comfy_application_service_bindings(comfy, completion_delivery=delivery)
    binding = next(b for b in bindings if b.capability_id == 'comfy.workflows')
    s = SimpleNamespace(worker=worker, fabric=fabric, broker=broker, workflow=workflow,
                        comfy=comfy, delivery=delivery, binding=binding)
    original = worker.execute

    def execute(request, **kwargs):
        s.context = replace(_execution_context(s, request),
            principal=ApplicationPrincipal.internal('capsule/rocko', ('comfy:manage',)))
        s.origin = delivery.origin(s.context)
        if enrolled:
            binding.handler(s.context, {'action':'submit', 'workflow':WORKFLOW,
                'operation_id':'native-one', 'idempotency_key':'native-request'})
        else:
            comfy.submit(WORKFLOW, operation_id='native-one', owner_id='capsule/rocko',
                idempotency_key='native-request')
        if during:
            during(s)
        return original(request, **kwargs)

    monkeypatch.setattr(worker, 'execute', execute)
    fabric.chat(capsule_id='rocko', request_id='native-request', prompt='Make and save a tiny native picture.')
    s.stream = session_stream_id(fabric._chat_capsule('rocko').session)
    return s


def complete(state):
    state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {
        '2': {'images': [{'filename': 'result.png', 'subfolder': '', 'type': 'output'}]}}}


def notes(s):
    return [e for e in s.fabric.event_store.read_correlation(s.stream, 'native-request') if e.event_type == MEDIA_EVENT]


def test_restart_scan_collects_without_wake_hint_and_notifies_once_after_foreground_release(tmp_path, monkeypatch):
    with _server() as (state, port):
        complete(state)

        def during(s):
            s.delivery.scan_page()
            assert s.comfy.operation_store.load('native-one').document['state'] == 'completed'
            assert not any(e.event_type == MEDIA_EVENT for e in s.fabric.event_store.read_correlation(
                s.origin['stream_id'], 'native-request'))

        s = setup(tmp_path, port, monkeypatch, during=during)
        try:
            with s.fabric.event_store.acquire_execution_lease(s.stream):
                s.delivery.scan_page()
            assert not notes(s)
            s.delivery.scan_page()
            s.delivery.scan_page()
            assert len(notes(s)) == 1 and state.prompt_count == len(s.worker.requests) == 1
            value = json.loads(notes(s)[0].payload['content'])
            row = s.comfy.operation_store.load('native-one')
            assert value['artifact_ids'] == row.document['artifact_ids'] and value['output_count'] == 1
            assert s.comfy.artifact_store.get(value['output_artifact_id']) is not None
            assert s.fabric.transcript(capsule_id='rocko')['turns'][0]['media_results'][0]['content'] == notes(s)[0].payload['content']
            assert value['review_status'] == 'not_verified_by_this_notice'
        finally:
            _clear(s.broker)


def test_append_before_marker_interruption_and_later_media_cleanup_do_not_duplicate_or_rerun(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            complete(state)
            save = s.comfy.operation_store.save

            def lost(*args, **kwargs):
                if kwargs['command_id'].startswith('comfy-notice-recorded-'):
                    raise OSError('Crash after chat notice before local marker')
                return save(*args, **kwargs)

            monkeypatch.setattr(s.comfy.operation_store, 'save', lost)
            s.delivery.scan_page()
            assert len(notes(s)) == 1
            monkeypatch.setattr(s.comfy.operation_store, 'save', save)
            state.history.clear()
            restarted = ComfyCompletionDelivery(s.workflow, s.comfy)
            restarted.scan_page()
            assert len(notes(s)) == 1 and state.prompt_count == 1
            monkeypatch.setattr(s.comfy.artifact_store, 'get', lambda _id: None)
            cleaned = ComfyCompletionDelivery(s.workflow, s.comfy)
            cleaned.scan_page()
            assert not cleaned._pending and not cleaned.failures and len(notes(s)) == 1
        finally:
            _clear(s.broker)


def test_manual_unenrolled_jobs_keep_existing_collect_behavior(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch, enrolled=False)
        try:
            complete(state)
            s.delivery.scan_page()
            assert s.comfy.operation_store.load('native-one').document['state'] != 'completed'
            assert not notes(s)
            _assert_no_artifact_residue(s.comfy)
            assert s.comfy.refresh('native-one').state == 'completed'
        finally:
            _clear(s.broker)


def test_invalid_origin_is_refused_before_submit_or_background_output_access(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            complete(state)
            with pytest.raises(ValueError):
                s.comfy.submit(WORKFLOW, operation_id='foreign', owner_id='capsule/other',
                    idempotency_key='foreign', chat_delivery_origin=s.origin)
            row = s.comfy.operation_store.load('native-one')
            bad = thaw_json_value(row.document)
            bad['donor_provenance']['chat_delivery_origin']['stream_id'] = 'foreign-stream'
            s.comfy.operation_store.save(row.document_id, bad, expected_revision=row.revision, command_id='corrupt-origin')
            s.delivery.scan_page()
            assert not notes(s) and state.prompt_count == 1
            _assert_no_artifact_residue(s.comfy)
        finally:
            _clear(s.broker)


def test_shutdown_during_stream_rolls_back_and_restart_collects_original_prompt(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            complete(state)
            stream = ComfyPrivateApiClient.stream_output

            def stop_before_write(client, *args, **kwargs):
                s.workflow.delivery._stop.set()
                return stream(client, *args, **kwargs)

            monkeypatch.setattr(ComfyPrivateApiClient, 'stream_output', stop_before_write)
            s.delivery.scan_page()
            assert not notes(s)
            _assert_no_artifact_residue(s.comfy)
            s.workflow.delivery._stop.clear()
            monkeypatch.setattr(ComfyPrivateApiClient, 'stream_output', stream)
            s.delivery.scan_page()
            assert len(notes(s)) == 1 and state.prompt_count == 1
        finally:
            _clear(s.broker)


def test_replaying_an_existing_job_never_enrolls_a_new_conversation(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            another = dict(s.origin, request_id='later-request')
            s.comfy.submit(WORKFLOW, operation_id='native-one', owner_id='capsule/rocko',
                idempotency_key='native-request', chat_delivery_origin=another)
            row = s.comfy.operation_store.load('native-one')
            assert thaw_json_value(row.document['donor_provenance']['chat_delivery_origin']) == s.origin
            assert state.prompt_count == 1
        finally:
            _clear(s.broker)


def test_many_malformed_origins_cannot_starve_a_later_accepted_job(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            row = s.comfy.operation_store.load('native-one')
            for index in range(130):
                bad = thaw_json_value(row.document)
                identity = f'aaa-bad-{index:03d}'
                bad.update(operation_id=identity, job_id='comfy:'+identity)
                bad['donor_provenance']['chat_delivery_origin'] = {'not': 'an origin'}
                s.comfy.operation_store.create(identity, bad, document_schema=row.document_schema,
                    document_schema_version=row.document_schema_version, command_id=identity)
            complete(state)
            for _ in range(20):
                s.delivery.scan_page()
            assert len(notes(s)) == 1 and state.prompt_count == 1 and not s.delivery._pending
        finally:
            _clear(s.broker)


def test_a_notice_marker_cannot_hide_a_changed_native_prompt_identity(tmp_path, monkeypatch):
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            complete(state)
            s.delivery.scan_page()
            assert len(notes(s)) == 1
            row = s.comfy.operation_store.load('native-one')
            changed = thaw_json_value(row.document)
            changed['prompt_id'] = 'another-native-prompt'
            s.comfy.operation_store.save(row.document_id, changed, expected_revision=row.revision,
                command_id='changed-native-identity')
            restarted = ComfyCompletionDelivery(s.workflow, s.comfy)
            restarted.scan_page()
            assert restarted.failures and not restarted._pending
            assert len(notes(s)) == state.prompt_count == 1
        finally:
            _clear(s.broker)


def test_refused_origin_persists_marker_survives_restart_and_retries_only_when_document_changes(tmp_path, monkeypatch):
    import agent_rocko.comfy_completion_delivery as mod

    warnings = []
    monkeypatch.setattr(mod, 'note_failure', lambda event, *a, **kw: warnings.append((event, kw.get('code'))))
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            complete(state)
            row = s.comfy.operation_store.load('native-one')
            bad = thaw_json_value(row.document)
            bad['donor_provenance']['chat_delivery_origin']['stream_id'] = 'stale-pre-birth-stream'
            s.comfy.operation_store.save(row.document_id, bad, expected_revision=row.revision,
                command_id='stale-origin')

            s.delivery.scan_page()
            s.delivery.scan_page()
            assert warnings == [('comfy.ready_notice_given_up', 'comfy.ready_notice_refused')]
            assert not s.delivery._pending and not notes(s)
            refused_row = s.comfy.operation_store.load('native-one')
            marker = refused_row.document['donor_provenance'].get('chat_delivery_refusal')
            assert isinstance(marker, dict) and marker.get('reason') == 'PermissionError'
            assert len(marker.get('document_sha256', '')) == 64

            restarted = ComfyCompletionDelivery(s.workflow, s.comfy)
            restarted.scan_page()
            restarted.scan_page()
            assert len(warnings) == 1
            assert not restarted.failures and not restarted._pending and not notes(s)

            repaired = thaw_json_value(refused_row.document)
            repaired['donor_provenance']['chat_delivery_origin'] = dict(s.origin)
            s.comfy.operation_store.save(refused_row.document_id, repaired, expected_revision=refused_row.revision,
                command_id='repair-origin')
            restarted.scan_page()
            assert len(notes(s)) == 1
            final_row = s.comfy.operation_store.load('native-one')
            assert 'chat_delivery_refusal' not in final_row.document['donor_provenance']
            assert 'chat_delivery_receipt' in final_row.document['donor_provenance']
        finally:
            _clear(s.broker)


def test_busy_lease_retries_without_recording_refusal_marker(tmp_path, monkeypatch):
    import agent_rocko.comfy_completion_delivery as mod

    warnings = []
    monkeypatch.setattr(mod, 'note_failure', lambda event, *a, **kw: warnings.append((event, kw.get('code'))))
    with _server() as (state, port):
        s = setup(tmp_path, port, monkeypatch)
        try:
            complete(state)
            with s.fabric.event_store.acquire_execution_lease(s.stream):
                s.delivery.scan_page()
            row = s.comfy.operation_store.load('native-one')
            assert 'chat_delivery_refusal' not in row.document['donor_provenance']
            assert not warnings and not notes(s)
            s.delivery.scan_page()
            assert len(notes(s)) == 1 and not warnings
        finally:
            _clear(s.broker)
