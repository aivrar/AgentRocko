"""A reused audio alias reaches its original chat once, without another model call."""
import copy
from dataclasses import replace

import pytest

from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_completion_delivery import ComfyCompletionDelivery
from . import test_comfy_completion_delivery as fixtures
from .test_comfy_api import _server
from .test_orchestration_workflow_runtime import _clear


@pytest.mark.parametrize('stored,received,content', [
    ('audio/opus', 'audio/ogg', b'OggSfixture'),
    ('audio/x-wav', 'audio/wav', b'RIFFxxxxWAVEfixture'),
    ('audio/x-flac', 'audio/flac', b'fLaCfixture'),
])
def test_verified_alias_completion_delivers_once_and_rejects_unrelated_label(
    tmp_path, monkeypatch, stored, received, content
):
    graph = {'1': {'class_type': 'EmptyAudio', 'inputs': {}},
             '2': {'class_type': 'SaveAudio', 'inputs': {'audio': ['1', 0]}}}
    schema = {'EmptyAudio': {'input': {'required': {}}, 'output': ['AUDIO']},
              'SaveAudio': {'input': {'required': {'audio': ['AUDIO', {}]}},
                            'output': [], 'output_node': True}}
    monkeypatch.setattr(fixtures, 'WORKFLOW', graph)
    monkeypatch.setattr(ComfyPrivateApiClient, 'object_info', lambda _: schema)
    with _server() as (state, port):
        state.expected_prompt = copy.deepcopy(graph)
        s = fixtures.setup(tmp_path, port, monkeypatch)
        try:
            original = s.comfy.artifact_store.put_bytes(content, media_type=stored, producer='earlier')
            state.view_content, state.view_media_type = content, received
            state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {
                '2': {'audio': [{'filename': 'output.audio', 'subfolder': '', 'type': 'output'}]}}}
            s.delivery.scan_page()
            assert not s.delivery.failures
            assert len(fixtures.notes(s)) == 1
            restarted = ComfyCompletionDelivery(s.workflow, s.comfy)
            restarted.scan_page()
            assert not restarted.failures and len(fixtures.notes(s)) == 1
            assert state.prompt_count == len(s.worker.requests) == 1
            assert s.comfy.artifact_store.verify(original.artifact_id) == original
            row = s.comfy.operation_store.load('native-one')
            get = s.comfy.artifact_store.get
            monkeypatch.setattr(s.comfy.artifact_store, 'get', lambda identity:
                replace(get(identity), media_type='audio/mpeg'))
            with pytest.raises(ValueError, match='differs from its artifact'):
                restarted._notice(row)
        finally:
            _clear(s.broker)
