"""Source357: when wsl refuses to attach a disk (or to detach the model disk), model-storage.log gets a 'failed' row that
names the disk and keeps wsl's own words, and the window that asked prints it. Windows PowerShell 5.1 runs the real
script; elevation is a stand-in (Start-Process is shadowed so the real encoded command runs in a plain child whose
principal reports Administrator) and wsl.exe is a stand-in function, so nothing prompts, mounts or is elevated."""
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    os.name != 'nt' or ctypes.windll.shell32.IsUserAnAdmin(),
    reason='Needs an unelevated Windows session so the script takes its elevation branch; never prompts')

REFUSAL = ('The disk could not be attached. Error code: Wsl/Service/AttachDisk/MountDisk/HCS/'
           'ERROR_SHARING_VIOLATION')
NOT_MOUNTED = 'ValueError: configured runtimes.vhdx is not mounted; startup must not write into the app disk'

FAKES = r'''
$global:ArCalls = New-Object 'Collections.Generic.List[string]'
function New-Object {
    param([string]$TypeName, [object[]]$ArgumentList)
    if ($TypeName -eq 'Security.Principal.WindowsPrincipal' -and $Elevated) {
        return [pscustomobject]@{} | Add-Member -MemberType ScriptMethod -Name IsInRole -Value { $true } -PassThru
    }
    if ($null -eq $ArgumentList) { return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName }
    return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName -ArgumentList $ArgumentList
}
function Get-ChildItem { param([string]$Path) return [pscustomobject]@{DistributionName=$Distro; BasePath=$Install} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function Nul([string]$Text) { return (($Text.ToCharArray() | ForEach-Object { "$_`0" }) -join '') }
function wsl.exe {
    $line = $args -join ' '
    $global:ArCalls.Add($line)
    $global:LASTEXITCODE = 0
    if ($line -like '-d *wslpath -a *') { Write-Output '/mnt/test/portable'; return }
    if ($line -like '-d *inspect*') {  # Either disk's probe: not mounted (a fresh VM), as Python says it on stderr.
        Write-Error ('Traceback (most recent call last):' + "`n" + '  File "<string>", line 1, in <module>' + "`n" + $env:AR_NOT_MOUNTED)
        $global:LASTEXITCODE = 1
        return
    }
    $refuse = ($Wsl -eq 'second' -and $line -like '--mount*agent-rocko-runtimes-*') -or
              ($Wsl -eq 'long' -and $line -like '--mount*agent-rocko-runtimes-*') -or
              ($Wsl -eq 'unmount' -and $line -like '--unmount*')
    if ($refuse) {
        $text = if ($Wsl -eq 'long') { ('x' * 400) + ' ' + $env:AR_REFUSAL } else { $env:AR_REFUSAL }
        Write-Output (Nul $text)
        Write-Output (Nul '')
        $global:LASTEXITCODE = -1
        return
    }
    if ($line -like '--mount*') { Write-Output (Nul 'The operation completed successfully.') }
}
'''

CHILD = r'''
param([string]$Encoded, [string]$Install, [string]$Distro, [string]$Wsl, [string]$CallsFile)
$Elevated = $true
''' + FAKES + r'''
try { Invoke-Expression ([Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($Encoded))) }
finally { [IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArCalls))) }
'''

PARENT = r'''
param([string]$Script, [string]$Install, [string]$Action, [string]$Child, [string]$Distro, [string]$Wsl, [string]$CallsFile)
$ErrorActionPreference = 'Stop'
$Elevated = $false
''' + FAKES + r'''
function Start-Process {
    param([string]$FilePath, [string]$Verb, [string]$WindowStyle, [switch]$PassThru, [object[]]$ArgumentList)
    if ($Verb -cne 'RunAs') { throw 'stand-in expects the elevation request' }
    $encoded = $ArgumentList[[Array]::IndexOf($ArgumentList, '-EncodedCommand') + 1]
    $process = Microsoft.PowerShell.Management\Start-Process -FilePath 'powershell.exe' -PassThru -NoNewWindow -ArgumentList @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$Child`"", '-Encoded', $encoded,
        '-Install', "`"$Install`"", '-Distro', $Distro, '-Wsl', $Wsl, '-CallsFile', "`"$CallsFile`"")
    $null = $process.Handle
    return $process
}
try { & $Script -Action $Action -InstallRoot $Install; $code = $LASTEXITCODE }
finally { if ($Action -eq 'Detach') { [IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArCalls))) } }
exit $code
'''


def _install(tmp_path):
    install = tmp_path / "Portable With Spaces's"
    windows = install / 'packaging' / 'windows'
    windows.mkdir(parents=True)
    for name in ('manage_model_storage.ps1', 'model_storage_instance.ps1', 'prepare_model_storage.ps1',
                 'runtime_storage_guardian.ps1'):
        shutil.copyfile(ROOT / 'packaging' / 'windows' / name, windows / name)
    linux = install / 'packaging' / 'linux'
    linux.mkdir()
    for name in ('model_volume.py', 'runtime_volume.py'):  # Source362: Attach checks each disk with these.
        shutil.copyfile(ROOT / 'packaging' / 'linux' / name, linux / name)
    (install / 'guardian-state').mkdir()
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    storage = install / 'storage'
    storage.mkdir()
    for kind, header, volume in (('models', 'AGENT_ROCKO_MODEL_VOLUME', 'a'), ('runtimes', 'AGENT_ROCKO_RUNTIME_VOLUME', 'b')):
        (storage / f'{kind}.vhdx').write_bytes(b'disk sentinel')
        (storage / f'{kind}.guard').write_text(f'{header}\t1\nvolume_id\t{volume * 32}\n'
                                               'filesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n')
    return install


def _run(tmp_path, install, action, wsl):
    child, parent, calls = tmp_path / 'child.ps1', tmp_path / 'parent.ps1', tmp_path / 'calls.json'
    child.write_text(CHILD, encoding='utf-8')
    parent.write_text(PARENT, encoding='utf-8')
    result = subprocess.run(
        ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(parent),
         '-Script', str(install / 'packaging' / 'windows' / 'manage_model_storage.ps1'), '-Install', str(install),
         '-Action', action, '-Child', str(child), '-Distro', 'linbox-Agent_Rocko', '-Wsl', wsl, '-CallsFile', str(calls)],
        capture_output=True, text=True, timeout=120,
        env={**os.environ, 'AR_REFUSAL': REFUSAL, 'AR_NOT_MOUNTED': NOT_MOUNTED})
    log = install / 'guardian-state' / 'model-storage.log'
    rows = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []
    return result, rows, (json.loads(calls.read_text()) if calls.exists() else None)


def _code(result):
    return result.returncode if result.returncode < 2 ** 31 else result.returncode - 2 ** 32


def test_a_refused_runtimes_mount_names_the_disk_and_keeps_wsl_words_and_the_probe(tmp_path):
    """The model disk mounts, the runtimes probe finds it not mounted, and wsl refuses the runtimes mount (-1, its
    words with NULs). The failed row names the runtimes disk with wsl's words in one clean line, keeps the probe's last
    words, and the asking window prints it; the exit code is wsl's, as before."""
    install = _install(tmp_path)
    result, rows, calls = _run(tmp_path, install, 'Attach', 'second')
    assert _code(result) == -1, (result.stdout, result.stderr)
    assert [call.split()[0] for call in calls] == ['-d', '-d', '--mount', '-d', '--mount']
    assert 'agent-rocko-models-' + 'a' * 32 in calls[2] and 'agent-rocko-runtimes-' + 'b' * 32 in calls[4]
    [failed] = [row for row in rows if row['stage'] == 'failed']
    message = 'Could not attach the runtimes disk (wsl --mount exit -1): ' + REFUSAL
    assert failed['message'] == message, failed
    assert failed['action'] == 'Attach' and failed['elevated'] is True
    assert failed['exit_code'] == -1 and failed['native_exit_code'] == -1
    assert failed['probe'].endswith(NOT_MOUNTED) and '\x00' not in failed['probe'] and len(failed['probe']) <= 200
    assert f'Model storage stopped: {message} (last native exit code -1)' in result.stdout, result.stdout
    assert 'completed' not in [row['stage'] for row in rows if row['elevated']], 'a refusal is never "completed"'


def test_long_words_keep_their_end_and_the_row_stays_one_line_of_at_most_300(tmp_path):
    install = _install(tmp_path)
    result, rows, _ = _run(tmp_path, install, 'Attach', 'long')
    assert _code(result) == -1
    [failed] = [row for row in rows if row['stage'] == 'failed']
    assert failed['message'].startswith('Could not attach the runtimes disk (wsl --mount exit -1): ...xxx')
    assert failed['message'].endswith('ERROR_SHARING_VIOLATION') and len(failed['message']) <= 300
    assert '\n' not in failed['message'] and '\x00' not in failed['message']


def test_both_disks_attaching_writes_no_failure_row(tmp_path):
    install = _install(tmp_path)
    result, rows, calls = _run(tmp_path, install, 'Attach', 'ok')
    assert _code(result) == 0, (result.stdout, result.stderr)
    assert [row['stage'] for row in rows] == ['started', 'elevation_requested', 'started', 'completed']
    assert [call.split()[0] for call in calls] == ['-d', '-d', '--mount', '-d', '--mount']
    assert 'Model storage stopped' not in result.stdout


def test_a_refused_model_disk_detach_names_the_disk_and_keeps_wsl_words(tmp_path):
    install = _install(tmp_path)
    result, rows, calls = _run(tmp_path, install, 'Detach', 'unmount')
    assert _code(result) == -1, (result.stdout, result.stderr)
    assert calls[-1] == '--unmount models.vhdx' and 'model_volume.py unbind' in calls[0]
    [failed] = [row for row in rows if row['stage'] == 'failed']
    message = 'Could not detach the models disk (wsl --unmount exit -1): ' + REFUSAL
    assert failed['message'] == message and failed['elevated'] is False and failed['exit_code'] == -1
    assert f'Model storage stopped: {message}' in result.stdout, result.stdout
    assert [row['stage'] for row in rows] == ['started', 'failed']


def test_a_detach_that_works_still_writes_completed(tmp_path):
    install = _install(tmp_path)
    result, rows, calls = _run(tmp_path, install, 'Detach', 'ok')
    assert _code(result) == 0, (result.stdout, result.stderr)
    assert [row['stage'] for row in rows] == ['started', 'completed'] and calls[-1] == '--unmount models.vhdx'
