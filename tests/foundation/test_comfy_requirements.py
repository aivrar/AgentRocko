import copy

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_api import _project_comfy_model_requirements
from .test_comfy_model_bindings import assets  # noqa: F401 - pytest fixture
from .test_comfy_workflow_runtime import _runtime


def test_requirements_suggest_owned_files_without_binding_or_changing_graph(assets, tmp_path):  # noqa: F811 - imported pytest fixture
    store, source, original = assets
    bound = store.bind('vae', source, dry_run=False)['binding']
    runtime, _ = _runtime(tmp_path, 1)
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, model_bindings=store))
    graph = {'1': {'class_type': 'VAELoader', 'inputs': {'vae_name': 'model.safetensors'}},
             '2': {'class_type': 'VAELoader', 'inputs': {'vae_name': 'model.safetensors'}}}
    original_graph = copy.deepcopy(graph)
    before = store.inventory()
    request = {'action': 'requirements', 'workflow': graph}
    denied = registry.invoke('comfy.workflows', ApplicationServiceContext('denied', ApplicationPrincipal.internal('tester', ())), request)
    assert not denied.ok
    result = registry.invoke('comfy.workflows', ApplicationServiceContext('requirements', ApplicationPrincipal.internal('tester', ('comfy:invoke',))), request)
    assert result.ok, result.as_dict()
    report = result.as_dict()['result']
    assert not report['execution_ready']
    assert report['nodes'] == [{'class_type': 'VAELoader', 'availability': 'unverified'}]
    model, = report['models']
    assert len(model['references']) == 2 and model['availability'] == 'unverified'
    assert model['bound_candidates'] == [{**bound, 'present': True}]
    assert model['download_candidates'][0]['source'] == source
    assert all(effect is False for effect in report['effects'].values())
    assert store.inventory() == before and graph == original_graph
    assert original.samefile(store.models / 'vae' / bound['name'])


def test_live_model_case_mismatch_is_a_suggestion_not_execution_readiness():
    graph = {'1': {'class_type': 'VAELoader', 'inputs': {'vae_name': 'Model.safetensors'}}}
    result = _project_comfy_model_requirements(graph, live_model_catalogs={'vae': ['model.safetensors']})
    model, = result['model_requirements']
    assert model['availability'] == 'missing'
    assert model['matched_names'] == ['model.safetensors']
    assert result['model_requirement_blockers'] == ['comfy.missing_model_requirements']
    graph['1']['inputs']['vae_name'] = 'model.safetensors'
    assert _project_comfy_model_requirements(graph, live_model_catalogs={'vae': ['model.safetensors']})['model_requirement_blockers'] == []
