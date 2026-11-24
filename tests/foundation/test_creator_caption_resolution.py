"""Fresh production captions scale to output pixels; saved plans stay frozen."""
import pytest

from .test_creator_production import production, finish


@pytest.mark.parametrize('width,height,size', [
    (640, 360, 13), (1280, 720, 25), (1920, 1080, 38), (3840, 2160, 76), (640, 1080, 23), (1080, 1920, 38), (1080, 1080, 38), (720, 720, 25),
])
def test_new_recipe_caption_style_uses_output_size_without_generation(tmp_path, width, height, size):
    runtime, provider, _, render, _, context, request = production(tmp_path)
    request['plan']['production']['output'] = dict(width=width, height=height)
    try:
        preview = runtime.preview(context, request)
        assert preview['speech_options']['placement']['text_style']['font_size'] == size
        assert not provider.jobs and not render.calls
        assert preview['document']['output']['width'] == width
        assert preview['document']['output']['height'] == height
        assert [c['text'] for c in preview['document']['timeline']['clips']
                if c.get('source') == 'production_script'] == ['First line', 'Second line']
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_preexisting_prepared_caption_style_and_completed_retry_are_not_recomputed(tmp_path):
    runtime, provider, _, render, _, context, request = production(tmp_path)
    preview = runtime.preview
    def legacy(context, payload):
        prepared = preview(context, payload)
        prepared['speech_options']['placement'].pop('text_style', None)
        return prepared
    runtime.preview = legacy
    try:
        runtime.start(context, request)
        result = finish(runtime, context)
        original = runtime._load('production-one', context.principal.principal_id)
        subtitles = [c for c in runtime.authority.load(result['project'])['project']['timeline']['clips']
                     if c.get('source') == 'subtitle']
        assert subtitles and all(c['text_style']['font_size'] == 38 for c in subtitles)
        runtime.preview = lambda *_: pytest.fail('A saved same-request production must not be replanned')
        assert runtime.start(context, request) == result
        assert runtime._load('production-one', context.principal.principal_id) == original
        assert len(provider.jobs) == 2 and not render.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
