"""Stop discovery includes unready/persisted workers; execution remains ready-only."""
from dataclasses import replace
import time

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_workflow_runtime import ComfyWorkflowConflict, PrivateWorkerComfyInstanceProvider
from .test_comfy_stop_identity import _directory, _start
from .test_comfy_workflow_runtime import _runtime
from .test_private_worker_lifecycle import _definition


@pytest.mark.parametrize('persisted', [False, True])
def test_public_status_finds_degraded_worker_without_allowing_new_job(tmp_path, persisted):
    directory, containment, lifecycle = _directory(tmp_path)
    instance = _start(directory, 'degraded')
    supervisor = directory._supervisors[instance.worker_id]
    supervisor._heartbeat.stop()
    try:
        lifecycle.transition(instance.worker_id, 'degraded', expected_generation=instance.generation,
            command_id='lost-readiness', observed_at_ns=time.time_ns(), failure_code='worker.readiness_lost')
        if persisted:
            directory._supervisors.pop(instance.worker_id)
        provider = PrivateWorkerComfyInstanceProvider(lifecycle)
        assert provider.instances() == ()
        with pytest.raises(ComfyWorkflowConflict, match='not ready'):
            provider.resolve(instance.instance_id)
        runtime, _ = _runtime(tmp_path / 'runtime', 18388)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime, supervisors=directory))
        context = ApplicationServiceContext('discover', ApplicationPrincipal.internal('operator', ('comfy:manage',)))
        result = registry.invoke('comfy.manage', context, {'action': 'supervisor_status'})
        assert result.ok
        inventory = result.result['worker_inventory']
        assert list(inventory['workers']) == [{'instance_id': instance.instance_id, 'generation': instance.generation,
            'state': 'degraded', 'has_process': True, 'cleanup_verified': False}]
        assert not inventory['has_more'] and inventory['next_worker_id'] is None
        receipt = directory.stop(inventory['workers'][0]['instance_id'])
        assert receipt['cleanup_verified'] and not containment.active()
    finally:
        supervisor.stop()


def test_inventory_pages_past_unrelated_workers_without_exposing_their_ids(tmp_path):
    directory, _, lifecycle = _directory(tmp_path)
    # Reserved workers need no OS processes or network listeners.
    try:
        for index in range(101):
            definition = _definition(f'a{index:03}', 20000 + index)
            if index == 100:
                definition = replace(definition, worker_id='comfyui.last', capability_id='comfy.workflows')
            lifecycle.reserve(definition, holder_id='owner', operation_id='start', command_id=f'reserve-{index}',
                              observed_at_ns=time.time_ns(), check_port=False)
        first = directory.worker_inventory()
        assert first['workers'] == [] and first['has_more'] and first['next_worker_id'] == 'a099'
        second = directory.worker_inventory(after_worker_id=first['next_worker_id'])
        assert [row['instance_id'] for row in second['workers']] == ['comfyui.last']
        assert not second['has_more'] and second['next_worker_id'] is None
    finally:
        lifecycle.shutdown()
