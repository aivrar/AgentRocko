from pathlib import Path
from types import SimpleNamespace
import threading

import pytest

from agent_rocko import linux_allocation_limits as limits
from agent_rocko import host_resource_pressure as host
from agent_rocko.memory_pressure_counters import PressureCounters
from .test_host_pressure_admission import heavy_request

GIB=1024**3


def fixture_tree(tmp_path,monkeypatch):
    proc=tmp_path/'proc';(proc/'self').mkdir(parents=True)
    mount=tmp_path/'group mount';leaf=mount/'parent'/'worker';leaf.mkdir(parents=True)
    (proc/'self/cgroup').write_text('0::/parent/worker\n')
    encoded=str(mount).replace('\\','/').replace(' ','\\040')
    # Drive-letter paths are not Linux mountpoints; use an injected mount path
    # only in the fixture, leaving kernel-path validation covered separately.
    original=limits._absolute
    monkeypatch.setattr(limits,'_absolute',lambda value: Path(str(mount)) if value==encoded.replace('\\040',' ') else original(value))
    (proc/'self/mountinfo').write_text(f'1 0 0:1 / {encoded} rw - cgroup2 cgroup rw\n')
    monkeypatch.setattr(limits.os,'sched_getaffinity',lambda _:{0,1,2,3},raising=False)
    return proc,mount,leaf


def set_memory(path,maximum,current=None):
    (path/'memory.max').write_text(str(maximum))
    if current is not None:(path/'memory.current').write_text(str(current))


def test_nested_usage_and_tighter_ancestor_are_separate_constraints(tmp_path,monkeypatch):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    set_memory(leaf,8*GIB,7*GIB)
    set_memory(leaf.parent,4*GIB,7*GIB//2)
    (leaf.parent/'cpu.max').write_text('150000 100000')
    result=limits.effective_allocation_limits(proc)
    assert result['memory_limit_bytes']==4*GIB
    assert result['memory_available_bytes']==GIB//2
    assert result['cpu_capacity_millicores']==1500
    assert result['ancestors_checked']==3
    set_memory(leaf.parent,3*GIB,2*GIB)
    assert limits.effective_allocation_limits(proc)['memory_limit_bytes']==3*GIB


def test_unlimited_group_does_not_invent_extra_ram(tmp_path,monkeypatch):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    set_memory(leaf,'max')
    result=limits.effective_allocation_limits(proc)
    assert result['memory_limit_bytes'] is result['memory_available_bytes'] is None
    assert result['cpu_capacity_millicores']==4000


@pytest.mark.parametrize('bad',['missing_current','bad_limit','bad_current','unreadable'])
def test_finite_missing_or_malformed_counters_never_become_healthy(tmp_path,monkeypatch,bad):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    set_memory(leaf,8*GIB)
    if bad=='bad_limit':(leaf/'memory.max').write_text('garbled')
    if bad=='bad_current':(leaf/'memory.current').write_text('-1')
    if bad=='unreadable':(leaf/'memory.current').mkdir()
    with pytest.raises((OSError,RuntimeError)):
        limits.effective_allocation_limits(proc)


def test_current_above_lowered_limit_has_zero_headroom(tmp_path,monkeypatch):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    set_memory(leaf,GIB,2*GIB)
    assert limits.effective_allocation_limits(proc)['memory_available_bytes']==0


def test_counter_change_during_sample_is_refused(tmp_path,monkeypatch):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    set_memory(leaf,8*GIB,1)
    original=limits._read
    def read(path,*args,**kwargs):
        result=original(path,*args,**kwargs)
        if path==leaf/'memory.current':set_memory(leaf,4*GIB,1)
        return result
    monkeypatch.setattr(limits,'_read',read)
    with pytest.raises(RuntimeError,match='changed'):
        limits.effective_allocation_limits(proc)


def test_group_exhaustion_defers_with_ample_physical_ram_and_preserves_cleanup(monkeypatch):
    monkeypatch.setattr(host.sys,'platform','linux')
    monkeypatch.setattr(host.Path,'open',lambda *_args,**_kwargs: __import__('io').StringIO('linux'))
    monkeypatch.setattr(host,'_SAMPLING_LOCK',threading.Lock())
    monkeypatch.setattr(host,'_REFUSAL_HOLD',None)
    values=iter([PressureCounters(10,8,64*GIB,50*GIB),PressureCounters(11,8.9,64*GIB,50*GIB)])
    source=SimpleNamespace(read=lambda:None,read_pressure=lambda:next(values),read_allocation_limits=lambda:dict(
        state='available',memory_limit_bytes=8*GIB,memory_available_bytes=GIB//2,cpu_capacity_millicores=4000))
    sample=host.observe_host_headroom(counter_source=source)
    assert sample['ram_limiting_domain']=='cgroup' and sample['ram_headroom_bytes']==0
    guard=host.HostResourcePressureGuard(host_observer=lambda:sample)
    assert guard(heavy_request()).startswith('host_pressure_ram:')
    assert guard(heavy_request(admission_class='recovery')) is None
    sample['allocation_limits']['cpu_capacity_millicores']=500
    assert guard(heavy_request()).startswith('host_capacity_exceeded: requested CPU')


@pytest.mark.parametrize('path',['/../escape','relative','/safe/../escape','/safe/./entry'])
def test_membership_paths_cannot_escape(path):
    with pytest.raises(RuntimeError):limits._absolute(path)


def test_unrelated_unicode_mount_and_legacy_colon_path_are_not_misread(tmp_path,monkeypatch):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    with (proc/'self/mountinfo').open('a',encoding='utf-8') as stream:
        stream.write('2 0 0:2 / /media/\u6570\u636e rw - ext4 /dev/sdb rw\n')
    assert limits.effective_allocation_limits(proc)['state']=='available'
    (proc/'self/cgroup').write_text('3:memory:/user:group\n')
    with pytest.raises(RuntimeError,match='Legacy resource'):
        limits.effective_allocation_limits(proc)


def test_nonroot_mount_maps_membership_without_escaping_visible_root(tmp_path,monkeypatch):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    (proc/'self/cgroup').write_text('0::/tenant/parent/worker\n')
    info=proc/'self/mountinfo'
    info.write_text(info.read_text().replace('0:1 / ', '0:1 /tenant '))
    set_memory(leaf,8*GIB,7*GIB)
    result=limits.effective_allocation_limits(proc)
    assert result['ancestors_checked']==3 and result['memory_available_bytes']==GIB


@pytest.mark.parametrize('controllers',['memory','cpu','cpu,cpuacct'])
@pytest.mark.parametrize('legacy_first',[True,False])
def test_hybrid_legacy_resource_ceiling_refuses_admission_but_not_cleanup(tmp_path,monkeypatch,controllers,legacy_first):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    rows=[f'3:{controllers}:/user:group', '0::/parent/worker']
    if not legacy_first:rows.reverse()
    (proc/'self/cgroup').write_text('\n'.join(rows)+'\n')
    with pytest.raises(RuntimeError,match='Legacy resource'):
        limits.effective_allocation_limits(proc)
    guard=host.HostResourcePressureGuard(host_observer=lambda:limits.effective_allocation_limits(proc))
    assert guard(heavy_request()).startswith('host_pressure_unknown:')
    assert guard(heavy_request(admission_class='recovery')) is None


def test_hybrid_unrelated_legacy_hierarchy_keeps_valid_v2_limits(tmp_path,monkeypatch):
    proc,root,leaf=fixture_tree(tmp_path,monkeypatch)
    (proc/'self/cgroup').write_text('1:name=systemd:/user:group\n0::/parent/worker\n')
    set_memory(leaf,8*GIB,7*GIB)
    assert limits.effective_allocation_limits(proc)['memory_available_bytes']==GIB
