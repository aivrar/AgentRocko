"""The native Opus header maps to verified Ogg, for both collection paths."""
import io
import pytest

from agent_rocko.artifact_archive import retention_plan
from agent_rocko.comfy_api import ComfyApiRequestError, ComfyOutputDescriptor
from agent_rocko.comfy_workflow_runtime import _qualify_input_media
from agent_rocko.comfy_input_media import COMFY_INPUT_MEDIA
from agent_rocko.product_artifacts import ProductArtifactConflict

from .test_comfy_api import _server, _client
from .test_comfy_input_lineage_retention import submitted
from .test_comfy_workflow_runtime import _runtime


@pytest.mark.parametrize('streaming', [False, True])
@pytest.mark.parametrize('valid', [False, True])
def test_native_opus_header_is_canonicalized_without_bypassing_signature_checks(streaming, valid):
    with _server() as (state, port):
        state.view_media_type = 'audio/opus'
        state.view_content = b'OggSfixture' if valid else b'not-an-ogg-stream'
        client = _client(port)
        descriptor = ComfyOutputDescriptor('result.opus', '', 'output', '1', 'audio')
        output = io.BytesIO()
        def collect():
            return client.stream_output(descriptor, output) if streaming else client.fetch_output(descriptor)
        if not valid:
            with pytest.raises(ComfyApiRequestError, match='signature'):
                collect()
            return
        result = collect()
        assert result.media_type == 'audio/ogg'
        assert (output.getvalue() if streaming else result.content) == state.view_content


def test_library_opus_alias_keeps_exact_bytes_and_owned_suffix(tmp_path):
    runtime, _ = _runtime(tmp_path, 1)
    source = runtime.artifact_store.put_bytes(b'OggSfixture', media_type='audio/opus', producer='test')
    assert _qualify_input_media(runtime.artifact_store, source.artifact_id) == source
    assert COMFY_INPUT_MEDIA[source.media_type] == ('.opus', 'audio')


def test_lineage_pin_alone_excludes_source_from_retention_and_atomic_delete(tmp_path, monkeypatch):
    with submitted(tmp_path, monkeypatch) as (runtime, source, _output, unrelated):
        # Remove only the extra pin created by this isolated test fixture.
        assert runtime.artifact_store.remove_reference(unrelated.reference_id, expected_artifact_id=source.artifact_id)
        assert runtime.refresh('retained-input').state == 'completed'
        refs = runtime.artifact_store.references(source.artifact_id)
        assert len(refs) == 1 and refs[0].purpose == 'comfy.input_lineage'
        assert not runtime.input_staging.files
        plan = retention_plan(runtime.artifact_store, max_total_gb=0)
        assert source.artifact_id not in {r['artifact_id'] for r in plan['candidates']}
        with pytest.raises(ProductArtifactConflict, match='still referenced'):
            runtime.artifact_store.delete(source.artifact_id, confirmation='delete:'+source.artifact_id)
        assert runtime.artifact_store.verify(source.artifact_id) == source
