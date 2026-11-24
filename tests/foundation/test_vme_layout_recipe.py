"""The published edit recipe reaches the real authority without changing media."""
import copy

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.vme_production import build_vme_production_project
from .test_vme_application_services import _runtime
from .test_vme_production import _plan


def test_published_layout_recipe_previews_applies_and_replays_without_touching_audio(tmp_path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    document = build_vme_production_project(artifacts, _plan(artifacts), project_name='Example Production')['project']
    label = next(c for c in document['timeline']['clips'] if c['id'] == 'caption-shot-02')
    label['id'] = 'scene-label'
    projects.save_named(document, name='Example Production', expected_revision=0)
    original = copy.deepcopy(projects.load_named('Example Production')['project'])
    recipe = next(e for e in load_api_examples()['examples'] if e['id'] == 'vme-timeline-text-layout')
    payload = copy.deepcopy(recipe['payload'])
    preview = bindings['vme.timeline'].handler(context, {**payload, 'action': 'preview'})
    assert preview
    assert projects.load_named('Example Production')['revision'] == 1
    saved = bindings['vme.timeline'].handler(context, payload)
    assert bindings['vme.timeline'].handler(context, payload) == saved
    final = projects.load_named('Example Production')
    assert final['revision'] == 2
    project = final['project']
    assert project['output']['width'] == 1280 and project['output']['height'] == 720
    title = next(c for c in project['timeline']['clips'] if c['id'] == 'production-title')
    label = next(c for c in project['timeline']['clips'] if c['id'] == 'scene-label')
    assert title['text_style']['font_size'] < 58
    assert next(k for k in label['keyframes'] if k['property'] == 'text.y')['points'][0]['value'] == 0.12
    assert project['media_bin'] == original['media_bin']
    assert [c for c in project['timeline']['clips'] if c['type'] == 'audio'] == [c for c in original['timeline']['clips'] if c['type'] == 'audio']
    assert recipe['payload'] == payload
