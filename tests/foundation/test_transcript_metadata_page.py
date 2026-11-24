"""Long chats remain inspectable without putting full messages in model tools."""
import json

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.mediated_application_services import _bounded_tool_result
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_orchestrator_fabric import ROOT, _capacity_fabric


def test_metadata_pages_preserve_exact_turns_cursors_and_full_content(tmp_path):
    fabric, worker = _capacity_fabric(tmp_path)
    worker.output = 'PRIVATE_ASSISTANT_BODY_' + 'A'*40000
    for i in range(10):
        fabric.chat(capsule_id='rocko', request_id=f'turn-{i}',
                    prompt='PRIVATE_USER_BODY_'+'U'*32000)
    full = fabric.transcript(capsule_id='rocko', limit=50)
    assert _bounded_tool_result({'ok': True, 'result': full})['status'] == 413
    requests_before = len(worker.requests)
    metadata = fabric.transcript(capsule_id='rocko', view='metadata', limit=100)
    assert metadata['view'] == 'metadata' and len(metadata['turns']) == 8
    assert [turn['request_id'] for turn in metadata['turns']] == [f'turn-{i}' for i in range(2, 10)]
    expected = [{**turn, 'input_kind': 'user', 'user': None, 'assistant': None} for turn in full['turns'][2:]]
    assert metadata['turns'] == expected
    encoded = json.dumps(metadata)
    assert 'PRIVATE_USER_BODY' not in encoded and 'PRIVATE_ASSISTANT_BODY' not in encoded
    assert _bounded_tool_result({'ok': True, 'result': metadata})['ok'] is True
    earlier = fabric.transcript(capsule_id='rocko', view='metadata',
        before_sequence=metadata['older_before_sequence'], limit=100)
    assert [turn['request_id'] for turn in earlier['turns']] == ['turn-0', 'turn-1']
    forward = fabric.transcript(capsule_id='rocko', view='metadata',
        after_sequence=earlier['turns'][-1]['last_sequence'], limit=100)
    assert [turn['request_id'] for turn in forward['turns']] == [f'turn-{i}' for i in range(2, 10)]
    schema = json.loads((ROOT/'contracts/product/orchestrator-chat-transcript.schema.json').read_text())
    Draft202012Validator(schema).validate(metadata)
    assert fabric.transcript(capsule_id='rocko', limit=50) == full
    assert len(worker.requests) == requests_before


def test_metadata_service_keeps_read_content_permission_and_strict_view(tmp_path):
    fabric, worker = _capacity_fabric(tmp_path)
    fabric.chat(capsule_id='rocko', request_id='saved', prompt='Private message')
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    def invoke(principal, **extra):
        return services.invoke('orchestrators.read', ApplicationServiceContext('metadata-read',
            ApplicationPrincipal.internal(principal, ('orchestrators:read',))),
            {'action': 'transcript', 'capsule_id': 'rocko', 'view': 'metadata', **extra})
    assert invoke('operator-one').status == 403
    assert invoke('user').as_dict()['result'] == fabric.transcript(capsule_id='rocko', view='metadata')
    for value in (False, 3, 'unknown'):
        assert invoke('user', view=value).status == 400
        with pytest.raises(ValueError):
            fabric.transcript(capsule_id='rocko', view=value)
    assert len(worker.requests) == 1


def test_metadata_omits_optional_content_and_fits_maximal_lifecycle_fields(tmp_path, monkeypatch):
    fabric, worker = _capacity_fabric(tmp_path)
    for i in range(8):
        fabric.chat(capsule_id='rocko', request_id=f'small-{i}', prompt='Small fixture')
    project = fabric._project_chat_turn
    def maximal(capsule, events):
        turn = project(capsule, events)
        # Conservative projection-size case: include mutually exclusive status
        # details together, maximal schema strings, and all optional bodies.
        return {**turn, 'user': None, 'request_id': 'r'*256,
            'result': {'observed_model': '\U0001f600'*512, 'finish_reason': 'f'*128,
                'usage': {name: 2**63-1 for name in ('prompt_tokens', 'completion_tokens', 'total_tokens')},
                'latency_ms': 1e100, 'time_to_first_token_ms': 1e100, 'response_sha256': 'a'*64},
            'pause': {'pause_id': 'p'*256, 'reason': '\U0001f600'*512, 'tool_id': 't'*128, 'action': 'a'*64},
            'failure': {'error_code': 'e'*256, 'error_type': 't'*256,
                        'expired_approval': {'tool_id': 't'*128, 'action': 'a'*64}},
            'notification': {'content': 'PRIVATE_NOTIFICATION'*3000},
            'saved_work': {'content': 'PRIVATE_RECOVERY'*3000},
            'media_results': [{'content': 'PRIVATE_MEDIA'*4000}]*16,
            'runtime_results': [{'content': 'PRIVATE_RUNTIME'*4000}]*16}
    monkeypatch.setattr(fabric, '_project_chat_turn', maximal)
    result = fabric.transcript(capsule_id='rocko', view='metadata', limit=100)
    assert len(result['turns']) == 8
    assert all(turn['input_kind'] == 'notification' for turn in result['turns'])
    assert 'PRIVATE_' not in json.dumps(result)
    assert _bounded_tool_result({'ok': True, 'status': 200, 'result': result})['status'] == 200
    assert len(worker.requests) == 8
