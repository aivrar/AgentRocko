"""Source355: an elevated model-storage run that throws leaves its reason in model-storage.log, and the unelevated
window that asked for it prints that reason. Elevation is a stand-in: Start-Process is shadowed so the real encoded
command runs in a plain child whose principal reports Administrator; nothing prompts and nothing is elevated."""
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

CHILD = r'''
param([string]$Encoded, [string]$Install, [string]$Distro, [string]$Wsl, [string]$CallsFile)
$global:ArCalls = New-Object 'Collections.Generic.List[string]'
function New-Object {
    param([string]$TypeName, [object[]]$ArgumentList)
    if ($TypeName -eq 'Security.Principal.WindowsPrincipal') {
        return [pscustomobject]@{} | Add-Member -MemberType ScriptMethod -Name IsInRole -Value { $true } -PassThru
    }
    if ($null -eq $ArgumentList) { return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName }
    return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName -ArgumentList $ArgumentList
}
function Get-ChildItem { param([string]$Path) return [pscustomobject]@{DistributionName=$Distro; BasePath=$Install} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function diskpart.exe {
    if ($Wsl -notlike 'register*') { throw 'Unexpected disk creation' }
    [IO.File]::WriteAllText((Join-Path $Install 'storage/models.vhdx'), 'prepared fixture')
    $global:LASTEXITCODE = 0
}
function Start-Process {
    param($FilePath, $ArgumentList, $Verb, $WindowStyle, [switch]$PassThru)
    if ($Verb -or $FilePath -cne (Join-Path $Install "Guardian's renamed copy.exe") -or $ArgumentList.Count -ne 2 -or
        $ArgumentList[0] -cne '--guardian-register-attach' -or
        $ArgumentList[1] -cne [Security.Principal.WindowsIdentity]::GetCurrent().User.Value) {
        throw 'Unexpected registrar or second elevation'
    }
    $guard = [IO.File]::ReadAllLines((Join-Path $Install 'storage/models.guard'))
    $global:ArCalls.Add("register $($guard[1])")
    $process = [pscustomobject]@{ Handle=1; ExitCode=$(if ($Wsl -eq 'register_failed') { 7 } else { 0 }) }
    $process | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value { param($Milliseconds)
        if ($Milliseconds -ne 1200000) { throw 'Unexpected registrar time limit' }
        return $Wsl -ne 'register_timeout'
    }
    return $process | Add-Member -MemberType ScriptMethod -Name Kill -Value { $global:ArCalls.Add('stop registrar') } -PassThru
}
function wsl.exe {
    $global:ArCalls.Add(($args -join ' '))
    if ($args -contains 'inspect') { $global:LASTEXITCODE = 1; return }  # Source362: the disk is not attached yet.
    switch ($Wsl) {
        'fail3' { $global:LASTEXITCODE = 3 }
        'throw_long' { throw ("first line`r`n" + ('x' * 500)) }
        default { $global:LASTEXITCODE = 0 }
    }
    # Source362: Attach asks for the install root's Linux path; a run told to fail keeps failing.
    if ($global:LASTEXITCODE -eq 0 -and $args -contains 'wslpath') { return '/mnt/test/portable' }
}
if ($Wsl -eq 'register_saved') { [IO.File]::WriteAllText((Join-Path $Install 'guardian-state/options.guard'), 'saved') }
try { Invoke-Expression ([Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($Encoded))) }
finally { [IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArCalls))) }
'''

PARENT = r'''
param([string]$Script, [string]$Install, [string]$Action, [string]$Child, [string]$Distro, [string]$Wsl, [string]$CallsFile)
$ErrorActionPreference = 'Stop'
function Start-Process {
    param([string]$FilePath, [string]$Verb, [string]$WindowStyle, [switch]$PassThru, [object[]]$ArgumentList)
    if ($Verb -cne 'RunAs') { throw 'stand-in expects the elevation request' }
    if ($Wsl -eq 'fastexit') {
        # A child that ends before the caller first reads it: Windows can then drop its exit code.
        $fast = Microsoft.PowerShell.Management\Start-Process -FilePath 'cmd.exe' -ArgumentList '/c exit 5' -PassThru -NoNewWindow
        Start-Sleep -Seconds 3
        return $fast
    }
    $encoded = $ArgumentList[[Array]::IndexOf($ArgumentList, '-EncodedCommand') + 1]
    $process = Microsoft.PowerShell.Management\Start-Process -FilePath 'powershell.exe' -PassThru -NoNewWindow -ArgumentList @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$Child`"", '-Encoded', $encoded,
        '-Install', "`"$Install`"", '-Distro', $Distro, '-Wsl', $Wsl, '-CallsFile', "`"$CallsFile`"")
    $null = $process.Handle  # Keep the handle so ExitCode survives a fast exit.
    return $process
}
$guardian = if ($Wsl -eq 'register_outside') { Join-Path (Split-Path $Install) 'outside.exe' }
    else { Join-Path $Install "Guardian's renamed copy.exe" }
& $Script -Action $Action -InstallRoot $Install -ApproveOnce:($Action -eq 'Prepare') -GuardianPath $guardian
exit $LASTEXITCODE
'''


def _install(tmp_path, guard='ready'):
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
    if guard:
        (storage / 'models.vhdx').write_bytes(b'disk sentinel')
        (storage / 'models.guard').write_text(
            'AGENT_ROCKO_MODEL_VOLUME\t1\nvolume_id\t' + 'a' * 32 +
            '\nfilesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n' if guard == 'ready' else 'invalid')
    return install


def _run(tmp_path, install, action, wsl='ok'):
    if wsl.startswith('register'):
        (install / 'AgentRocko.exe').write_bytes(b'decoy')
        (install / "Guardian's renamed copy.exe").write_bytes(b'running guardian fixture')
    child, parent, calls = tmp_path / 'child.ps1', tmp_path / 'parent.ps1', tmp_path / 'calls.json'
    child.write_text(CHILD, encoding='utf-8')
    parent.write_text(PARENT, encoding='utf-8')
    result = subprocess.run(
        ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(parent),
         '-Script', str(install / 'packaging' / 'windows' / 'manage_model_storage.ps1'), '-Install', str(install),
         '-Action', action, '-Child', str(child), '-Distro', 'linbox-Agent_Rocko', '-Wsl', wsl, '-CallsFile', str(calls)],
        capture_output=True, text=True, timeout=120)
    log = install / 'guardian-state' / 'model-storage.log'
    rows = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []
    return result, rows, (json.loads(calls.read_text()) if calls.exists() else None)


@pytest.mark.parametrize('action,guard,wsl,message,native', [
    ('PrepareRuntime', None, 'ok', 'Update AR launcher before moving runtimes.', None),
    ('Prepare', None, 'fail3', 'Cannot resolve portable source path. Exit 3.', 3),  # The tool said nothing.
    ('Attach', 'invalid', 'ok', 'Portable models disk identity is invalid.', None),
])
def test_an_elevated_run_that_throws_leaves_its_reason_and_the_asking_window_prints_it(
        tmp_path, action, guard, wsl, message, native):
    install = _install(tmp_path, guard)
    result, rows, _ = _run(tmp_path, install, action, wsl)
    assert result.returncode == 1, (result.stdout, result.stderr)
    failed = [row for row in rows if row['stage'] == 'failed']
    assert len(failed) == 1, rows
    assert failed[0]['action'] == action and failed[0]['elevated'] is True and failed[0]['exit_code'] == 1
    assert failed[0]['message'] == message and failed[0]['native_exit_code'] == native
    shown = 'Model storage stopped: ' + message + (f' (last native exit code {native})' if native is not None else '')
    assert shown in result.stdout, result.stdout
    assert [row['stage'] for row in rows if not row['elevated']] == ['started', 'elevation_requested']


def test_the_message_is_one_line_of_at_most_300_characters(tmp_path):
    install = _install(tmp_path, None)
    result, rows, _ = _run(tmp_path, install, 'Prepare', 'throw_long')
    assert result.returncode == 1
    [failed] = [row for row in rows if row['stage'] == 'failed']
    assert failed['message'].startswith('first line xxx') and len(failed['message']) == 300
    assert '\n' not in failed['message'] and '\r' not in failed['message']


def test_an_elevated_run_that_succeeds_writes_no_failure_row_and_prints_nothing(tmp_path):
    install = _install(tmp_path, 'ready')
    result, rows, calls = _run(tmp_path, install, 'Attach')
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert [row['stage'] for row in rows] == ['started', 'elevation_requested', 'started', 'completed']
    assert 'Model storage stopped' not in result.stdout
    assert len(calls) == 3 and 'wslpath -a' in calls[0] and '--mount --vhd' in calls[2]
    assert '/mnt/test/portable/packaging/linux/model_volume.py inspect' in calls[1]
    assert (install / 'storage' / 'models.vhdx').read_bytes() == b'disk sentinel'


def test_an_unelevated_detach_refusal_writes_no_failure_row(tmp_path):
    install = _install(tmp_path, 'invalid')
    result, rows, _ = _run(tmp_path, install, 'Detach')
    assert result.returncode != 0
    assert 'identity is invalid' in result.stderr
    assert all(row['stage'] != 'failed' for row in rows)


def test_a_child_that_ends_before_it_is_read_never_reads_as_success(tmp_path):
    install = _install(tmp_path, None)
    result, rows, _ = _run(tmp_path, install, 'Prepare', 'fastexit')
    assert result.returncode != 0, (result.stdout, result.stderr)
    assert 'Model storage stopped' not in result.stdout  # The child wrote no row; nothing else is claimed.


@pytest.mark.parametrize('mode,code', [('register', 0), ('register_failed', 2), ('register_timeout', 2)])
def test_one_prepare_prompt_registers_after_binding_and_preserves_the_prepared_disk(tmp_path, mode, code):
    install = _install(tmp_path, None)
    result, rows, calls = _run(tmp_path, install, 'Prepare', mode)
    assert result.returncode == code, (result.stdout, result.stderr)
    storage = install / 'storage'
    identity = json.loads((storage / 'models.pending.json').read_text())['volume_id']
    assert (storage / 'models.guard').read_text().splitlines()[1] == f'volume_id\t{identity}'
    assert (storage / 'models.vhdx').read_bytes() == b'prepared fixture'
    if mode == 'register_timeout':
        assert calls.pop() == 'stop registrar' and 'timed out after 20 minutes' in rows[-1]['message']
    assert ' bind ' in calls[-2] and calls[-1] == f'register volume_id\t{identity}'
    assert [row['stage'] for row in rows] == ['started', 'elevation_requested', 'started', 'completed'] + (
        ['approve_once_failed'] if code else [])
    if code:
        assert rows[-1]['elevated']
    if mode == 'register_failed':
        assert 'exit 7' in rows[-1]['message']


def test_an_executable_outside_the_installation_cannot_be_started(tmp_path):
    install = _install(tmp_path, None)
    (tmp_path / 'outside.exe').write_bytes(b'outside fixture')
    result, rows, calls = _run(tmp_path, install, 'Prepare', 'register_outside')
    assert result.returncode == 2 and rows[-1]['stage'] == 'approve_once_failed'
    assert 'in this installation' in rows[-1]['message'] and ' bind ' in calls[-1]


def test_a_choice_appearing_during_uac_skips_registration(tmp_path):
    install = _install(tmp_path, None)
    result, rows, calls = _run(tmp_path, install, 'Prepare', 'register_saved')
    assert result.returncode == 3 and rows[-1]['stage'] == 'completed'
    assert ' bind ' in calls[-1] and (install / 'storage/models.guard').is_file()
    assert (install / 'guardian-state/options.guard').read_bytes() == b'saved'
