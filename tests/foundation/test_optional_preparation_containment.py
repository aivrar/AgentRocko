"""Cancellation fences a build's grandchildren before its resource release."""
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import threading
import time

import pytest

from agent_rocko.process_identity import observe_process_identity
from agent_rocko.resource_governed_native_process import ResourceGovernedNativeProcessRunner
from .test_resource_governed_native_process import _broker, _request


@pytest.mark.skipif(sys.platform != "linux", reason="Native preparation runs inside Linux process groups")
def test_cancel_preparation_fences_child_and_grandchild_before_release(tmp_path):
    broker = _broker(tmp_path)
    runner = ResourceGovernedNativeProcessRunner(broker, tmp_path / "logs")
    request = _request("optional-preparation")
    request = replace(request, requested=replace(request.requested, process_slots=4))
    admission = broker.admit(request, now_ns=time.time_ns())
    assert admission.admitted and admission.receipt is not None
    receipt_path = tmp_path / "parent-receipt.json"
    receipt_path.write_text(json.dumps(admission.receipt.as_dict()))
    marker = tmp_path / "build-pids.json"
    child = tmp_path / "build.py"
    child.write_text(f'''import json, os, subprocess, sys, time
grandchild = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
with open({str(marker)!r}, 'w') as stream:
    json.dump([os.getpid(), grandchild.pid], stream)
time.sleep(60)
''')
    source = Path(__file__).resolve().parents[2] / "src"
    wrapper = tmp_path / "worker.py"
    wrapper.write_text(f'''import json, sys
sys.path.insert(0, {str(source)!r})
from agent_rocko.global_resource_contracts import GlobalResourceLeaseReceipt
from agent_rocko.optional_native_installation import ParentOwnedPreparationRunner
from pathlib import Path
receipt = GlobalResourceLeaseReceipt.from_dict(json.loads(Path({str(receipt_path)!r}).read_text()))
ParentOwnedPreparationRunner(receipt, Path({str(tmp_path / 'preparation-logs')!r})).run(
    'build', [sys.executable, '-I', '-B', {str(child)!r}], cwd=Path({str(tmp_path)!r}), timeout_seconds=60)
''')
    cancellation = threading.Event()
    observed = []
    def cancel_when_ready():
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            try:
                observed.extend(json.loads(marker.read_text()))
                break
            except (FileNotFoundError, json.JSONDecodeError):
                time.sleep(.02)
        cancellation.set()
    watcher = threading.Thread(target=cancel_when_ready)
    watcher.start()
    result = runner.run_admitted(admission.receipt, [sys.executable, '-I', '-B', str(wrapper)],
        cwd=tmp_path, timeout_seconds=20, cancellation=cancellation)
    watcher.join(2)
    assert len(observed) == 2
    assert result.status == "cancelled"
    assert all(observe_process_identity(pid, observed_at_ns=time.time_ns()).state != "running" for pid in observed)
    assert broker.active_leases() == ()
