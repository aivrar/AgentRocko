"""Source355: PrepareRuntime and Migrate -VolumeKind runtimes run from their first line to their last on Windows
PowerShell 5.1 under their own StrictMode, with stand-ins for wsl.exe, diskpart, the registry and the launcher status.
Nothing elevates, creates a real disk, mounts or copies; the fakes print the shapes the real tools print."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows storage scripts on Windows PowerShell 5.1')
ROOTS = ['components', 'managed', 'native_artifacts', 'releases', 'sdk_runtimes', 'tts_cache']
VOLUME_ID, UUID = 'b' * 32, '01234567-89ab-cdef-0123-456789abcdef'

FAKES = r'''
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
function diskpart.exe {
    $global:ArCalls.Add('diskpart ' + ($args -join ' '))
    if ($Mode -like 'resume*') { throw 'An existing disk must never be recreated' }
    $body = [IO.File]::ReadAllText($args[1])
    [IO.File]::WriteAllText($DiskpartFile, $body)
    if ($body -cmatch 'create vdisk file="([^"]+)"') { [IO.File]::WriteAllBytes($Matches[1], [byte[]](1, 2, 3)) }
    $global:LASTEXITCODE = 0
}
function Test-LockFree {
    try {
        $probe = [IO.File]::Open((Join-Path $Install 'guardian-state\instance.lock'), [IO.FileMode]::OpenOrCreate,
            [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
        $probe.Dispose(); return 'lock free'
    } catch { return 'lock held' }
}
'''

PREPARE = r'''
param([string]$Repository, [string]$Install, [string]$Mode, [string]$Status, [string]$CallsFile, [string]$DiskpartFile,
      [string]$OutFile)
''' + FAKES + r'''
function wsl.exe {
    $global:ArCalls.Add(($args -join ' '))
    $global:LASTEXITCODE = 0
    if ($args -contains 'wslpath') { return '/mnt/test/portable' }
    if ($args -contains '-c') { return $env:AR_TEST_TARGETS }
    if ($args -contains 'inventory') { return @('sda 1099511627776', 'sdb 2199023255552') }
    if ($args -contains 'inspect') { if ($Mode -eq 'resume_detached' -and $global:ArCalls.Count -eq 3) { $global:LASTEXITCODE = 1 }; return }
    if ($args -contains '--mount' -or $args -contains 'initialize') { return }
    throw "unexpected wsl call: $($args -join ' ')"
}
$extra = if ($Mode -eq 'one_root') { @{RuntimeRoots = @('components')} } else { @{} }
$out = & (Join-Path $Repository 'packaging/windows/prepare_model_storage.ps1') -InstallRoot $Install -VolumeKind runtimes @extra
[IO.File]::WriteAllText($OutFile, ((@($out) + (Test-LockFree)) -join "`n"))
[IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArCalls)))
'''

MIGRATE = r'''
param([string]$Repository, [string]$Install, [string]$Mode, [string]$Status, [string]$CallsFile, [string]$DiskpartFile,
      [string]$OutFile)
''' + FAKES + r'''
function wsl.exe {
    $global:ArCalls.Add(($args -join ' '))
    $global:LASTEXITCODE = 0
    if ($args -contains 'wslpath') { return '/mnt/test/portable' }
    if ($args -contains 'inspect') { if ($Mode -eq 'detached' -and $global:ArCalls.Count -eq 2) { $global:LASTEXITCODE = 1 }; return }
    if ($args -contains '--mount') { return }
    if ($args -contains 'migrate') {
        '{"elapsed_s": 0.0, "phase": "stage", "stage": "counting"}'
        '{"elapsed_s": 30.2, "entries": 120000, "phase": "walk", "step": "counting"}'
        '{"bytes_total": 3221225472, "elapsed_s": 41.0, "entries_total": 350136, "phase": "stage", "stage": "copying"}'
        '{"bytes_total": 3221225472, "copied_bytes": 1610612736, "elapsed_s": 60.0, "entries": 175068, "entries_total": 350136, "phase": "copy"}'
        '{"bytes_total": null, "copied_bytes": 3221225472, "elapsed_s": 90.0, "entries": 350136, "entries_total": null, "phase": "copy"}'
        if ($Mode -eq 'refused') {
            '{"action": "migrate", "elapsed_s": 91.0, "failure_type": "OSError", "phase": "stage", "reason": "No space left on device", "stage": "failed"}'
            $global:LASTEXITCODE = 2; return
        }
        '{"copied_bytes": 3221225472, "elapsed_s": 95.5, "entries": 350136, "phase": "stage", "stage": "verifying_and_activating"}'
        '{"copied_bytes": 3221225472, "elapsed_s": 120.0, "entries": 350136, "phase": "stage", "stage": "done"}'
        '{"activated": true, "copied_bytes": 3221225472, "entries": 350136}'
        return
    }
    throw "unexpected wsl call: $($args -join ' ')"
}
try {
    $out = & (Join-Path $Repository 'packaging/windows/migrate_model_storage.ps1') -Action Migrate -InstallRoot $Install -VolumeKind runtimes
    [IO.File]::WriteAllText($OutFile, ((@($out) + (Test-LockFree)) -join "`n"))
} catch {
    [IO.File]::WriteAllText($OutFile, ('THROWN: ' + $_.Exception.Message + "`n" + (Test-LockFree)))
}
[IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArCalls)))
'''


def _install(tmp_path):
    install = tmp_path / 'Portable With Spaces'
    (install / 'storage').mkdir(parents=True)
    state = install / 'guardian-state'
    state.mkdir()
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    exe = install / 'AgentRocko.exe'
    exe.write_bytes(b'qualified fixture; never executed')
    caps = {'schema': 1, 'runtime_archive_sha256': 'c' * 64, 'runtime_helper_sha256': 'd' * 64}
    journal = state / 'guardian-updates' / ('a' * 64)
    journal.mkdir(parents=True)
    (journal / 'update.json').write_text(json.dumps({'phase': 'completed', 'storage_capabilities': caps,
        'intent': {'candidate_sha256': hashlib.sha256(exe.read_bytes()).hexdigest()}}))
    (tmp_path / 'status.json').write_text(json.dumps({'guardian_id': 'agent-rocko.windows-guardian/1',
        'safe_mode': False, 'pending_replacement': False, 'recovery_required': False, 'storage_capabilities': caps}))
    return install


def _run(tmp_path, install, body, mode):
    script = tmp_path / 'fixture.ps1'
    script.write_text(body, encoding='utf-8')
    files = {name: tmp_path / f'{name}.txt' for name in ('calls', 'diskpart', 'out')}
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
        str(script), '-Repository', str(ROOT), '-Install', str(install), '-Mode', mode,
        '-Status', str(tmp_path / 'status.json'), '-CallsFile', str(files['calls']),
        '-DiskpartFile', str(files['diskpart']), '-OutFile', str(files['out'])],
        capture_output=True, text=True, timeout=120, env={**os.environ, 'AR_TEST_TARGETS': json.dumps(ROOTS)})
    assert result.returncode == 0, (result.stdout, result.stderr)
    calls = json.loads(files['calls'].read_text())
    diskpart = files['diskpart'].read_bytes().decode('utf-8') if files['diskpart'].exists() else None  # Keeps CRLF.
    return files['out'].read_text(encoding='utf-8').splitlines(), calls, diskpart


def test_prepare_runtime_runs_to_its_last_line_on_powershell_51(tmp_path):
    install = _install(tmp_path)
    storage = install / 'storage'
    lines, calls, diskpart = _run(tmp_path, install, PREPARE, 'fresh')
    assert lines[-2] == ('Empty ext4 runtimes disk prepared. Existing data unchanged. Configuration: '
                         f'{storage}\\runtimes.pending.json'), lines
    assert lines[-1] == 'lock free'
    pending = json.loads((storage / 'runtimes.pending.json').read_text(encoding='utf-8'))
    assert pending['kind'] == 'runtimes' and pending['roots'] == ROOTS and pending['schema'] == 1
    assert re.fullmatch('[0-9a-f]{32}', pending['volume_id'])
    assert re.fullmatch('[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}', pending['filesystem_uuid'])
    image = storage / 'runtimes.vhdx'
    assert diskpart == f'create vdisk file="{image}" maximum=1048576 type=expandable\r\nexit\r\n'
    assert not (storage / 'runtimes.guard').exists()  # Prepare writes no guard; Migrate does.
    assert [call.split()[0] for call in calls] == ['-d', '-d', '-d', 'diskpart', '--mount', '-d']
    assert calls[4] == f'--mount --vhd {image} --bare'
    initialize = calls[5].split()
    assert initialize[initialize.index('--kind') + 1] == 'runtime'
    assert initialize[initialize.index('--roots') + 1] == ','.join(ROOTS)
    assert initialize[initialize.index('--bytes') + 1] == str(1024 * 2 ** 30)
    assert initialize[initialize.index('--volume-id') + 1] == pending['volume_id']
    assert initialize[initialize.index('--filesystem-uuid') + 1] == pending['filesystem_uuid']
    assert base64.b64decode(initialize[initialize.index('--before-base64') + 1]).decode() == \
        'sda 1099511627776\nsdb 2199023255552'
    assert calls[2].endswith('/mnt/test/portable/packaging/linux/initialize_model_volume.py inventory')


@pytest.mark.parametrize('mode', ['resume_attached', 'resume_detached'])
def test_prepare_runtime_again_resumes_a_prepared_disk_without_formatting(tmp_path, mode):
    install = _install(tmp_path)
    storage = install / 'storage'
    (storage / 'runtimes.vhdx').write_bytes(b'prepared disk sentinel')
    config = {'schema': 1, 'volume_id': VOLUME_ID, 'filesystem_uuid': UUID, 'roots': ROOTS, 'kind': 'runtimes'}
    (storage / 'runtimes.pending.json').write_text(json.dumps(config))
    lines, calls, diskpart = _run(tmp_path, install, PREPARE, mode)
    assert lines == ['Prepared runtime disk verified. Existing runtime data was not moved or hidden.', 'lock free']
    assert diskpart is None and (storage / 'runtimes.vhdx').read_bytes() == b'prepared disk sentinel'
    assert all('inventory' not in call and 'initialize' not in call and '--bare' not in call for call in calls)
    inspect = '/mnt/test/portable/packaging/linux/runtime_volume.py inspect --configuration /mnt/test/portable/storage/runtimes.pending.json'
    if mode == 'resume_attached':
        assert len(calls) == 3 and calls[2].endswith(inspect)
    else:
        assert calls[3] == f'--mount --vhd {storage / "runtimes.vhdx"} --name agent-rocko-runtimes-{VOLUME_ID} --type ext4'
        assert len(calls) == 5 and calls[4].endswith(inspect)
    assert json.loads((storage / 'runtimes.pending.json').read_text()) == config


def _prepared(install):
    config = {'schema': 1, 'volume_id': VOLUME_ID, 'filesystem_uuid': UUID, 'roots': ROOTS, 'kind': 'runtimes'}
    (install / 'storage' / 'runtimes.pending.json').write_text(json.dumps(config))
    (install / 'storage' / 'runtimes.vhdx').write_bytes(b'prepared disk sentinel')


@pytest.mark.parametrize('mode', ['attached', 'detached'])
def test_migrate_runtimes_runs_to_its_last_line_and_writes_the_guard(tmp_path, mode):
    install = _install(tmp_path)
    _prepared(install)
    lines, calls, _ = _run(tmp_path, install, MIGRATE, mode)
    assert lines[0].startswith('Migrating runtimes to their own disk. This can take hours'), lines
    shown = [re.sub(r'^\d\d:\d\d:\d\d  ', '', line) for line in lines[1:]]
    assert shown == [
        'Stage: counting (0 min).',
        'counting: 120000 entries so far, 0.5 min.',
        'Stage: copying (0.7 min).',
        'Copying: 1.5 of 3 GB, 175068 of 350136 entries, 1 min so far.',
        'Copying: 3 GB, 350136 entries, 1.5 min so far.',
        'Stage: verifying_and_activating (1.6 min).',
        'Stage: done (2 min).',
        '{"activated": true, "copied_bytes": 3221225472, "entries": 350136}',
        'lock free'], lines
    assert (install / 'storage' / 'runtimes.guard').read_text(encoding='utf-8') == \
        f'AGENT_ROCKO_RUNTIME_VOLUME\t1\nvolume_id\t{VOLUME_ID}\nfilesystem_uuid\t{UUID}\n'
    migrate = calls[-1].split()
    assert migrate[migrate.index('--configuration') + 1] == '/mnt/test/portable/storage/runtimes.pending.json'
    assert migrate[migrate.index('--kind') + 1] == 'runtime' and int(migrate[migrate.index('--copy-budget-bytes') + 1]) > 0
    assert migrate[migrate.index('-B') + 1:migrate.index('-B') + 3] == [
        '/mnt/test/portable/packaging/linux/migrate_model_storage.py', 'migrate']
    if mode == 'detached':
        assert calls[2] == (f'--mount --vhd {install / "storage" / "runtimes.vhdx"} '
                            f'--name agent-rocko-runtimes-{VOLUME_ID} --type ext4')
        assert len(calls) == 5
    else:
        assert len(calls) == 3


def test_a_refused_migrate_writes_no_guard_and_shows_the_reason(tmp_path):
    install = _install(tmp_path)
    _prepared(install)
    lines, _, _ = _run(tmp_path, install, MIGRATE, 'refused')
    assert lines == ['THROWN: Model migration did not complete; existing data was retained where reported above.',
                     'lock free']
    assert not (install / 'storage' / 'runtimes.guard').exists()


def test_one_chosen_runtime_root_stays_a_list(tmp_path):
    install = _install(tmp_path)
    lines, calls, _ = _run(tmp_path, install, PREPARE, 'one_root')
    assert lines[-2].startswith('Empty ext4 runtimes disk prepared.') and lines[-1] == 'lock free', lines
    assert json.loads((install / 'storage' / 'runtimes.pending.json').read_text())['roots'] == ['components']
    initialize = calls[-1].split()
    assert initialize[initialize.index('--roots') + 1] == 'components'
