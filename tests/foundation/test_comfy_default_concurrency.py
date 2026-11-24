"""Default H2 policy permits separate GPUs but still fences overcommit."""
import sys

import pytest

import agent_rocko.comfy_private_supervisor as comfy_module
from agent_rocko.comfy_private_supervisor import (
    ComfyLaunchConfiguration, ComfySupervisorDirectory, ComfySupervisorError,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.product_resource_policy import (
    ProductHostCapacity, build_default_product_resource_configuration,
)
from .test_comfy_private_supervisor import FAKE_COMFY, _authorities, _managed_port


def test_default_policy_runs_two_gpu_workers_and_refuses_third_before_spawn(tmp_path, monkeypatch):
    gpu_a = 'GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
    gpu_b = 'GPU-bbbbbbbb-cccc-dddd-eeee-ffffffffffff'
    monkeypatch.setattr(comfy_module, 'observe_nvidia_devices', lambda: [
        {'uuid': gpu_a, 'vram_total_mb': 8192},
        {'uuid': gpu_b, 'vram_total_mb': 8192},
    ])
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'main.py').write_text(FAKE_COMFY, encoding='utf-8')
    containment, lifecycle = _authorities(tmp_path)
    policy = build_default_product_resource_configuration(
        ProductHostCapacity(8000, 16 * 1024**3, 64,
                            {gpu_a: 8 * 1024**3, gpu_b: 8 * 1024**3}))
    broker = GlobalResourceBroker(tmp_path / 'resources.sqlite3', policy.budget)
    directory = ComfySupervisorDirectory(
        source_root=source, state_root=tmp_path / 'state', cache_root=tmp_path / 'cache',
        log_root=tmp_path / 'logs', containment=containment, lifecycle=lifecycle,
        resource_broker=broker, python_executable=sys.executable, require_linux=False,
    )
    try:
        for name, gpu in [('first', gpu_a), ('second', gpu_b)]:
            directory.start(ComfyLaunchConfiguration(
                name, _managed_port(), (gpu,), {gpu: 4096}, 1024, preview_method='none'))
        before = tuple(r.pid for r in containment.active())
        assert len(before) == 2
        assert broker.snapshot()['active_count'] == 2
        with pytest.raises(ComfySupervisorError, match='insufficient_resources'):
            directory.start(ComfyLaunchConfiguration(
                'overcommit', _managed_port(), (gpu_a,), {gpu_a: 6144}, 1024,
                preview_method='none'))
        assert tuple(r.pid for r in containment.active()) == before
        assert broker.snapshot()['active_count'] == 2
    finally:
        directory.stop_all()
    assert containment.active() == ()
    assert broker.snapshot()['active_count'] == 0
    assert broker.snapshot()['active_process_count'] == 0
