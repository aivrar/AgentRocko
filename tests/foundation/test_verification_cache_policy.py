"""Retain useful cache only within one observed, bounded verification budget."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import mmap

import pytest

from agent_rocko import inference_model_resolution as models
from agent_rocko import isolated_python_runtime as runtimes
from agent_rocko import verification_read_cache as cache
from agent_rocko.host_resource_pressure import HostResourcePressureGuard
from .test_host_pressure_admission import heavy_request, sample


@pytest.mark.parametrize('reader', ['model', 'runtime'])
@pytest.mark.parametrize('extra_mib,retire', [(32, False), (1, True)])
def test_real_guard_observation_selects_policy_without_skipping_integrity(tmp_path, monkeypatch, reader, extra_mib, retire):
    payload=b'abcdefgh'*(1280*1024)
    path=tmp_path/'large';path.write_bytes(payload)
    calls=[]
    monkeypatch.setattr(os,'posix_fadvise',lambda *args:calls.append(args),raising=False)
    monkeypatch.setattr(os,'POSIX_FADV_DONTNEED',4,raising=False)
    request=heavy_request()
    observed=[]
    def host():
        observed.append(True)
        return sample(ram=request.requested.ram_bytes+extra_mib*1024**2)
    guard=HostResourcePressureGuard(host_observer=host)
    with cache.verification_cache_scope(request.requested.ram_bytes):
        assert guard(request) is None
        digest=models._hash_file(path)[1] if reader=='model' else runtimes._digest_file(path)
        assert digest==hashlib.sha256(payload).hexdigest()
        assert bool(calls)==retire
        summary=cache.verification_cache_observation()
        assert summary['retired_bytes' if retire else 'retained_bytes']==len(payload)
    assert len(observed)==1
    assert path.read_bytes()==payload


def test_unknown_and_nested_budgets_cannot_borrow_retention_or_reset_spending():
    block=cache.READ_CACHE_CHUNK_BYTES
    with cache.verification_cache_scope(block):
        cache.record_verification_headroom(2*block,block)
        assert not cache.retire_verified_file_cache(block)
        cache.record_verification_headroom(100*block,block)
        assert cache.retire_verified_file_cache(block)
        with cache.verification_cache_scope(block):
            assert cache.retire_verified_file_cache(block)
        assert cache.retire_verified_file_cache(block)
    assert cache.retire_verified_file_cache(block)
    with cache.verification_cache_scope(block):
        cache.record_verification_headroom(None,block)
        cache.record_verification_headroom(100*block,block+1)
        assert cache.retire_verified_file_cache(block)


def test_concurrent_verifications_have_independent_allowances():
    block=cache.READ_CACHE_CHUNK_BYTES
    def run(ample):
        with cache.verification_cache_scope(block):
            if ample:cache.record_verification_headroom(2*block,block)
            return cache.retire_verified_file_cache(block)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(run,[True,False]))==[False,True]


def test_normal_fleet_plan_scopes_existing_guard_observation(tmp_path,monkeypatch):
    from .test_inference_model_fleet import _composition,_manager,_configuration,_port
    composition=_composition(tmp_path);manager=_manager(tmp_path,composition)
    cfg=_configuration(_port());seen=[]
    composition[3].pressure_guard=HostResourcePressureGuard(
        host_observer=lambda:sample(ram=cfg.resource_request.ram_bytes+64*1024**2),
        gpu_observer=lambda:{g:amount*2 for g,amount in cfg.resource_request.vram_bytes_by_device.items()})
    original=manager.model_resolver.resolve
    def resolve(value):
        seen.append(cache.retire_verified_file_cache(16*1024**2))
        return original(value)
    monkeypatch.setattr(manager.model_resolver,'resolve',resolve)
    before=composition[3].snapshot()
    assert manager.plan_load(cfg)['status']=='review_ready'
    assert seen==[False]
    assert composition[3].snapshot()==before
    assert cache.verification_cache_observation()['policy']=='retire_unknown_headroom'


@pytest.mark.parametrize('reader', ['model', 'runtime'])
def test_many_small_runtime_files_cannot_exceed_observed_cache_budget(tmp_path, monkeypatch, reader):
    # Real package trees have thousands of files below the large-file threshold.
    # Their aggregate pages must leave the same requested load headroom intact.
    page=mmap.PAGESIZE
    payload=b'x'*(1024*1024+1)
    charge=((len(payload)+page-1)//page)*page
    calls=[]
    monkeypatch.setattr(os,'posix_fadvise',lambda *args:calls.append(args),raising=False)
    monkeypatch.setattr(os,'POSIX_FADV_DONTNEED',4,raising=False)
    with cache.verification_cache_scope(8*1024**2):
        cache.record_verification_headroom(8*1024**2+2*charge,8*1024**2)
        for index in range(4):
            path=tmp_path/str(index);path.write_bytes(payload)
            digest=models._hash_file(path)[1] if reader=='model' else runtimes._digest_file(path)
            assert digest==hashlib.sha256(payload).hexdigest()
            assert len(calls)==max(0,index-1)
        observed=cache.verification_cache_observation()
        assert observed['remaining_bytes']==0
        assert observed['retained_bytes']==2*charge
        assert observed['retired_bytes']==2*charge


@pytest.mark.parametrize('reader', ['model', 'runtime'])
@pytest.mark.parametrize('refresh_state', ['healthy', 'pressure', 'unavailable', 'stale'])
def test_long_hash_renews_only_fresh_headroom_and_never_refills_budget(tmp_path, monkeypatch, reader, refresh_state):
    from types import SimpleNamespace
    payload = b'abcdefgh'*(1280*1024)
    path = tmp_path/'long-read'; path.write_bytes(payload)
    now = [100.0]
    monkeypatch.setattr(cache, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    calls, refreshes = [], []
    monkeypatch.setattr(os, 'posix_fadvise', lambda *args: calls.append(args), raising=False)
    monkeypatch.setattr(os, 'POSIX_FADV_DONTNEED', 4, raising=False)
    original = cache.expire_retained_file_cache
    def slow_chunk(size):
        now[0] += 2
        return original(size)
    monkeypatch.setattr(cache, 'expire_retained_file_cache', slow_chunk)
    def refresh(reserved):
        refreshes.append(reserved)
        if refresh_state == 'unavailable': raise OSError('counter unavailable')
        return (reserved-1 if refresh_state == 'pressure' else 100*len(payload),
                now[0]-4 if refresh_state == 'stale' else now[0])
    reserved = len(payload)
    with cache.verification_cache_scope(reserved, refresh_headroom=refresh):
        cache.record_verification_headroom(2*reserved, reserved)
        digest = models._hash_file(path)[1] if reader=='model' else runtimes._digest_file(path)
        assert digest == hashlib.sha256(payload).hexdigest()
        assert bool(calls) == (refresh_state != 'healthy')
        assert refreshes and all(value == reserved for value in refreshes)
        if refresh_state != 'healthy':
            assert len(refreshes) == 1
            assert sum(row[2] for row in calls) == len(payload)
        # Even a much larger new sample cannot grant a second file's allowance.
        assert cache.retire_verified_file_cache(len(payload))
    assert path.read_bytes() == payload


@pytest.mark.parametrize('refusal', ['none', 'cpu', 'ram', 'commit', 'busy', 'counter'])
def test_cache_refresh_uses_host_limits_without_gpu_sampling_or_admission(monkeypatch, refusal):
    from agent_rocko import host_resource_pressure as pressure
    reserved = 1024**3
    value = sample(ram=3*reserved)
    if refusal == 'cpu': value['cpu_busy_fraction'] = 1.0
    if refusal == 'ram': value['ram_headroom_bytes'] = reserved-1
    if refusal == 'commit':
        value['domains'] = [{'domain':'windows', 'margin_bytes':0,
            'memory_details':{'commit_limit_bytes':reserved, 'commit_used_bytes':reserved}}]
    def host():
        if refusal == 'counter': raise OSError('missing counter')
        return value
    guard = HostResourcePressureGuard(host_observer=host,
        gpu_observer=lambda: pytest.fail('cache retention must not query or reserve a GPU'))
    if refusal == 'busy': pressure._SAMPLING_LOCK.acquire()
    try:
        if refusal == 'counter':
            with pytest.raises(OSError): guard.verification_cache_headroom(reserved)
        else:
            result = guard.verification_cache_headroom(reserved)
            assert (result is not None) == (refusal == 'none')
    finally:
        if refusal == 'busy': pressure._SAMPLING_LOCK.release()
    assert pressure._SAMPLING_LOCK.acquire(blocking=False)
    pressure._SAMPLING_LOCK.release()
