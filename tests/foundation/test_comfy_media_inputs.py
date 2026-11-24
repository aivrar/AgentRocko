"""Native media selectors, exact staging and output ancestry through AR."""
import copy
import hashlib

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.comfy_api import (
    ComfyPrivateApiClient, ComfyWorkflowValidationError,
    normalize_comfy_input_artifact_bindings,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_input_media import COMFY_INPUT_MEDIA
from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory
from agent_rocko.comfy_symbolic_compiler import compile_comfy_symbolic_plan, ComfyPlanCompilationError
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict

from .test_comfy_api import PNG, _server
from .test_comfy_symbolic_submission import _context
from .test_comfy_workflow_runtime import _MemoryInputStaging, _runtime


class MediaStaging(_MemoryInputStaging):
    relative_input_name = staticmethod(ComfySupervisorDirectory.relative_input_name)

    def stage_input(self, *, instance_id, generation, operation_id, sha256, size_bytes, chunks, suffix='.png'):
        content = b''.join(chunks)
        assert len(content) == size_bytes and hashlib.sha256(content).hexdigest() == sha256
        name = self.relative_input_name(operation_id, sha256, suffix=suffix)
        key = (instance_id, generation, name)
        created = key not in self.files
        if created:
            self.files[key] = content
            self.stage_calls += 1
        else:
            assert self.files[key] == content
        return name, created

    def cleanup_inputs(self, *, instance_id, generation, operation_id, sha256_values):
        self.cleanup_calls += 1
        for digest in sha256_values:
            for suffix, _ in COMFY_INPUT_MEDIA.values():
                self.files.pop((instance_id, generation,
                    self.relative_input_name(operation_id, digest, suffix=suffix)), None)


def schema(node, field, kind):
    return {node: {'input': {'required': {field: [['already-there'], {}]}},
                  'output': [kind], 'output_name': [kind]},
            'SaveImage': {'input': {'required': {'images': [kind, {}]}},
                          'output': [], 'output_node': True}}


# Header fixtures qualify the staging boundary, not actual codec decoding.
CASES = [
    ('LoadImage', 'image', 'IMAGE', 'image/jpeg', b'\xff\xd8\xff\xe0fixture\xff\xd9'),
    ('LoadImage', 'image', 'IMAGE', 'image/webp', b'RIFFxxxxWEBPfixture'),
    ('LoadImage', 'image', 'IMAGE', 'image/gif', b'GIF89afixture'),
    ('LoadAudio', 'audio', 'AUDIO', 'audio/wav', b'RIFFxxxxWAVEfixture'),
    ('LoadAudio', 'audio', 'AUDIO', 'audio/flac', b'fLaCfixture'),
    ('LoadAudio', 'audio', 'AUDIO', 'audio/mpeg', b'ID3fixture'),
    ('LoadAudio', 'audio', 'AUDIO', 'audio/ogg', b'OggSfixture'),
    ('LoadVideo', 'file', 'VIDEO', 'video/mp4', b'\x00\x00\x00\x18ftypisomfixture'),
    ('LoadVideo', 'file', 'VIDEO', 'video/webm', b'\x1aE\xdf\xa3fixture'),
    ('LoadAudio', 'audio', 'AUDIO', 'video/mp4', b'\x00\x00\x00\x18ftypisomfixture'),
]


@pytest.mark.parametrize('node,field,kind,mime,content', CASES)
def test_symbolic_media_submission_stages_once_replays_and_retains_parent(tmp_path, monkeypatch, node, field, kind, mime, content):
    with _server() as (state, port):
        staging = MediaStaging()
        runtime, _ = _runtime(tmp_path, port, input_staging=staging)
        source = runtime.artifact_store.put_bytes(content, media_type=mime, producer='test')
        nodes = schema(node, field, kind)
        monkeypatch.setattr(ComfyPrivateApiClient, 'object_info', lambda _self: nodes)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        plan = {'nodes': [{'key': 'source', 'class': node, 'params': {field: source.artifact_id}},
                          {'key': 'save', 'class': 'SaveImage', 'params': {}}],
                'connections': [{'from': f'source.{kind}', 'to': 'save.images'}]}
        args = dict(action='submit', plan=plan, operation_id='media-bound', idempotency_key='media-bound',
                    input_artifacts=[dict(artifact_id=source.artifact_id, node_id='1', input_name=field)])
        relative = staging.relative_input_name('media-bound', source.sha256, suffix=COMFY_INPUT_MEDIA[mime][0])
        state.expected_prompt = {'1': {'class_type': node, 'inputs': {field: relative}},
                                 '2': {'class_type': 'SaveImage', 'inputs': {'images': ['1', 0]}}}
        result = registry.invoke('comfy.workflows', _context(), args)
        assert result.ok, result.as_dict()
        assert state.prompt_count == staging.stage_calls == 1
        assert list(staging.files.values()) == [content]
        assert registry.invoke('comfy.workflows', _context(), args).result == result.result
        assert state.prompt_count == staging.stage_calls == 1
        doc = runtime.operation_store.load('media-bound').document
        state.history[doc['prompt_id']] = {'status': {'completed': True},
            'outputs': {'2': {'images': [{'filename': 'fixture.png', 'subfolder': '', 'type': 'output'}]}}}
        complete = runtime.refresh('media-bound')
        assert complete.state == 'completed'
        manifest = runtime.artifact_store.verify('sha256:' + hashlib.sha256(PNG).hexdigest())
        assert manifest.parent_artifact_ids == (source.artifact_id,)
        assert not staging.files and staging.cleanup_calls == 1
        assert runtime.artifact_store.references(source.artifact_id) == ()


@pytest.mark.parametrize('node,field,kind', [('LoadAudio', 'audio', 'AUDIO'), ('LoadVideo', 'file', 'VIDEO')])
def test_missing_media_binding_refuses_before_staging_or_network(tmp_path, monkeypatch, node, field, kind):
    runtime, _ = _runtime(tmp_path, 1, input_staging=MediaStaging())
    source = 'sha256:' + 'a' * 64
    def no_effect(*_args, **_kwargs):
        pytest.fail('input must refuse before upstream or admission')
    monkeypatch.setattr(runtime, '_admit_resource_lease', no_effect)
    monkeypatch.setattr(runtime.instances, 'resolve', no_effect)
    with pytest.raises(ComfyWorkflowValidationError, match='input_artifacts'):
        runtime.submit({'1': {'class_type': node, 'inputs': {field: source}}},
            operation_id='unbound-media', owner_id='operator-one', idempotency_key='unbound-media')
    assert not runtime.input_staging.files


@pytest.mark.parametrize('mime,content,node,field', [
    ('image/jpeg', PNG, 'LoadImage', 'image'),
    ('audio/wav', b'RIFFxxxxWEBPfixture', 'LoadAudio', 'audio'),
    ('video/mp4', b'not-video', 'LoadVideo', 'file'),
    ('image/png', PNG, 'LoadVideo', 'file'),
    ('application/octet-stream', b'anything', 'LoadAudio', 'audio'),
])
def test_invalid_or_wrong_family_refuses_before_effects(tmp_path, monkeypatch, mime, content, node, field):
    staging = MediaStaging()
    runtime, _ = _runtime(tmp_path, 1, input_staging=staging)
    source = runtime.artifact_store.put_bytes(content, media_type=mime, producer='test')
    monkeypatch.setattr(runtime.instances, 'resolve', lambda *_: pytest.fail('invalid input reached upstream'))
    with pytest.raises(ComfyWorkflowConflict):
        runtime.submit({'1': {'class_type': node, 'inputs': {field: source.artifact_id}}},
            operation_id='bad-media', owner_id='operator-one', idempotency_key='bad-media',
            input_artifacts=[dict(artifact_id=source.artifact_id, node_id='1', input_name=field)])
    assert staging.stage_calls == 0
    assert runtime.artifact_store.references(source.artifact_id) == ()


def test_loader_field_mismatch_and_extension_metadata_do_not_grant_bypass():
    identity = 'sha256:' + 'a' * 64
    graph = {'1': {'class_type': 'LoadVideo', 'inputs': {'image': identity}}}
    with pytest.raises(ComfyWorkflowValidationError, match='exact field'):
        normalize_comfy_input_artifact_bindings(graph, [dict(artifact_id=identity, node_id='1', input_name='image')])
    plan = {'nodes': [{'key': 'source', 'class': 'OtherLoader', 'params': {'audio': identity}},
                      {'key': 'save', 'class': 'SaveImage', 'params': {}}],
            'connections': [{'from': 'source.AUDIO', 'to': 'save.images'}]}
    info = schema('OtherLoader', 'audio', 'AUDIO')
    before = copy.deepcopy(info)
    with pytest.raises(ComfyPlanCompilationError):
        compile_comfy_symbolic_plan(plan, info)
    assert info == before


@pytest.mark.parametrize('suffix', ['../escape', '.exe', '.png/other', '.PNG'])
def test_staging_filename_rejects_arbitrary_extensions(suffix):
    with pytest.raises(ValueError, match='suffix'):
        ComfySupervisorDirectory.relative_input_name('media-input', 'a' * 64, suffix=suffix)
