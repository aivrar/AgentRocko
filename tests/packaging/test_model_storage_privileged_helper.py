"""The privileged helper is limited to the owned disk and refuses active use."""
import ctypes
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    os.name != 'nt' or not ctypes.windll.shell32.IsUserAnAdmin(),
    reason='Uses an already-elevated Windows fixture; never prompts for elevation')


@pytest.mark.parametrize('action,state', [('Attach', 'ready'), ('Detach', 'ready'),
                                         ('Detach', 'busy'), ('Attach', 'bad_guard'), ('Detach', 'wrong_owner'), ('Detach', 'instance_guard'), ('Detach', 'invalid_instance')])
@pytest.mark.parametrize('distro', ['linbox-Agent_Rocko', 'linbox-Agent_Rocko_Tester'])
def test_model_disk_helper_preserves_guard_and_never_detaches_active_storage(tmp_path, action, state, distro):
    install = tmp_path / "Portable With Spaces's"
    storage = install / 'storage'
    storage.mkdir(parents=True)
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko' if state == 'instance_guard' else distro}))
    if state in ('instance_guard', 'invalid_instance'):
        control = install / 'guardian-state'
        control.mkdir()
        (control / 'wsl-distro.guard').write_text(
            'AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\t' + distro + '\n'
            if state == 'instance_guard' else 'invalid')
    (install / 'packaging' / 'linux').mkdir(parents=True)
    for name in ('model_volume.py', 'runtime_volume.py'):  # Source362: Attach checks each disk with these.
        (install / 'packaging' / 'linux' / name).write_bytes((ROOT / 'packaging' / 'linux' / name).read_bytes())
    (storage / 'models.vhdx').write_bytes(b'disk sentinel')
    guard = ('AGENT_ROCKO_MODEL_VOLUME\t1\nvolume_id\t' + 'a'*32 +
             '\nfilesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n')
    (storage / 'models.guard').write_text(guard if state != 'bad_guard' else 'invalid')
    calls = tmp_path / 'calls.json'
    script = tmp_path / 'fixture.ps1'
    script.write_text(r'''
param([string]$Repository,[string]$Install,[string]$Action,[string]$State,[string]$CallsFile,[string]$Distro)
$ErrorActionPreference='Stop'
$global:ArDiskCalls = New-Object 'Collections.Generic.List[string]'
function Get-ChildItem { param([string]$Path) return [pscustomobject]@{DistributionName=$Distro;BasePath=$(if($State -eq 'wrong_owner'){Join-Path $Install 'foreign'}else{$Install})} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function wsl.exe {
    $global:ArDiskCalls.Add(($args -join ' ')); $global:LASTEXITCODE=0
    if ($args -contains 'unbind' -and $State -eq 'busy') { $global:LASTEXITCODE=2 }
    if ($args -contains 'wslpath') { return '/mnt/test/portable' }
    if ($args -contains 'inspect') { $global:LASTEXITCODE=2 }  # Source362: the model disk is not attached yet.
}
try { & (Join-Path $Repository 'packaging/windows/manage_model_storage.ps1') -Action $Action -InstallRoot $Install }
finally { [IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArDiskCalls))) }
if ($LASTEXITCODE) { exit $LASTEXITCODE }
''', encoding='utf-8')
    result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',str(script),
                             '-Repository',str(ROOT),'-Install',str(install),'-Action',action,
                             '-State',state,'-CallsFile',str(calls),'-Distro',distro], capture_output=True,text=True,timeout=30)
    commands = json.loads(calls.read_text())
    assert (storage / 'models.vhdx').read_bytes() == b'disk sentinel'
    if state in ('ready', 'instance_guard'):
        assert result.returncode == 0, result.stderr
        assert len(commands) == (2 if action == 'Detach' else 3)
        if action == 'Detach':
            assert ' unbind ' in commands[0]
            assert '-d ' + distro + ' ' in commands[0]
            assert '01234567-89ab-cdef-0123-456789abcdef' in commands[0]
            assert commands[-1] == '--unmount models.vhdx'
        else:
            assert 'wslpath -a' in commands[0]
            assert '/mnt/test/portable/packaging/linux/model_volume.py inspect --volume-id ' + 'a'*32 in commands[1]
            assert '--mount --vhd' in commands[2]
            assert 'agent-rocko-models-' + 'a'*32 in commands[2]
    else:
        assert result.returncode != 0
        assert all('--unmount' not in command for command in commands)
        assert {'busy':'remains in use', 'bad_guard':'identity is invalid', 'wrong_owner':'belongs to another', 'invalid_instance':'per-copy Linux identity'}[state] in result.stderr
