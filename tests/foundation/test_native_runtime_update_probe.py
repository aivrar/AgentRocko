"""Native cancellation owns probe descendants, not just the installer parent."""
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from agent_rocko.process_identity import observe_process_identity
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from .test_resource_governed_native_process import _broker, _request


@pytest.mark.skipif(sys.platform != 'linux', reason='Native runtime installations use Linux process groups')
def test_cancel_native_probe_stops_inherited_group_before_releasing_resources(tmp_path):
    probe = tmp_path / 'probe'
    marker = tmp_path / 'child-pid'
    probe.write_text(f'#!/bin/sh\necho $$ > "{marker}"\nsleep 60\n')
    probe.chmod(0o700)
    wrapper = tmp_path / 'parent.py'
    source = Path(__file__).resolve().parents[2] / 'src'
    wrapper.write_text(f'''import sys
sys.path.insert(0, {str(source)!r})
from pathlib import Path
from types import SimpleNamespace
from agent_rocko.native_runtime_update_worker import ParentOwnedProbe
ParentOwnedProbe(SimpleNamespace(lease_id='parent', fencing_token=1)).verify(
    Path({str(probe)!r}), (), expected_stdout_utf8=b'', timeout_seconds=60, phase='prepared')
''')
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / 'logs')
    cancel = threading.Event()
    observed = []
    def when_ready():
        deadline = time.monotonic() + 10
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        if marker.exists():
            pid = int(marker.read_text())
            observed.append((pid, os.getpgid(pid)))
        cancel.set()
    watcher = threading.Thread(target=when_ready)
    watcher.start()
    result = runner.run(_request('native-update-probe'), [sys.executable, '-I', '-B', str(wrapper)],
                        cwd=tmp_path, timeout_seconds=15, cancellation=cancel)
    watcher.join(2)
    assert len(observed) == 1
    assert observed[0][1] == result.pid  # Probe inherited the contained installer group.
    assert result.status == 'cancelled'
    assert observe_process_identity(observed[0][0], observed_at_ns=time.time_ns()).state != 'running'
    assert broker.active_leases() == ()
