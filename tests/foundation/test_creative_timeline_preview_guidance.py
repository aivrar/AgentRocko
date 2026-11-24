"""New grants guide previews through the existing non-effecting editor tool."""
import json
import time

import pytest

from agent_rocko.application_services import (
    ApplicationServiceRegistry, declare_application_service_catalog,
    load_application_service_catalog,
)
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.task_execution_authorization import _context_text
from .test_creative_video_finish_examples import example
from .test_vme_application_services import _insert_audio_clip, _runtime


def test_new_recipe_distinguishes_timeline_preview_from_apply():
    text = _context_text(32, 7)
    assert 'application.vme.timeline.observe action=preview' in text
    assert 'application.vme.timeline action=apply' in text
    assert 'timeline clip id' in text
    assert 'application.vme.timeline.observe' not in _context_text(32, 6)


def test_guided_native_preview_needs_no_approval_and_cannot_apply(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _insert_audio_clip(projects, artifacts, bindings, context)
    services = ApplicationServiceRegistry()
    declare_application_service_catalog(services, load_application_service_catalog())
    for binding in bindings.values():
        services.bind(binding.capability_id, binding.handler, binding.status_provider,
                      binding.stream_handler)
    services.freeze()
    registry = default_mediated_tool_registry(application_tool_catalog=
        application_service_tool_catalog(services, principal_id='capsule/rocko',
                                         discovery_version=60))
    tool = registry.resolve('application.vme.timeline.observe', '1.0.0')
    assert tool.definition.effect == 'read_only'
    assert tool.definition.approval_required is False
    before = projects.load_current()
    payload = example('vme-timeline-normalize-music')
    payload.pop('expected_revision')
    payload.update(action='preview', project={'kind': 'current'},
                   expected_change_token=before['change_token'])
    payload['command']['commands'][0]['clip_id'] = 'beat-audio-clip'
    payload['command']['commands'][1]['track'] = 1
    mediated = MediatedToolContext(workspace_root=tmp_path, operation_id='read-op',
        workload_id='read-work', invocation_id='preview', lease_id='lease',
        fencing_token=1, started_at_ns=time.time_ns())
    tool.handler(mediated, {'payload_json': json.dumps(payload)})
    assert projects.load_current() == before
    with pytest.raises(Exception, match='action|unsupported|allowed|scope'):
        tool.handler(mediated, {'payload_json': json.dumps({**payload, 'action': 'apply'})})
    assert projects.load_current() == before
