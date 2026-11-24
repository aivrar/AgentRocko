"""Lost producer admission responses still enroll the real completion observer."""
from types import SimpleNamespace

import pytest

from agent_rocko.creator_production import CreatorProductionRuntime, SCHEMA
from agent_rocko.job_document_store import DurableJobDocumentStore
from agent_rocko.vme_speech_plan import fingerprint
from .test_render_completion_delivery import _setup, _notes, _clean, _wait_terminal


@pytest.mark.parametrize('fault', ['admission_response', 'producer_state_save'])
def test_lost_producer_response_delivers_once_without_resume_or_restart(tmp_path, monkeypatch, fault):
    s = _setup(tmp_path / 'observer', monkeypatch)
    producer = None
    try:
        s.delivery.scan_page()
        assert s.delivery._restored and not s.delivery._pending
        selector = {'kind': 'named', 'name': 'Title'}
        current = s.render.project_loader(selector)
        review = {'project': selector, 'revision': current['revision'], 'change_token': current['change_token']}
        # Resume an already-prepared, reviewed project. Speech is unnecessary;
        # this test isolates delivery across actual durable render admission.
        speech = SimpleNamespace(_id=lambda x: x)
        authority = SimpleNamespace(artifacts=s.render.artifacts, load=s.render.project_loader)
        producer = CreatorProductionRuntime(authority, speech, s.render, DurableJobDocumentStore(tmp_path / 'production.sqlite3'))
        producer.completion_delivery = s.delivery
        row = producer.store.create('production:delivery-check', {'production_id': 'delivery-check',
            'owner_id': 'capsule/rocko', 'state': 'awaiting_review', 'stage': 'review', 'project': selector,
            'prepared': {'script_ids': [], 'document': current['project'], 'timeout_seconds': 20,
                'plan': {'production': {'shots': []}}, 'render': True, 'warnings': []},
            'receipts': {'project': {}, 'scripts_removed': {}}, 'failure': None,
            'approved_review': review, 'review': review, 'review_token': fingerprint(review),
            'chat_delivery_origin': s.origin}, document_schema=SCHEMA, document_schema_version=1,
            command_id='production:delivery-check:create')
        calls = []
        original = s.render.render

        def render(*args, **kwargs):
            calls.append(kwargs['operation_id'])
            result = original(*args, **kwargs)
            if fault == 'admission_response':
                raise OSError('Injected lost admission response')
            return result

        monkeypatch.setattr(s.render, 'render', render)
        if fault == 'producer_state_save':
            monkeypatch.setattr(producer, '_save_render_state', lambda *_args: (_ for _ in ()).throw(OSError('Injected save loss')))
        producer._launch(row, s.context)
        producer._thread.join(12)
        assert not producer._thread.is_alive()
        assert producer.status('delivery-check', 'capsule/rocko')['state'] == 'paused'
        assert len(calls) == 1
        result = _wait_terminal(s.render, calls[0])
        assert result['state'] == 'completed'
        s.delivery.scan_page()
        s.delivery.scan_page()
        assert len(_notes(s)) == 1
        assert len(s.worker.requests) == 1, 'Delivery does not start a model or renew authority'
    finally:
        if producer is not None:
            producer.shutdown()
        _clean(s)
