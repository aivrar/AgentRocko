"""Windows recovery uses only verified existing storage, never disk formatting."""
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows portable startup wrapper')


@pytest.mark.parametrize('state', ['ready', 'unknown_disk', 'wrong_disk', 'unmigrated_data'])
def test_interrupted_model_disk_setup_recovers_or_refuses_without_reformatting(tmp_path, state):
    install = tmp_path / 'Portable With Spaces'
    storage = install / 'storage'
    storage.mkdir(parents=True)
    (install / 'guardian-state').mkdir()
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    image = storage / 'models.vhdx'
    image.write_bytes(b'previously created disk sentinel')
    config = {'schema': 1, 'volume_id': 'a' * 32,
              'filesystem_uuid': '01234567-89ab-cdef-0123-456789abcdef',
              'roots': ['models', 'content', 'huggingface', 'downloads', 'views']}
    if state != 'unknown_disk':
        (storage / 'models.pending.json').write_text(json.dumps(config))
    wrapper = tmp_path / 'fixture.ps1'
    calls = tmp_path / 'calls.json'
    wrapper.write_text(r'''
param([string]$Repository, [string]$Install, [string]$State, [string]$CallsFile)
$ErrorActionPreference='Stop'
$global:ArModelFixtureCalls = New-Object 'Collections.Generic.List[string]'
function Get-ChildItem { param([string]$Path) return [pscustomobject]@{DistributionName='linbox-Agent_Rocko'; BasePath=$Install} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function wsl.exe {
    $global:ArModelFixtureCalls.Add(($args -join ' '))
    $global:LASTEXITCODE=0
    if ($args -contains 'wslpath') { return '/mnt/test/portable' }
    if ($args -contains 'inspect' -and $State -eq 'wrong_disk') { $global:LASTEXITCODE=2 }
    if ($args -contains 'bind' -and $State -eq 'unmigrated_data') { $global:LASTEXITCODE=2 }
}
function diskpart.exe { throw 'Existing disks must never be formatted/recreated' }
try {
    & (Join-Path $Repository 'packaging/windows/prepare_model_storage.ps1') -InstallRoot $Install -ActivateEmpty
} finally {
    [IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArModelFixtureCalls)))
}
''', encoding='utf-8')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File', str(wrapper),
                             '-Repository', str(ROOT), '-Install', str(install), '-State', state,
                             '-CallsFile', str(calls)], capture_output=True, text=True, timeout=30)
    assert image.read_bytes() == b'previously created disk sentinel'
    commands = json.loads(calls.read_text())
    assert all('initialize_model_volume' not in command and ' --bare' not in command for command in commands)
    if state == 'ready':
        assert result.returncode == 0, result.stderr
        assert (storage / 'models.guard').read_text() == (
            'AGENT_ROCKO_MODEL_VOLUME\t1\nvolume_id\t' + 'a' * 32 +
            '\nfilesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n')
        assert sum(' bind ' in command for command in commands) == 1
    else:
        assert result.returncode != 0
        reason = {'unknown_disk': 'lacks prepared metadata',
                  'wrong_disk': 'Prepared model disk identity differs',
                  'unmigrated_data': 'Existing model data needs explicit migration'}[state]
        assert reason in result.stderr
        assert not (storage / 'models.guard').exists()


@pytest.mark.parametrize('state', ['ready', 'bind_failed'])
def test_fresh_disk_identity_is_durable_before_creation_and_guard_is_atomic(tmp_path, state):
    install = tmp_path / 'Fresh Portable'
    (install / 'guardian-state').mkdir(parents=True)
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    wrapper = tmp_path / 'fresh.ps1'
    wrapper.write_text(r"""
param([string]$Repository,[string]$Install,[string]$State)
$ErrorActionPreference='Stop'
function Get-ChildItem { param([string]$Path) return [pscustomobject]@{DistributionName='linbox-Agent_Rocko';BasePath=$Install} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function wsl.exe {
    $global:LASTEXITCODE=0
    if ($args -contains 'wslpath') { return '/mnt/test/portable' }
    if ($args -contains 'inventory') { return '[]' }
    if ($args -contains 'initialize') {
        $config=Get-Content -LiteralPath (Join-Path $Install 'storage/models.pending.json') -Raw | ConvertFrom-Json
        if ($args -notcontains $config.volume_id -or $args -notcontains $config.filesystem_uuid) { throw 'Initialization identity was not durable' }
    }
    if ($args -contains 'bind' -and $State -eq 'bind_failed') { $global:LASTEXITCODE=2 }
}
function diskpart.exe {
    $pending=Join-Path $Install 'storage/models.pending.json'
    if (-not (Test-Path -LiteralPath $pending)) { throw 'Disk creation preceded durable metadata' }
    $config=Get-Content -LiteralPath $pending -Raw | ConvertFrom-Json
    if ($config.volume_id.Length -ne 32) { throw 'Invalid pre-creation identity' }
    [IO.File]::WriteAllBytes((Join-Path $Install 'storage/models.vhdx'), [byte[]](1,2,3))
    $global:LASTEXITCODE=0
}
& (Join-Path $Repository 'packaging/windows/prepare_model_storage.ps1') -InstallRoot $Install -ActivateEmpty
""", encoding='utf-8')
    result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',str(wrapper),
        '-Repository',str(ROOT),'-Install',str(install),'-State',state], capture_output=True,text=True,timeout=30)
    storage = install / 'storage'
    config = json.loads((storage / 'models.pending.json').read_text())
    assert (storage / 'models.vhdx').read_bytes() == bytes((1,2,3))
    assert not (storage / 'models.pending.json.writing').exists()
    if state == 'ready':
        assert result.returncode == 0, result.stderr
        assert config['volume_id'] in (storage / 'models.guard').read_text()
        assert not (storage / 'models.guard.pending').exists()
    else:
        assert result.returncode != 0
        assert 'activation refused' in result.stderr
        assert not (storage / 'models.guard').exists()
        # The existing-disk recovery path has all identity data even when the
        # previous first activation failed, and cannot format the disk again.
        again = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',str(wrapper),
            '-Repository',str(ROOT),'-Install',str(install),'-State','ready'], capture_output=True,text=True,timeout=30)
        assert again.returncode == 0, again.stderr
        assert json.loads((storage / 'models.pending.json').read_text()) == config
        assert config['volume_id'] in (storage / 'models.guard').read_text()


def test_fresh_models_initialize_roots_match_pending_order(tmp_path):
    install = tmp_path / 'Fresh Portable'
    (install / 'guardian-state').mkdir(parents=True)
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    calls = tmp_path / 'calls.json'
    wrapper = tmp_path / 'roots.ps1'
    wrapper.write_text(r'''
param([string]$Repository, [string]$Install, [string]$CallsFile)
$ErrorActionPreference='Stop'
$global:ArModelFixtureCalls = New-Object 'Collections.Generic.List[string]'
function Get-ChildItem { param([string]$Path) return [pscustomobject]@{DistributionName='linbox-Agent_Rocko'; BasePath=$Install} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function wsl.exe {
    $global:ArModelFixtureCalls.Add(($args -join ' '))
    $global:LASTEXITCODE=0
    if ($args -contains 'wslpath') { return '/mnt/test/portable' }
    if ($args -contains 'inventory') { return '[]' }
}
function diskpart.exe {
    [IO.File]::WriteAllBytes((Join-Path $Install 'storage/models.vhdx'), [byte[]](1,2,3))
    $global:LASTEXITCODE=0
}
try {
    & (Join-Path $Repository 'packaging/windows/prepare_model_storage.ps1') -InstallRoot $Install -ActivateEmpty
} finally {
    [IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArModelFixtureCalls)))
}
''', encoding='utf-8')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File', str(wrapper),
                             '-Repository', str(ROOT), '-Install', str(install), '-CallsFile', str(calls)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    pending = json.loads((install / 'storage' / 'models.pending.json').read_text())
    assert pending['roots'] == ['models', 'content', 'huggingface', 'downloads', 'views']
    initialize = next(command for command in json.loads(calls.read_text()) if ' initialize ' in command).split()
    assert initialize[initialize.index('--roots') + 1] == ','.join(pending['roots'])
    assert '--kind' not in initialize
