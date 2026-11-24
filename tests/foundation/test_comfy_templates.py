import json
from pathlib import Path

import pytest

from agent_rocko.comfy_templates import ComfyTemplateCatalog, declared_models, model_source_hint
from agent_rocko import model_hub
from .test_model_hub import _remote_info, REVISION


def test_bundled_blueprints_are_discovered_and_hints_keep_exact_sources():
    root = Path(__file__).resolve().parents[2] / 'engines/comfy/upstream'
    catalog = ComfyTemplateCatalog(root, distributions=lambda: ())
    page = catalog.list(query='Z-Image', limit=100)
    assert page['templates'] and not page['network_used'] and not page['loads_weights']
    detail = catalog.get(page['templates'][0]['template_id'])
    assert detail['format'] == 'ui' and 'document' not in detail
    assert detail['models'] and all(row['repository_id'] for row in detail['models'])
    assert len(detail['document_sha256']) == 64


def test_template_manifest_discovery_skips_unsafe_entries_and_checks_content(tmp_path):
    root = tmp_path / 'installed'
    directory = root / 'comfyui_workflow_templates_core/templates'
    directory.mkdir(parents=True)
    api = directory / 'api.json'
    api.write_text(json.dumps({'1': {'class_type': 'SaveImage', 'inputs': {}}}))
    class Distribution:
        metadata = {'Name': 'comfyui-workflow-templates-core'}
        version = '1.2.3'
        files = ['comfyui_workflow_templates_core/templates/api.json', '../templates/outside.json']
        def locate_file(self, relative):
            return root / relative
    catalog = ComfyTemplateCatalog(tmp_path/'comfy', distributions=lambda: [Distribution()])
    page = catalog.list()
    assert len(page['templates']) == 1 and page['skipped_files'] == 1
    identity = page['templates'][0]['template_id']
    result = catalog.get(identity, include_document=True)
    assert result['format'] == 'api' and result['document']['1']['class_type'] == 'SaveImage'
    api.write_text('{"nodes": [], "nodes": []}')
    with pytest.raises(ValueError, match='duplicate'):
        catalog.get(identity)
    assert len(catalog.list()['templates']) == 1
    with pytest.raises(ValueError, match='identity'):
        catalog.get('../../outside')


def test_declared_model_urls_are_untrusted_hints_and_never_change_sources():
    row = {'directory':'vae', 'name':'model.safetensors',
           'url':'https://huggingface.co/Example/Model/resolve/release%2Fv1/weights/model.safetensors'}
    hint = model_source_hint(row)
    assert hint['revision'] == 'release/v1' and hint['filename'] == 'weights/model.safetensors'
    for patch in [{'directory':'../vae'}, {'url':'https://127.0.0.1/private'},
                  {'url':row['url']+'?token=secret'}, {'name':'other.safetensors'}]:
        assert model_source_hint({**row, **patch}) is None
    models, rejected = declared_models({'nested':{'models':[row,row,{'name':'missing source'}]}})
    assert models == [hint] and rejected == 1


def test_hub_review_resolves_requested_ref_to_commit_and_rejects_wrong_pinned_commit(monkeypatch, tmp_path):
    calls = []
    def remote(url, **kwargs):
        calls.append(url)
        return _remote_info()
    monkeypatch.setattr(model_hub, '_read_json', remote)
    manager = model_hub.ModelHubDownloadManager(tmp_path/'hub')
    plan = manager.review('Test/Model-GGUF', ['Model-Q4_K_M.gguf'], revision_ref='release/v1')
    assert '/revision/release%2Fv1?blobs=true' in calls[-1]
    assert plan['revision'] == REVISION and not plan['automatic_load']
    assert not list((tmp_path/'hub').rglob('*.gguf'))
    with pytest.raises(model_hub.ModelHubConflict, match='different commit'):
        manager.review('Test/Model-GGUF', ['Model-Q4_K_M.gguf'], revision_ref='f'*40)
    for value in ['../main', 'main/../other', 'main?token=secret', '']:
        with pytest.raises(ValueError):
            manager.review('Test/Model-GGUF', ['Model-Q4_K_M.gguf'], revision_ref=value)
