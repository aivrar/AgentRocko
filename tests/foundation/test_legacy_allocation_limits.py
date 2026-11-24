from pathlib import Path

import pytest

from agent_rocko import linux_allocation_limits as limits
from .test_linux_allocation_limits import fixture_tree, GIB

UNLIMITED = (1 << 63)-4096


def legacy_tree(tmp_path, monkeypatch, *, hybrid=True, reverse=False):
    proc, unified_root, _ = fixture_tree(tmp_path, monkeypatch)
    mounts = {name: tmp_path/name for name in ('memory', 'cpu')}
    absolute = limits._absolute
    mapped = {str(path).replace('\\', '/'): path for path in mounts.values()}
    monkeypatch.setattr(limits, '_absolute', lambda value: mapped[value] if value in mapped else absolute(value))
    rows = ['3:memory:/tenant:group/parent/worker', '2:cpu,cpuacct:/tenant:group/parent/worker']
    if hybrid: rows.append('0::/parent/worker')
    if reverse: rows.reverse()
    (proc/'self/cgroup').write_text('\n'.join(rows)+'\n')
    for name, root in mounts.items():
        leaf = root/'parent'/'worker'; leaf.mkdir(parents=True)
        for path in (root, leaf.parent, leaf):
            if name == 'memory':
                (path/'memory.limit_in_bytes').write_text(str(UNLIMITED))
                (path/'memory.usage_in_bytes').write_text('0')
                (path/'memory.use_hierarchy').write_text('1')
            else:
                (path/'cpu.cfs_quota_us').write_text('-1')
                (path/'cpu.cfs_period_us').write_text('100000')
        encoded = str(root).replace('\\', '/').replace(' ', '\\040')
        with (proc/'self/mountinfo').open('a') as stream:
            stream.write(f'2 0 0:2 /tenant:group {encoded} rw - cgroup cgroup rw,{name}\n')
    return proc, mounts['memory']/'parent'/'worker', mounts['cpu']/'parent'/'worker'


def memory(path, maximum, used, prefix='memory'):
    (path/(prefix+'.limit_in_bytes')).write_text(str(maximum))
    (path/(prefix+'.usage_in_bytes')).write_text(str(used))


@pytest.mark.parametrize('hybrid', [False, True])
@pytest.mark.parametrize('reverse', [False, True])
def test_legacy_and_hybrid_enforce_tighter_visible_memory_and_cpu_ancestors(tmp_path, monkeypatch, hybrid, reverse):
    proc, ram, cpu = legacy_tree(tmp_path, monkeypatch, hybrid=hybrid, reverse=reverse)
    memory(ram, 8*GIB, 7*GIB)
    memory(ram.parent, 4*GIB, 7*GIB//2)
    (cpu/'cpu.cfs_quota_us').write_text('200000')
    (cpu.parent/'cpu.cfs_quota_us').write_text('150000')
    result = limits.effective_allocation_limits(proc)
    assert result['memory_limit_bytes'] == 4*GIB
    assert result['memory_available_bytes'] == GIB//2
    assert result['cpu_capacity_millicores'] == 1500
    assert result['ancestors_checked'] == (9 if hybrid else 6)


def test_legacy_unlimited_does_not_create_ram_or_cpu_capacity(tmp_path, monkeypatch):
    proc, _, _ = legacy_tree(tmp_path, monkeypatch)
    result = limits.effective_allocation_limits(proc)
    assert result['memory_limit_bytes'] is result['memory_available_bytes'] is None
    assert result['cpu_capacity_millicores'] == 4000


def test_legacy_memsw_usage_is_an_additional_constraint_not_extra_ram(tmp_path, monkeypatch):
    proc, ram, _ = legacy_tree(tmp_path, monkeypatch)
    memory(ram, 8*GIB, 2*GIB)
    memory(ram, 9*GIB, 35*GIB//4, 'memory.memsw')
    result = limits.effective_allocation_limits(proc)
    assert result['memory_limit_bytes'] == 8*GIB
    assert result['memory_available_bytes'] == GIB//4


@pytest.mark.parametrize('bad', ['missing_usage', 'bad_usage', 'bad_hierarchy', 'bad_quota', 'zero_period'])
def test_legacy_unavailable_counters_never_return_healthy_capacity(tmp_path, monkeypatch, bad):
    proc, ram, cpu = legacy_tree(tmp_path, monkeypatch)
    memory(ram, 8*GIB, 2*GIB)
    if bad == 'missing_usage': (ram/'memory.usage_in_bytes').unlink()
    if bad == 'bad_usage': (ram/'memory.usage_in_bytes').write_text('-1')
    if bad == 'bad_hierarchy': (ram/'memory.use_hierarchy').write_text('maybe')
    if bad == 'bad_quota': (cpu/'cpu.cfs_quota_us').write_text('-2')
    if bad == 'zero_period': (cpu/'cpu.cfs_period_us').write_text('0')
    with pytest.raises((OSError, RuntimeError)):
        limits.effective_allocation_limits(proc)


def test_legacy_changing_cpu_limit_refuses_observation(tmp_path, monkeypatch):
    proc, _, cpu = legacy_tree(tmp_path, monkeypatch)
    original = limits._read
    def read(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if path == cpu/'cpu.cfs_period_us':
            (cpu/'cpu.cfs_quota_us').write_text('100000')
        return value
    monkeypatch.setattr(limits, '_read', read)
    with pytest.raises(RuntimeError, match='changed'):
        limits.effective_allocation_limits(proc)


def test_legacy_nonhierarchical_parent_does_not_count_unrelated_usage(tmp_path, monkeypatch):
    proc, ram, _ = legacy_tree(tmp_path, monkeypatch)
    memory(ram, 8*GIB, 7*GIB)
    memory(ram.parent, GIB, GIB)
    (ram.parent/'memory.use_hierarchy').write_text('0')
    assert limits.effective_allocation_limits(proc)['memory_available_bytes'] == GIB
