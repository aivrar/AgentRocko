"""Exact maps survive real gateway routes and manager admission, without models."""
import asyncio
from dataclasses import replace
import json
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException
import pytest

from agent_rocko.tts_engine_registry import TTS_ENGINES
from agent_rocko.tts_private_api import TtsPrivateApiClient
from tests.foundation.test_tts_application_services import _context, _registry, _Runtime
from tests.foundation.test_tts_explicit_placement import PARTS, MAP, devices
from tests.foundation.test_tts_precision import gateway
from tests.foundation.test_tts_worker_log_retention import manager_env as manager_env


@pytest.mark.parametrize('action', ['worker_spawn', 'worker_restart', 'scale', 'load', 'status'])
@pytest.mark.parametrize('has_deadline', [False, True])
def test_cold_worker_calls_keep_caller_deadline_without_read_timeouts_changing(
        tmp_path, monkeypatch, action, has_deadline):
    timeouts = []

    def request(self, *args, **kwargs):
        timeouts.append(self.timeout_seconds)
        return {'status': 'ok'}

    monkeypatch.setattr(TtsPrivateApiClient, 'request_json', request)
    services, _, _ = _registry(tmp_path, _Runtime(1))
    context = _context()
    if has_deadline:
        context = replace(context, deadline_monotonic_ns=time.monotonic_ns() + 2_000_000_000)
    payload = {'action': action}
    if action != 'status':
        payload.update(dry_run=False, operation_id='load-deadline', idempotency_key='load-deadline-key')
        if action == 'worker_restart':
            worker_id = 'bark-' + 'a' * 32
            payload.update(worker_id=worker_id, confirmation='worker_restart:' + worker_id)
        else:
            payload.update(model='bark', device='cpu')
            if action == 'load':
                payload['wait'] = True
    result = services.invoke('tts.manage', context, payload)
    assert result.ok, result
    assert len(timeouts) == 1
    if has_deadline:
        assert 0 < timeouts[0] <= 2
    else:
        assert timeouts[0] == (30 if action == 'status' else 900)


@pytest.mark.parametrize('deadline,requested', [(None, 900), (60, 55), (2, 55)])
def test_gateway_wait_leaves_time_for_loading_response(tmp_path, monkeypatch, deadline, requested):
    observed = []

    def request(self, method, path, **kwargs):
        observed.append((self.timeout_seconds, parse_qs(urlsplit(path).query)))
        return {'status': 'loading', 'model': 'bark', 'workers_url': '/api/workers'}

    monkeypatch.setattr(TtsPrivateApiClient, 'request_json', request)
    services, _, _ = _registry(tmp_path, _Runtime(1))
    context = _context()
    if deadline is not None:
        context = replace(context, deadline_monotonic_ns=time.monotonic_ns() + deadline * 1_000_000_000)
    result = services.invoke('tts.manage', context, {'action': 'load', 'model': 'bark', 'device': 'cpu',
        'wait': True, 'wait_timeout_seconds': requested, 'dry_run': False,
        'operation_id': 'bounded-wait', 'idempotency_key': 'bounded-wait-key'})
    assert result.ok and result.result['upstream']['status'] == 'loading'
    timeout, query = observed[0]
    if deadline == 2:
        assert query['wait'] == ['false']
    else:
        assert query['wait'] == ['true']
        assert 1 <= float(query['wait_timeout'][0]) <= min(requested, timeout - 30)


@pytest.mark.parametrize('action', ['load', 'worker_spawn'])
def test_public_review_and_effect_forward_same_map_and_replay_once(tmp_path, monkeypatch, action):
    import agent_rocko.tts_application_services as application
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'parts': PARTS})
    capacity = []

    def review(model, device, **kwargs):
        capacity.append((model, device, kwargs))
        return {'status': 'ready', 'device': 'cuda:1', 'free_mb': 24576, 'required_mb': 10000,
                'estimate_mb': 8192, 'reason': 'Parts fit', 'placement': kwargs['placement']}

    monkeypatch.setattr(application, 'review_tts_capacity', review)
    calls = []

    def request(_self, method, path, **kwargs):
        calls.append((method, path, kwargs))
        return {'status': 'loading', 'model': 'bark', 'placement': MAP, 'placement_source': 'explicit'}

    monkeypatch.setattr(TtsPrivateApiClient, 'request_json', request)
    services, _, _ = _registry(tmp_path, _Runtime(1))
    payload = {'action': action, 'model': 'bark', 'device': 'cuda:1', 'placement': MAP}
    reviewed = services.invoke('tts.manage', _context(), {**payload, 'dry_run': True})
    assert reviewed.ok and reviewed.result['plan']['placement'] == MAP
    assert capacity[0][2]['placement'] == MAP and not calls
    effect = {**payload, 'dry_run': False, 'operation_id': 'custom-map-load', 'idempotency_key': 'custom-map-key'}
    result = services.invoke('tts.manage', _context(), effect)
    assert result.ok, result
    expected_body = {'placement': MAP}
    if action == 'worker_spawn':
        expected_body.update(model='bark', device='cuda:1', precision='auto')
        assert calls[0][1] == '/api/workers/spawn'
    assert calls[0][2]['payload'] == expected_body
    assert services.invoke('tts.manage', _context(), effect).ok and len(calls) == 1
    invalid = services.invoke('tts.manage', _context(), {**payload, 'placement': {'codec': 'cpu'}, 'dry_run': True})
    assert not invalid.ok and len(calls) == 1


@pytest.mark.parametrize('action', ['load', 'worker_spawn'])
@pytest.mark.parametrize('reply', [
    {'status': 'loaded'},
    {'status': 'spawned', 'placement': MAP, 'placement_source': 'auto'},
    {'status': 'loaded', 'placement': {'model': 'cuda:0'}, 'placement_source': 'explicit'},
])
def test_public_custom_placement_rejects_unconfirmed_gateway_reply(tmp_path, monkeypatch, action, reply):
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'parts': PARTS})
    calls = []

    def request(_self, method, path, **kwargs):
        calls.append(path)
        return reply

    monkeypatch.setattr(TtsPrivateApiClient, 'request_json', request)
    services, _, _ = _registry(tmp_path, _Runtime(1))
    payload = {'action': action, 'model': 'bark', 'device': 'cuda:1', 'placement': MAP,
               'dry_run': False, 'operation_id': 'unconfirmed-map', 'idempotency_key': 'unconfirmed-map-key'}
    result = services.invoke('tts.manage', _context(), payload)
    assert not result.ok and result.error_code == 'tts.placement_unsupported_by_gateway'
    assert len(calls) == 1


def test_load_restart_poll_and_dedup_retain_requested_map(monkeypatch):
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'parts': PARTS})
    auto_map = dict.fromkeys(PARTS, 'cuda:1')
    workers = [SimpleNamespace(worker_id='auto', model='bark', device='cuda:1',
        precision='auto', placement=auto_map, placement_source='auto', status='ready', port=8000)]
    calls = []

    async def spawn(model, device, precision, **options):
        calls.append((model, device, precision, options))
        worker = SimpleNamespace(worker_id='new-' + str(len(calls)), model=model, device=device,
            precision=precision, placement=options.get('placement', auto_map),
            placement_source='explicit' if options.get('placement') else 'auto', status='ready', port=8001)
        workers.append(worker)
        return worker

    async def kill(key):
        workers[:] = [row for row in workers if row.worker_id != key]
        return True

    registry = SimpleNamespace(workers_for_model=lambda _: workers, get_ready_workers=lambda _: workers,
        all_workers=lambda: workers, begin_stop=lambda _: 'ready',
        get=lambda key: next((row for row in workers if row.worker_id == key), None))
    manager = SimpleNamespace(registry=registry, spawn_worker=spawn, kill_worker=kill,
        assess_device_capacity=lambda *args, **kwargs: {'status': 'ready'})
    ns = gateway(manager)

    async def run():
        pending = await ns['load_model']('bark', 'cuda:1', wait=False, placement=MAP)
        assert json.loads(pending.body)['placement_source'] == 'explicit'
        assert json.loads(pending.body)['placement'] == MAP
        assert pending.status_code == 202
        poll = parse_qs(urlsplit(json.loads(pending.body)['poll_url']).query)
        assert json.loads(poll['placement'][0]) == MAP
        await asyncio.sleep(0)
        loaded = await ns['load_model']('bark', 'cuda:1', placement=MAP)
        assert loaded['workers'] == ['new-1'] and len(calls) == 1
        ready = await ns['ready']('bark', device='cuda:1', placement=poll['placement'][0])
        assert ready['workers'] == ['new-1']
        status = await ns['models_status']()
        assert status['models']['bark']['workers'][-1]['placement'] == MAP
        await ns['restart_worker']('new-1')
        assert calls[-1][3]['placement'] == MAP
        await ns['restart_worker']('auto')
        assert calls[-1][3] == {}  # automatic workers re-plan
        key = ns['_model_load_key']('bark', 'cuda:1', placement=MAP)
        assert key == ns['_model_load_key']('bark', 'cuda:1', placement=dict(reversed(list(MAP.items()))))
        assert key != ns['_model_load_key']('bark', 'cuda:1')
        assert key != ns['_model_load_key']('bark', 'cuda:1', placement={**MAP, 'codec': 'cpu'})
    asyncio.run(run())


def test_bad_or_unavailable_map_has_named_422_before_background_load(monkeypatch):
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'parts': PARTS})
    manager = SimpleNamespace(registry=SimpleNamespace(workers_for_model=lambda _: []),
        assess_device_capacity=lambda *args, **kwargs: {'status': 'blocked', 'free_mb': 1000,
            'reason': 'GPU1 has insufficient memory'})
    ns = gateway(manager)

    async def run():
        for placement, expected_status in (({'codec': 'cuda:1'}, 422), (MAP, 409)):
            with pytest.raises(HTTPException) as failure:
                await ns['load_model']('bark', wait=False, placement=placement)
            assert failure.value.status_code == expected_status
        assert 'insufficient memory' in failure.value.detail
        assert ns['_model_load_tasks'] == {}
    asyncio.run(run())


def test_manager_rechecks_exact_map_under_all_device_locks(manager_env, monkeypatch):
    import worker_manager as module
    manager, _ = manager_env
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'parts': PARTS})
    monkeypatch.setattr(module, 'require_observed_runtime_content', lambda _: None)
    monkeypatch.setattr(manager, 'detect_devices', lambda **kwargs: devices())
    observed = []
    original = manager.assess_device_capacity

    def assess(*args, **kwargs):
        observed.append((dict(kwargs['placement']), {key: lock.locked() for key, lock in manager._device_load_locks.items()}))
        return original(*args, **kwargs)

    async def spawn(*args, **kwargs):
        assert kwargs['placement'] == MAP and kwargs['placement_source'] == 'explicit'
        assert all(manager._device_load_locks[key].locked() for key in ('cuda:0', 'cuda:1'))
        return 'admitted'

    monkeypatch.setattr(manager, 'assess_device_capacity', assess)
    monkeypatch.setattr(manager, '_spawn_worker_unlocked', spawn)
    assert asyncio.run(manager.spawn_worker('bark', 'cuda:1', placement=MAP)) == 'admitted'
    assert len(observed) >= 2 and all(item[0] == MAP for item in observed)
    assert all(observed[-1][1].values())
    assert not any(lock.locked() for lock in manager._device_load_locks.values())


def test_automatic_preview_agrees_with_cpu_fallback_and_base_whisper_admission(manager_env, monkeypatch):
    from agent_rocko.tts_capacity_preflight import review_tts_capacity
    manager, _ = manager_env
    monkeypatch.setenv('TTS_SERVER_GPU_RESERVE_GB', '1.5')
    inventory = [{'id': 'cuda:0', 'vram_free_mb': 3072}]
    monkeypatch.setattr(manager, 'detect_devices', lambda **kwargs: inventory)
    public = review_tts_capacity('whisper', None, observe_devices=lambda: inventory)
    private = manager.assess_device_capacity('whisper', None)
    assert public['status'] == private['status'] == 'ready'
    assert public['estimate_mb'] == private['estimate_mb'] == 1024
    assert public['required_mb'] == private['required_mb'] == 2560
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'cpu_fallback': True})
    for required in (False, True):
        monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'requires_gpu': required})
        public = review_tts_capacity('bark', None, observe_devices=lambda: inventory)
        private = manager.assess_device_capacity('bark', None)
        assert public['status'] == private['status'] == ('blocked' if required else 'ready')
        if not required:
            assert public['device'] == private['primary'] == 'cpu'
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'parts': PARTS})
    inventory = [{'id': 'cuda:0', 'vram_free_mb': 7168}, {'id': 'cuda:1', 'vram_free_mb': 10240}]
    public = review_tts_capacity('bark', None, observe_devices=lambda: inventory)
    private = manager.assess_device_capacity('bark', None)
    assert public['status'] == private['status'] == 'ready'
    assert public['placement'] == private['placement']
    assert private['primary'] == 'cuda:1'
    inventory = []
    assert review_tts_capacity('bark', None, observe_devices=lambda: inventory)['status'] == 'blocked'
    assert manager.assess_device_capacity('bark', None)['status'] == 'blocked'


def test_cpu_primary_still_observes_gpu_parts_and_scale_preserves_custom_workers(manager_env, monkeypatch):
    manager, _ = manager_env
    parts = {'model': {'vram_gb': 2, 'cpu_ok': True}, 'codec': {'vram_gb': 1, 'cpu_ok': True}}
    monkeypatch.setitem(TTS_ENGINES, 'bark', {**TTS_ENGINES['bark'], 'parts': parts})
    probes = []
    monkeypatch.setattr(manager, 'detect_devices', lambda **kwargs: probes.append(True) or devices())
    result = manager.assess_device_capacity('bark', 'cpu', placement={'model': 'cpu', 'codec': 'cuda:1'})
    assert probes and result['status'] == 'ready' and result['placement']['codec'] == 'cuda:1'
    explicit = SimpleNamespace(worker_id='custom', model='bark', device='cuda:1', status='ready', placement_source='explicit')
    automatic = SimpleNamespace(worker_id='auto', model='bark', device='cuda:1', status='ready', placement_source='auto')
    workers = [automatic, explicit]
    monkeypatch.setattr(manager.registry, 'workers_for_model', lambda _: workers)
    stopped = []

    async def kill(key):
        stopped.append(key)
        workers[:] = [worker for worker in workers if worker.worker_id != key]
    monkeypatch.setattr(manager, 'kill_worker', kill)
    assert asyncio.run(manager.scale_model('bark', 0, 'cuda:1')) == []
    assert stopped == ['auto'] and workers == [explicit]


@pytest.mark.parametrize('primary,placement,visible,local,extra', [
    ('cuda:3', {'backbone': 'cuda:3', 'codec': 'cuda:0', 'encoder': 'cpu'}, '3,0',
     {'backbone': 'cuda:0', 'codec': 'cuda:1', 'encoder': 'cpu'}, ('cuda:0',)),
    ('cpu', {'backbone': 'cpu', 'codec': 'cuda:3', 'encoder': 'cpu'}, '3',
     {'backbone': 'cpu', 'codec': 'cuda:0', 'encoder': 'cpu'}, ('cuda:3',)),
    ('cpu', dict.fromkeys(PARTS, 'cpu'), '', None, ()),
])
def test_worker_launch_remaps_physical_devices_and_reserves_every_gpu(
        manager_env, monkeypatch, primary, placement, visible, local, extra):
    import worker_manager as module
    manager, _ = manager_env
    commands, claims = [], []
    original_popen = module.subprocess.Popen
    original_prepare = module.SpeechWorkerLaunch.prepare

    def popen(*args, **kwargs):
        commands.append((args, kwargs))
        return original_popen(*args, **kwargs)

    def prepare(*args, **kwargs):
        claims.append((args, kwargs))
        return original_prepare(*args, **kwargs)

    monkeypatch.setattr(module.subprocess, 'Popen', popen)
    monkeypatch.setattr(module.SpeechWorkerLaunch, 'prepare', prepare)
    monkeypatch.setenv('CUDA_VISIBLE_DEVICES', '7')  # inherited visibility must not leak
    monkeypatch.setenv('TTS_WORKER_PLACEMENT', '{"stale":"cuda:7"}')

    async def run():
        worker = await manager._spawn_worker_unlocked('bark', primary, placement=placement, placement_source='explicit')
        try:
            env = commands[0][1]['env']
            assert env['CUDA_VISIBLE_DEVICES'] == visible
            assert (json.loads(env['TTS_WORKER_PLACEMENT']) if 'TTS_WORKER_PLACEMENT' in env else None) == local
            assert claims[0][1].get('extra_devices', ()) == extra
            assert worker.placement == placement and worker.placement_source == 'explicit'
        finally:
            await manager._force_kill(worker)
    asyncio.run(run())
