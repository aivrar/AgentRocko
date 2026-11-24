import asyncio
import sys

import pytest

from agent_rocko.tts_capacity_preflight import review_tts_capacity
from agent_rocko.tts_placement import eligible_gpus
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


@pytest.mark.parametrize('device', [None, 'cpu'])
def test_gpu_only_engine_cannot_fall_back_to_cpu_or_launch(manager_env, monkeypatch, device):
    manager, processes = manager_env
    # Isolate placement after a successful content preflight; no fixture pack
    # is installed and no process may be launched by this refusal test.
    monkeypatch.setattr(sys.modules[manager.__class__.__module__],
                        'require_observed_runtime_content', lambda _: None)
    monkeypatch.setattr(manager, 'detect_devices', lambda **_: [])
    assert manager.assess_device_capacity('breeze', device)['status'] == 'blocked'
    assert review_tts_capacity('breeze', device, observe_devices=lambda: [])['status'] == 'blocked'
    original_ports = set(manager.registry._port_pool)
    with pytest.raises(RuntimeError, match='GPU'):
        asyncio.run(manager.spawn_worker('breeze', device))
    assert not processes and manager.registry._port_pool == original_ports


def test_best_free_gpu_must_also_support_the_engine(manager_env, monkeypatch):
    manager, _ = manager_env
    devices = [
        {'id': 'cuda:0', 'vram_free_mb': 48 * 1024, 'compute_capability': 7.5},
        {'id': 'cuda:1', 'vram_free_mb': 12 * 1024, 'compute_capability': 8.6},
    ]
    monkeypatch.setattr(manager, 'detect_devices', lambda **_: devices)
    assert [row['id'] for row in eligible_gpus('breeze', devices)] == ['cuda:1']
    assert manager.assess_device_capacity('breeze', None)['primary'] == 'cuda:1'
    assert review_tts_capacity('breeze', None, observe_devices=lambda: devices)['device'] == 'cuda:1'
    assert manager.assess_device_capacity('breeze', 'cuda:0')['status'] == 'blocked'
    assert review_tts_capacity('breeze', 'cuda:0', observe_devices=lambda: devices)['status'] == 'blocked'


def test_unknown_capability_does_not_prove_minimum_support():
    assert eligible_gpus('breeze', [{'id': 'cuda:0', 'vram_free_mb': 48 * 1024}]) == []
