"""A named editor render can be found by its project title in Media."""
from agent_rocko.media_library_filters import media_name
from .test_vme_render_runtime import _text_render_runtime, _wait_terminal


def test_named_render_is_discoverable_by_project_title_not_only_its_digest(tmp_path):
    runtime, artifacts, saved = _text_render_runtime(tmp_path, owner_instance_id='named-media-test')
    try:
        runtime.render({'kind': 'named', 'name': 'Title'}, expected_revision=saved['revision'],
            expected_change_token=None, operation_id='named-video', owner_id='vme-owner',
            idempotency_key='named-video')
        completed = _wait_terminal(runtime, 'named-video')
        assert completed['state'] == 'completed', completed
        page, _ = artifacts.enumerate_media_page('vme-owner', family='video', query='Title', limit=5)
        found = page.manifests
        assert [v.artifact_id for v in found] == [completed['result']['output_artifact']['artifact_id']]
        assert media_name(found[0]) == 'Title'
        assert b''.join(artifacts.iter_range(found[0].artifact_id)) == b'fake-contained-mp4'
    finally:
        assert runtime.shutdown()['clean']
