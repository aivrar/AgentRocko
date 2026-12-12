"""Known MIME aliases may reuse verified bytes, never rewrite immutable metadata."""
import copy

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_input_media import COMFY_INPUT_MEDIA
from agent_rocko.comfy_workflow_runtime import _qualify_input_media, ComfyWorkflowConflict
from agent_rocko.product_artifacts import ProductArtifactConflict

from .test_comfy_api import _server
from .test_comfy_media_inputs import MediaStaging
from .test_comfy_workflow_runtime import _runtime
from .test_vme_application_services import _runtime as vme_runtime, _media_ingress_payload


WAV = b'RIFFxxxxWAVEfixture'
PAIRS = [
    ('audio/opus', 'audio/ogg', b'OggSfixture'),
    ('audio/ogg', 'audio/opus', b'OggSfixture'),
    ('audio/wav', 'audio/x-wav', WAV),
    ('audio/x-wav', 'audio/wav', WAV),
    ('audio/x-flac', 'audio/flac', b'fLaCfixture'),
]


@pytest.mark.parametrize('stored,received,content', PAIRS + [('audio/mpeg', 'audio/ogg', b'OggSfixture')])
def test_comfy_alias_reuse_preserves_manifest_input_lineage_and_replay(tmp_path, monkeypatch, stored, received, content):
    with _server() as (state, port):
        runtime, _ = _runtime(tmp_path, port, input_staging=MediaStaging())
        store = runtime.artifact_store
        output = store.put_bytes(content, media_type=stored, producer='earlier-domain')
        source = store.put_bytes(WAV+b'input', media_type='audio/wav', producer='test')
        nodes = {'LoadAudio': {'input': {'required': {'audio': [['existing.wav'], {}]}},
                              'output': ['AUDIO']},
                 'SaveAudio': {'input': {'required': {'audio': ['AUDIO', {}]}},
                               'output': [], 'output_node': True}}
        monkeypatch.setattr(ComfyPrivateApiClient, 'object_info', lambda _self: nodes)
        graph = {'1': {'class_type': 'LoadAudio', 'inputs': {'audio': source.artifact_id}},
                 '2': {'class_type': 'SaveAudio', 'inputs': {'audio': ['1', 0]}}}
        state.expected_prompt = copy.deepcopy(graph)
        state.expected_prompt['1']['inputs']['audio'] = runtime.input_staging.relative_input_name(
            'alias-job', source.sha256, suffix='.wav')
        runtime.submit(graph, operation_id='alias-job', owner_id='operator-one', idempotency_key='alias-job',
            input_artifacts=[dict(artifact_id=source.artifact_id, node_id='1', input_name='audio')])
        state.view_content, state.view_media_type = content, received
        state.history['prompt-runtime'] = {'status': {'completed': True}, 'outputs': {
            '2': {'audio': [{'filename': 'output.audio', 'subfolder': '', 'type': 'output'}]}}}
        if stored == 'audio/mpeg':
            with pytest.raises(ProductArtifactConflict, match='incompatible artifact metadata'):
                runtime.refresh('alias-job')
            assert store.verify(output.artifact_id) == output
            assert store.references(output.artifact_id) == ()
            return
        done = runtime.refresh('alias-job')
        assert done.state == 'completed'
        assert store.verify(output.artifact_id) == output
        assert done.final_receipt['artifact_ids'] == [output.artifact_id]
        assert len(store.references(output.artifact_id)) == 1
        assert [r.purpose for r in store.references(source.artifact_id)] == ['comfy.input_lineage']
        assert not runtime.input_staging.files
        assert runtime.refresh('alias-job').final_receipt == done.final_receipt
        assert state.prompt_count == 1


@pytest.mark.parametrize('stored,received,content', PAIRS)
def test_vme_alias_ingress_reuses_exact_manifest_and_saved_reply(tmp_path, stored, received, content):
    projects, artifacts, _, bindings, context = vme_runtime(tmp_path)
    original = artifacts.put_bytes(content, media_type=stored, producer='comfyui')
    payload = _media_ingress_payload(projects, content)
    payload.update(media_type=received, display_name='sound', media_id='sound')
    handler = bindings['vme.timeline'].handler
    first = handler(context, payload)
    assert handler(context, payload) == first
    assert first['media']['media_type'] == stored
    assert artifacts.verify(original.artifact_id) == original
    refs = artifacts.references(original.artifact_id)
    assert [r.purpose for r in refs if r.purpose == "vme-media"] == ["vme-media"]
    assert [r.purpose for r in refs if r.purpose == "person-import"] == ["person-import"]


@pytest.mark.parametrize('valid', [True, False])
def test_flac_alias_input_checks_signature_and_suffix(tmp_path, valid):
    runtime, _ = _runtime(tmp_path, 1)
    manifest = runtime.artifact_store.put_bytes(b'fLaCfixture' if valid else b'OggSwrong',
        media_type='audio/x-flac', producer='vme')
    if valid:
        assert _qualify_input_media(runtime.artifact_store, manifest.artifact_id) == manifest
        assert COMFY_INPUT_MEDIA['audio/x-flac'] == ('.flac', 'audio')
    else:
        with pytest.raises(ComfyWorkflowConflict, match='signature'):
            _qualify_input_media(runtime.artifact_store, manifest.artifact_id)


def test_vme_non_alias_collision_still_refuses_without_project_mutation(tmp_path):
    projects, artifacts, _, bindings, context = vme_runtime(tmp_path)
    original = artifacts.put_bytes(b'OggSfixture', media_type='audio/mpeg', producer='earlier')
    payload = _media_ingress_payload(projects, b'OggSfixture')
    payload.update(media_type='audio/ogg', display_name='sound', media_id='sound')
    with pytest.raises(ApplicationServiceError) as caught:
        bindings['vme.timeline'].handler(context, payload)
    assert caught.value.code == 'vme.artifact_conflict'
    assert not projects.load_current()['project']['media_bin']
    assert artifacts.verify(original.artifact_id) == original
    assert artifacts.references(original.artifact_id) == ()
