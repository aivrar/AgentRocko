"""Reject a shared Comfy reserve that erases an auxiliary GPU's budget."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration, ComfySupervisorError
import agent_rocko.comfy_private_supervisor as supervisor_module
from .test_comfy_private_supervisor import _managed_port, _supervisor
from .test_comfy_workflow_runtime import _runtime


PRIMARY = 'GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
AUXILIARY = 'GPU-bbbbbbbb-cccc-dddd-eeee-ffffffffffff'


def _configuration(primary_budget):
    return ComfyLaunchConfiguration(instance_id='shared-reserve-test', port=_managed_port(),
        gpu_uuids=(PRIMARY, AUXILIARY), vram_budget_mb_by_gpu={PRIMARY: primary_budget, AUXILIARY: 4096},
        cpu_memory_mb=8192, preview_method='none')


@pytest.fixture
def devices(monkeypatch):
    monkeypatch.setattr(supervisor_module, 'observe_nvidia_devices', lambda: [
        {'uuid': PRIMARY, 'vram_total_mb': 24576}, {'uuid': AUXILIARY, 'vram_total_mb': 12288}])


def test_impossible_shared_reserve_refused_before_any_worker_or_lease(tmp_path, devices):
    supervisor, containment, lifecycle = _supervisor(tmp_path, configuration=_configuration(10240))
    supervisor.resource_broker = object()  # No admission method: validation must fail first.
    with pytest.raises(ComfySupervisorError, match='shared.*reserve'):
        supervisor.start()
    assert lifecycle.get(supervisor.worker_id) is None
    assert containment.active() == ()


def test_compatible_shared_reserve_and_explicit_override_use_the_same_rule(tmp_path, devices):
    supervisor, _, _ = _supervisor(tmp_path, configuration=_configuration(16384))
    command = supervisor._command()
    assert command[command.index('--reserve-vram') + 1] == '8.0'
    supervisor.configuration = replace(supervisor.configuration, startup_options={'reserve_vram': 12.0})
    with pytest.raises(ComfySupervisorError, match='shared.*reserve'):
        supervisor._command()


@pytest.mark.parametrize('primary_budget, succeeds', [(10240, False), (16384, True)])
def test_dry_run_uses_launch_reserve_rule_without_starting_anything(tmp_path, devices, primary_budget, succeeds):
    runtime, _ = _runtime(tmp_path, 18388)
    registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
    context = ApplicationServiceContext('shared-reserve-preflight', ApplicationPrincipal.internal('user', ('comfy:manage',)))
    result = registry.invoke('comfy.manage', context, dict(action='start', dry_run=True,
        configuration=_configuration(primary_budget).as_dict()))
    assert result.ok is succeeds
    if succeeds:
        assert result.result['reserve_vram_gib'] == 8
        assert not result.result['starts_process']
    else:
        assert 'shared' in result.error_message
