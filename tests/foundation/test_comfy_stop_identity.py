"""Stop the ID the product returned, without selecting an ambiguous sibling."""
import sys

import pytest

from agent_rocko.comfy_private_supervisor import (
    ComfyLaunchConfiguration,
    ComfySupervisorDirectory,
    ComfySupervisorError,
)
from .test_comfy_private_supervisor import FAKE_COMFY, _authorities, _managed_port


def _directory(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'main.py').write_text(FAKE_COMFY, encoding='utf-8')
    containment, lifecycle = _authorities(tmp_path)
    return ComfySupervisorDirectory(source_root=source, state_root=tmp_path / 'state',
        cache_root=tmp_path / 'cache', log_root=tmp_path / 'logs', containment=containment,
        lifecycle=lifecycle, python_executable=sys.executable, require_linux=False), containment, lifecycle


def _start(directory, name):
    return directory.start(ComfyLaunchConfiguration(name, _managed_port(), (), {}, 1024,
        vram_mode='cpu', preview_method='none'))


@pytest.mark.parametrize('name,use_returned_id', [
    ('ordinary', False), ('ordinary', True), ('comfyui.prefixed-name', False), ('comfyui.prefixed-name', True),
])
def test_short_and_returned_ids_stop_exact_native_process(tmp_path, name, use_returned_id):
    directory, containment, lifecycle = _directory(tmp_path)
    instance = _start(directory, name)
    try:
        result = directory.stop(instance.instance_id if use_returned_id else name)
        assert result['worker_id'] == instance.worker_id
        assert result['generation'] == instance.generation
        assert result['final_state'] == 'stopped' and result['cleanup_verified']
        assert result['listener_released'] and result['process_survivor_pid'] is None
        assert lifecycle.get(instance.worker_id).state == 'stopped'
        again = directory.stop(instance.instance_id)
        assert again['worker_id'] == instance.worker_id and again['cleanup_verified']
        assert again['generation'] == instance.generation and again['final_state'] == 'stopped'
        assert not containment.active()
    finally:
        directory.stop_all()


def test_ambiguous_short_and_worker_id_stops_neither_sibling(tmp_path):
    directory, containment, lifecycle = _directory(tmp_path)
    first = _start(directory, 'ordinary')
    second = _start(directory, 'comfyui.ordinary')
    try:
        with pytest.raises(ComfySupervisorError, match='ambiguous'):
            directory.stop('comfyui.ordinary')
        assert lifecycle.get(first.worker_id).state == lifecycle.get(second.worker_id).state == 'ready'
        assert len(containment.active()) == 2
        assert directory.stop('ordinary')['worker_id'] == first.worker_id
        assert directory.stop(second.instance_id)['worker_id'] == second.worker_id
        assert not containment.active()
    finally:
        directory.stop_all()


def test_returned_id_stops_persisted_worker_without_in_memory_supervisor(tmp_path):
    directory, containment, lifecycle = _directory(tmp_path)
    instance = _start(directory, 'persisted')
    supervisor = directory._supervisors.pop(instance.worker_id)
    try:
        result = directory.stop(instance.instance_id)
        assert result['worker_id'] == instance.worker_id and result['cleanup_verified']
        assert result['generation'] == instance.generation
        assert lifecycle.get(instance.worker_id).state == 'stopped' and not containment.active()
    finally:
        supervisor.stop()


def test_absent_returned_id_keeps_exact_identity_and_never_touches_another_worker(tmp_path):
    directory, containment, _ = _directory(tmp_path)
    with pytest.raises(ComfySupervisorError, match='unknown'):
        directory.stop('comfyui.absent')
    assert not containment.active()


@pytest.mark.parametrize('typo', ['mistyped', 'comfyui.mistyped'])
def test_unknown_stop_refuses_without_touching_live_worker(tmp_path, typo):
    directory, containment, lifecycle = _directory(tmp_path)
    instance = _start(directory, 'real-worker')
    try:
        before = lifecycle.get(instance.worker_id)
        with pytest.raises(ComfySupervisorError, match='unknown'):
            directory.stop(typo)
        assert lifecycle.get(instance.worker_id) == before
        assert len(containment.active()) == 1
        assert lifecycle.get('comfyui.mistyped') is None
    finally:
        directory.stop_all()


def test_unknown_stop_public_result_is_not_a_cleanup_receipt(tmp_path):
    from agent_rocko.application_services import (
        ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
    )
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from .test_comfy_workflow_runtime import _runtime

    directory, containment, _ = _directory(tmp_path)
    runtime, _ = _runtime(tmp_path / 'runtime', 18388)
    registry = build_application_service_registry(build_comfy_application_service_bindings(
        runtime, supervisors=directory))
    context = ApplicationServiceContext('unknown-stop', ApplicationPrincipal.internal(
        'operator-one', ('comfy:manage',)))
    response = registry.invoke('comfy.manage', context, {
        'action': 'stop', 'instance_id': 'comfyui.unknown'})
    assert not response.ok and response.status == 404
    assert response.error_code == 'comfy.instance_unknown'
    assert response.result is None and not containment.active()
