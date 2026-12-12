"""Keep actual failed-read diagnostics visible to the independent reviewer."""
from dataclasses import fields, replace
from types import SimpleNamespace

import pytest

from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.workflow_public_source_evidence import public_source_evidence
from .test_workflow_public_source_evidence import research, permissions, URL


@pytest.mark.parametrize('version', [7, 8])
def test_failed_read_detail_matches_worker_review_and_reconstruction(tmp_path, monkeypatch, version):
    with monkeypatch.context() as patch:
        patch.setattr('agent_rocko.orchestration_workflow.CURRENT_WORKFLOW_CONTEXT_VERSION', version)
        scenario, browser, calls = research(tmp_path, monkeypatch)
    original = scenario.worker.execute
    def execute(request, **kwargs):
        result = original(request, **kwargs)
        if len(calls) == 2:
            return replace(result, content='', finish_reason='tool_calls', tool_calls=(
                ModelToolCall('past-end', 'web_read_page', {'url': URL, 'start_char': 9000}),))
        return result
    scenario.worker.execute = execute
    result = scenario.run()
    assert result['status'] == 'accepted', result
    receipt = result['outputs']['wa']
    dep = scenario.reviewer.payloads[0]['dependencies'][0]
    bundle = dep['public_source_evidence']
    succeeded, failed = bundle['sources']
    assert succeeded['status'] == 'succeeded' and failed['status'] == 'failed'
    assert len(calls) == 3 and len(browser.urls) == 2
    assert any('Page offset is beyond the extracted text' in message.content
               for message in calls[-1].messages if message.role == 'tool')
    if version == 8:
        assert bundle['schema_version'] == 2
        assert 'Page offset is beyond the extracted text' in failed['failure_detail']
        stream = scenario.fabric._operation_authority(receipt['operation_id']).stream_id
        event = scenario.fabric.event_store.read_event_by_hash(stream, failed['terminal_event_hash'])
        assert failed['failure_detail'] == event.payload['failure_detail']
    else:
        assert bundle['schema_version'] == 1 and 'failure_detail' not in failed
    digest, rebuilt = public_source_evidence(scenario.fabric, receipt,
                                            include_failure_details=version == 8)
    assert rebuilt == bundle and digest == dep['artifact_sha256']
    # Exercise the separate completed-workflow citation reconstruction path.
    snapshot = scenario.controller._journal(scenario.workflow_id).snapshot()
    entry = snapshot['rounds'][0]
    saved = scenario.fabric.operation(entry['operation_id'])
    assert scenario.controller._suggestions(snapshot['config'], [(entry, saved)], strict=True)
    assert scenario.run()['status'] == 'accepted' and len(calls) == 3
    if version == 8:
        original_read = scenario.fabric.event_store.read_event_by_hash
        def malformed_detail(stream, digest):
            item = original_read(stream, digest)
            if item and item.event_hash == failed['terminal_event_hash']:
                return SimpleNamespace(**{**{f.name: getattr(item, f.name) for f in fields(item)},
                    'payload': {**item.payload, 'failure_detail': 'x' * 6001}})
            return item
        with monkeypatch.context() as patch:
            patch.setattr(scenario.fabric.event_store, 'read_event_by_hash', malformed_detail)
            from agent_rocko.mediated_tool_contracts import MediatedToolIndeterminate
            with pytest.raises((ValueError, MediatedToolIndeterminate), match='failed verification|failure detail is invalid'):
                public_source_evidence(scenario.fabric, receipt, include_failure_details=True)
    permissions._clear(scenario.broker)
