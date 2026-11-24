from pathlib import Path

import pytest

from agent_rocko import self_build_behavioral_qualification as gate


@pytest.mark.parametrize('missing', ['memory.memsw.limit_in_bytes', 'memory.memsw.failcnt'])
def test_v1_missing_swap_accounting_refuses_enforcement(tmp_path, monkeypatch, missing):
    """Model absent kernel interfaces without modifying actual host controllers."""
    mounts = {}
    for controller in ('memory', 'pids', 'cpu', 'freezer'):
        mount = tmp_path/controller
        mount.mkdir()
        mounts[mount] = ('cgroup', {controller})
    monkeypatch.setattr(gate, '_cgroup_mounts', lambda: mounts)
    monkeypatch.setattr(gate.os, 'pidfd_open', lambda pid: None, raising=False)
    monkeypatch.setattr(gate.signal, 'pidfd_send_signal', lambda *args: None, raising=False)
    original_leaf = gate._AggregateContainment._leaf
    controls = {
        'memory': {'memory.limit_in_bytes':'0', 'memory.memsw.limit_in_bytes':'0',
                   'memory.failcnt':'0', 'memory.memsw.failcnt':'0'},
        'pids': {'pids.max':'max', 'pids.events':'max 0'},
        'cpu': {'cpu.cfs_period_us':'100000', 'cpu.cfs_quota_us':'-1'},
        'freezer': {'freezer.state':'THAWED'},
    }
    def fake_leaf(owner, mount):
        leaf = original_leaf(owner, mount)
        (leaf/'cgroup.procs').write_text('')
        for name, value in controls[mount.name].items():
            if name != missing:
                (leaf/name).write_text(value)
        return leaf
    monkeypatch.setattr(gate._AggregateContainment, '_leaf', fake_leaf)
    original_set = gate._set_control
    def kernel_set(path, value):
        # A cgroup filesystem refuses creation of an unsupported control.
        if not Path(path).exists():
            raise FileNotFoundError(str(path))
        original_set(path, value)
    monkeypatch.setattr(gate, '_set_control', kernel_set)
    containment = gate._AggregateContainment()
    with pytest.raises((FileNotFoundError, RuntimeError), match='memsw|swap'):
        containment.setup()
        containment.counters()
