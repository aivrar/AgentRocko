"""Source355: model-storage refusals before any disk exists say why: the native tool's own words (prepare) and what the
launcher status call did (the runtime guardian gate). Fakes only; nothing elevates, mounts or formats."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows storage scripts')
TARGETS = '["components", "managed", "native_artifacts", "releases", "sdk_runtimes", "tts_cache"]'
NUL = chr(0)

PREPARE = r'''
param([string]$Repository, [string]$Install, [string]$Kind, [string]$Mode, [string]$Status, [string]$CallsFile,
      [string]$MessageFile)
$ErrorActionPreference = 'Stop'
$global:ArCalls = New-Object 'Collections.Generic.List[string]'
function Get-ChildItem { param([string]$Path, [string]$LiteralPath, [switch]$Directory, [switch]$Force)
    if ($LiteralPath) { return Microsoft.PowerShell.Management\Get-ChildItem -LiteralPath $LiteralPath -Directory -Force }
    return [pscustomobject]@{DistributionName='linbox-Agent_Rocko'; BasePath=$Install} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function Start-Process {
    param($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru, $RedirectStandardOutput, $RedirectStandardError)
    if ($ArgumentList -cne '--guardian-status') { throw 'Only read-only status is permitted' }
    Copy-Item -LiteralPath $Status -Destination $RedirectStandardOutput
    [IO.File]::WriteAllText($RedirectStandardError, '')
    $fake = [pscustomobject]@{ExitCode=0; Handle=1}
    $fake | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($Timeout) return $true }
    $fake | Add-Member -MemberType ScriptMethod -Name Refresh -Value {}
    return $fake
}
function wsl.exe {
    $global:ArCalls.Add(($args -join ' '))
    $global:LASTEXITCODE = 0
    if ($args -contains 'wslpath') {
        if ($Mode -eq 'wslpath') {
            # wsl.exe's own messages arrive as UTF-16 read as bytes: a NUL after every character.
            $global:LASTEXITCODE = 1
            return ((('There is no distribution with the supplied name.').ToCharArray() | ForEach-Object { "$_`0" }) -join '')
        }
        return '/mnt/test/portable'
    }
    if ($args -contains '-c') {
        if ($Mode -eq 'policy') { & cmd.exe /c "echo ModuleNotFoundError: No module named 'agent_rocko' 1>&2 & exit /b 1"; return }
        return $env:AR_TEST_TARGETS
    }
    if ($args -contains 'inventory') {
        & cmd.exe /c ("echo " + ('x' * 400) + " END-OF-ERROR 1>&2 & exit /b 2"); return
    }
    throw "unexpected wsl call: $($args -join ' ')"
}
function diskpart.exe { throw 'No disk may be created' }
try {
    & (Join-Path $Repository 'packaging/windows/prepare_model_storage.ps1') -InstallRoot $Install -VolumeKind $Kind
} catch {
    [IO.File]::WriteAllText($MessageFile, $_.Exception.Message); exit 1
} finally {
    [IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArCalls)))
}
'''


def _prepare(tmp_path, kind, mode):
    install = tmp_path / 'Portable With Spaces'
    (install / 'storage').mkdir(parents=True)
    state = install / 'guardian-state'
    state.mkdir()
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    exe = install / 'AgentRocko.exe'
    exe.write_bytes(b'qualified fixture; never executed')
    caps = {'schema': 1, 'runtime_archive_sha256': 'b' * 64, 'runtime_helper_sha256': 'c' * 64}
    journal = state / 'guardian-updates' / ('a' * 64)
    journal.mkdir(parents=True)
    (journal / 'update.json').write_text(json.dumps({'phase': 'completed', 'storage_capabilities': caps,
        'intent': {'candidate_sha256': hashlib.sha256(exe.read_bytes()).hexdigest()}}))
    status = tmp_path / 'status.json'
    status.write_text(json.dumps({'guardian_id': 'agent-rocko.windows-guardian/1', 'safe_mode': False,
        'pending_replacement': False, 'recovery_required': False, 'storage_capabilities': caps}))
    script, calls, message = tmp_path / 'fixture.ps1', tmp_path / 'calls.json', tmp_path / 'message.txt'
    script.write_text(PREPARE, encoding='utf-8')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
        str(script), '-Repository', str(ROOT), '-Install', str(install), '-Kind', kind, '-Mode', mode,
        '-Status', str(status), '-CallsFile', str(calls), '-MessageFile', str(message)],
        capture_output=True, text=True, timeout=60, env={**os.environ, 'AR_TEST_TARGETS': TARGETS})
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert sorted(path.name for path in (install / 'storage').iterdir()) == []  # No disk, pending file or guard.
    return message.read_text(encoding='utf-8'), json.loads(calls.read_text())


def test_a_wslpath_refusal_carries_wsl_words_without_nuls(tmp_path):
    message, calls = _prepare(tmp_path, 'models', 'wslpath')
    assert message == 'Cannot resolve portable source path. Exit 1: There is no distribution with the supplied name.'
    assert len(calls) == 1


def test_a_policy_import_refusal_carries_python_words(tmp_path):
    message, calls = _prepare(tmp_path, 'runtimes', 'policy')
    assert message == ("Install the qualified runtime-storage source update before preparing its disk. Exit 1: "
                       "ModuleNotFoundError: No module named 'agent_rocko'")
    assert len(calls) == 2


def test_an_inventory_refusal_keeps_the_end_of_long_words_within_300_and_the_earlier_values_are_unchanged(tmp_path):
    # Models Prepare: the runtimes path cannot reach the inventory on PowerShell 5.1 (roots check, reported apart).
    message, calls = _prepare(tmp_path, 'models', 'inventory')
    assert message.startswith('Cannot inventory block devices. Exit 2: ...xxx'), message
    assert message.endswith('xxx END-OF-ERROR') and len(message) == 300 and '\n' not in message, (len(message), message)
    # The successful wslpath value is used exactly as before: the inventory runs on the resolved root.
    assert len(calls) == 2 and calls[1].endswith('/mnt/test/portable/packaging/linux/initialize_model_volume.py inventory'), calls


GATE = r'''
param([string]$Repository, [string]$Install, [string]$Mode, [string]$MessageFile)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
function Assert-Plain([string]$Path) { }
function Start-Process {
    param($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru, $RedirectStandardOutput, $RedirectStandardError)
    [IO.File]::WriteAllText($RedirectStandardOutput, '{"partial":1')
    $words = if ($Mode -eq 'exit') { "first`0 line`r`n" + ('y' * 300) } else { 'still waiting for something' }
    [IO.File]::WriteAllText($RedirectStandardError, $words)
    $fake = [pscustomobject]@{ExitCode=$(if ($Mode -eq 'exit') { 3 } else { $null }); Handle=1}
    $fake | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($Timeout) return ($Mode -ne 'timeout') }
    $fake | Add-Member -MemberType ScriptMethod -Name Kill -Value {}
    $fake | Add-Member -MemberType ScriptMethod -Name Refresh -Value {}
    return $fake
}
. (Join-Path $Repository 'packaging/windows/runtime_storage_guardian.ps1')
try { Assert-RuntimeStorageGuardian $Install } catch { [IO.File]::WriteAllText($MessageFile, $_.Exception.Message); exit 1 }
'''


@pytest.mark.parametrize('mode', ['timeout', 'exit'])
def test_a_failed_status_call_says_what_it_saw_and_removes_its_files(tmp_path, mode):
    install = tmp_path / 'Portable With Spaces'
    (install / 'guardian-state').mkdir(parents=True)
    (install / 'AgentRocko.exe').write_bytes(b'fixture; never executed')
    script, saved = tmp_path / 'gate.ps1', tmp_path / 'message.txt'
    script.write_text(GATE, encoding='utf-8')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
        str(script), '-Repository', str(ROOT), '-Install', str(install), '-Mode', mode, '-MessageFile', str(saved)],
        capture_output=True, text=True, timeout=60)
    assert result.returncode == 1, (result.stdout, result.stderr)
    message = saved.read_text(encoding='utf-8')
    if mode == 'timeout':
        assert message.startswith('AR launcher storage-capability check timed out; nothing was moved. ('), message
        assert message.endswith(' ms, stdout 12 bytes, stderr: still waiting for something)'), message
        assert 'exit' not in message.split('moved. (', 1)[1]
    else:
        assert message.startswith(
            'AR launcher storage-capability check failed; update the launcher before moving runtimes. ('), message
        assert ' ms, exit 3, stdout 12 bytes, stderr: first line ' + 'y' * 20 in message, message
        assert NUL not in message and '\n' not in message and len(message) <= 300, (len(message), message)
    assert not list((install / 'guardian-state').glob('runtime-capability-*'))
