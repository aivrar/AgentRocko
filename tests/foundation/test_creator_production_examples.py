"""Published recipe examples reach the real registry and preserve stage identity."""
import copy

from agent_rocko.api_contracts import load_api_examples
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceRegistry,
    declare_application_service_catalog, load_application_service_catalog,
)
from .test_creator_production import production


def test_published_creator_recipe_preview_start_review_and_replay(tmp_path):
    runtime, provider, manager, render, projects, context, _request = production(tmp_path)
    examples = {row['id']: row['payload'] for row in load_api_examples()['examples']}
    preview = copy.deepcopy(examples['creator-production-preview'])
    start = copy.deepcopy(examples['creator-production-start'])
    image = runtime.authority.artifacts.put_bytes(b'fixture-image', media_type='image/png', producer='test')
    for payload in (preview, start):
        for shot in payload['plan']['production']['shots']:
            shot['artifact_id'] = image.artifact_id
        payload['plan']['production']['audio_tracks'][0]['artifact_id'] = provider.audio.artifact_id
    assert preview['plan'] == start['plan']
    before = copy.deepcopy(start)
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    binding = runtime.binding()
    registry.bind(binding.capability_id, binding.handler, binding.status_provider)
    registry.freeze()
    try:
        result = registry.invoke('vme.production', context, preview)
        assert result.status == 200, result.as_dict()
        assert result.as_dict()['result']['provider_calls'] is False
        assert not provider.jobs and not render.calls
        assert registry.invoke('vme.production', context, start).status == 200
        runtime._thread.join(12)
        status_request = examples['creator-production-status']
        result = registry.invoke('vme.production', context, status_request)
        assert result.status == 200, result.as_dict()
        saved = result.as_dict()['result']
        assert saved['state'] == 'awaiting_review'
        assert len(provider.jobs) == 3 and not render.calls
        project = projects.load_named('Example Narrated Story')['project']
        assert len([clip for clip in project['timeline']['clips'] if clip['type'] == 'image']) == 3
        approval = copy.deepcopy(examples['creator-production-approve'])
        assert registry.invoke('vme.production', context, approval).status == 400
        assert not render.calls, 'a placeholder token cannot authorize rendering'
        approval['expected_review_token'] = saved['review_token']
        assert registry.invoke('vme.production', context, approval).status == 200
        runtime._thread.join(12)
        completed = registry.invoke('vme.production', context, status_request)
        assert completed.as_dict()['result']['state'] == 'completed', completed.as_dict()
        assert len(render.calls) == 1
        assert registry.invoke('vme.production', context, start).as_dict()['result']['state'] == 'completed'
        assert len(render.calls) == 1 and len(provider.jobs) == 3
        assert start == before, 'registry and recipe do not mutate the published plan'
        other = ApplicationServiceContext('other', ApplicationPrincipal.internal('other', context.principal.scopes))
        assert registry.invoke('vme.production', other, status_request).status == 404
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
