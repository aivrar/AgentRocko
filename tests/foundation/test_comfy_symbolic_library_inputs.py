"""Library PNG references survive symbolic compilation and keep owned staging."""
import copy

import pytest

from agent_rocko.application_services import build_application_service_registry
from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_symbolic_compiler import ComfyPlanCompilationError, compile_comfy_symbolic_plan

from .test_comfy_api import PNG, _server
from .test_comfy_symbolic_submission import _context
from .test_comfy_workflow_runtime import _MemoryInputStaging, _runtime


ARTIFACT = 'sha256:' + 'a' * 64


def _schema(node_type='LoadImage', filenames=None):
    output = 'MASK' if node_type == 'LoadImageMask' else 'IMAGE'
    return {
        node_type: {
            'input': {'required': {'image': [filenames or ['existing.png'], {'image_upload': True}]}},
            'output': [output], 'output_name': [output],
        },
        'SaveImage': {'input': {'required': {'images': [output, {}]}}, 'output': [], 'output_node': True},
    }


def _plan(value=ARTIFACT, node_type='LoadImage'):
    output = 'MASK' if node_type == 'LoadImageMask' else 'IMAGE'
    return {
        'nodes': [{'key': 'source', 'class': node_type, 'params': {'image': value}},
                  {'key': 'save', 'class': 'SaveImage', 'params': {}}],
        'connections': [{'from': 'source.'+output, 'to': 'save.images'}],
    }


@pytest.mark.parametrize('node_type', ['LoadImage', 'LoadImageMask'])
def test_library_reference_compiles_even_when_native_image_choices_are_not_empty(node_type):
    schema = _schema(node_type)
    before = copy.deepcopy(schema)
    result = compile_comfy_symbolic_plan(_plan(node_type=node_type), schema)
    assert result['workflow']['1']['inputs']['image'] == ARTIFACT
    assert result['report']['id_map']['source'] == '1'
    assert schema == before


@pytest.mark.parametrize('value', ['sha256:not-a-digest', 'unlisted.png'])
def test_malformed_reference_and_unknown_native_filename_still_fail(value):
    with pytest.raises(ComfyPlanCompilationError):
        compile_comfy_symbolic_plan(_plan(value), _schema())


def test_image_upload_metadata_on_unrelated_node_does_not_bypass_enum():
    with pytest.raises(ComfyPlanCompilationError):
        compile_comfy_symbolic_plan(_plan(node_type='OtherLoader'), _schema('OtherLoader'))
    result = compile_comfy_symbolic_plan(_plan('existing.png'), _schema())
    assert result['workflow']['1']['inputs']['image'] == 'existing.png'


def test_symbolic_library_submission_requires_binding_and_stages_exact_png_once(tmp_path, monkeypatch):
    with _server() as (state, port):
        staging = _MemoryInputStaging()
        runtime, _ = _runtime(tmp_path, port, input_staging=staging)
        artifact = runtime.artifact_store.put_bytes(PNG, media_type='image/png', producer='test')
        monkeypatch.setattr(ComfyPrivateApiClient, 'object_info',
            lambda _self: _schema(filenames=['existing.png']+[key[2] for key in staging.files]))
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        request = dict(action='submit', plan=_plan(artifact.artifact_id), operation_id='library-plan',
            idempotency_key='library-plan')
        denied = registry.invoke('comfy.workflows', _context(), request)
        assert not denied.ok and state.prompt_count == 0 and staging.stage_calls == 0
        request.update(operation_id='library-plan-bound', idempotency_key='library-plan-bound',
            input_artifacts=[dict(artifact_id=artifact.artifact_id, node_id='1', input_name='image')])
        relative = staging.relative_input_name('library-plan-bound', artifact.sha256)
        state.expected_prompt = {'1': {'class_type': 'LoadImage', 'inputs': {'image': relative}},
                                 '2': {'class_type': 'SaveImage', 'inputs': {'images': ['1', 0]}}}
        result = registry.invoke('comfy.workflows', _context(), request)
        assert result.ok, result.as_dict()
        assert state.prompt_count == staging.stage_calls == 1
        assert list(staging.files.values()) == [PNG]
        assert registry.invoke('comfy.workflows', _context(), request).result == result.result
        assert state.prompt_count == staging.stage_calls == 1
        document = runtime.operation_store.load('library-plan-bound').document
        assert document['donor_provenance']['input_artifacts'][0]['artifact_id'] == artifact.artifact_id
        state.history[document['prompt_id']] = {'status': {'completed': True}, 'outputs': {}}
        assert runtime.refresh('library-plan-bound').state == 'completed'
        assert not staging.files and staging.cleanup_calls == 1
        assert runtime.artifact_store.references(artifact.artifact_id) == ()
