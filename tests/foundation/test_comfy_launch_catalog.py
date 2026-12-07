"""Models can discover AR launch values without guessing upstream flags."""
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration
from .test_comfy_workflow_runtime import _runtime


def test_discovered_launch_choices_validate_without_contacting_a_worker(tmp_path, monkeypatch):
    runtime, _ = _runtime(tmp_path, 18388)

    def no_worker(*_args, **_kwargs):
        raise AssertionError('launch discovery must not contact or start a worker')

    monkeypatch.setattr(runtime.instances, 'resolve', no_worker)
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    context = ApplicationServiceContext('launch-discovery', ApplicationPrincipal.internal('user', ('comfy:manage',)))
    result = registry.invoke('comfy.manage', context, {'action': 'start_options'})
    assert result.ok, result.as_dict()
    choices = result.result['configuration_choices']
    assert tuple(choices['vram_mode']) == ('normal', 'highvram', 'lowvram', 'novram', 'cpu')
    base = dict(instance_id='discovery-only', port=18388, gpu_uuids=['GPU-test'],
        vram_budget_mb_by_gpu={'GPU-test': 8192}, cpu_memory_mb=8192, vram_mode='normal')
    for field, values in choices.items():
        for value in values:
            assert ComfyLaunchConfiguration.from_dict(dict(base, **{field: value})).as_dict()[field] == value
    assert result.result['groups'] and result.result['policy'], 'existing advanced controls remain available'
    assert 'vae_precision=fp32' in result.result['precision_guidance']
    assert 'precision=auto' in result.result['precision_guidance']
