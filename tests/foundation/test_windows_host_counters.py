"""Exercise the actual portable Windows observer and native counter arithmetic."""
import json
import os
import subprocess

import pytest

from agent_rocko.host_resource_pressure import _WINDOWS_QUERY, _checked_host


@pytest.mark.skipif(os.name != "nt", reason="Windows host API qualification")
def test_windows_observer_and_counter_boundaries():
    # Run the exact production query, then validate arithmetic in the same
    # fixed query. There is no dependency on a system Python installation.
    checks = r'''
$zero=[uint64[]]@(0,0,0)
if ((Get-RockoCpuBusy $zero ([uint64[]]@(100,100,0))) -ne 0) { throw 'idle' }
if ((Get-RockoCpuBusy $zero ([uint64[]]@(0,100,100))) -ne 1) { throw 'busy' }
if ((Get-RockoCpuBusy $zero ([uint64[]]@(100,100,100))) -ne .5) { throw 'half' }
foreach ($values in @(@(0,0,0),@(101,100,0))) {
    $refused=$false
    try { [void](Get-RockoCpuBusy $zero ([uint64[]]$values)) } catch { $refused=$true }
    if (-not $refused) { throw 'invalid interval accepted' }
}
$refused=$false
try { [void](Get-RockoCpuBusy ([uint64[]]@(1,2,3)) ([uint64[]]@(1,1,4))) } catch { $refused=$true }
if (-not $refused) { throw 'reversal accepted' }
'''
    result = subprocess.run(
        ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", "function Add-Type { throw 'C# compilation must not be needed' }\n" + _WINDOWS_QUERY + checks],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=8, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    value = _checked_host(json.loads(result.stdout.decode("utf-8-sig")))
    assert value["ram_total_bytes"] > 0
    assert 0 <= value["ram_available_bytes"] <= value["ram_total_bytes"]
