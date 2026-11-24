"""Two owned disks share one helper; fixtures never mount or format a disk."""
import ctypes
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != 'nt' or not ctypes.windll.shell32.IsUserAnAdmin(),
    reason='Already elevated Windows fixture only; never prompts')


@pytest.mark.parametrize('mode', ['both', 'runtime_only', 'already_attached', 'bad_runtime_guard'])
def test_runtime_attachment_is_owned_and_does_not_add_an_elevation_round(tmp_path, mode):
    install = tmp_path / "Portable With Spaces's"
    storage = install / 'storage'
    storage.mkdir(parents=True)
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    (install / 'packaging' / 'linux').mkdir(parents=True)
    for name in ('model_volume.py', 'runtime_volume.py'):  # Source362: Attach checks each disk with these.
        (install / 'packaging' / 'linux' / name).write_bytes((ROOT / 'packaging' / 'linux' / name).read_bytes())
    for name, header, identity in [('models', 'MODEL', 'a'), ('runtimes', 'RUNTIME', 'b')]:
        (storage / (name + '.vhdx')).write_bytes(b'disk sentinel')
        body = (f'AGENT_ROCKO_{header}_VOLUME\t1\nvolume_id\t' + identity * 32
            + '\nfilesystem_uuid\t01234567-89ab-cdef-0123-456789abcdef\n')
        (storage / (name + '.guard')).write_text('bad' if mode == 'bad_runtime_guard' and name == 'runtimes' else body)
    calls = tmp_path / 'calls.json'
    wrapper = tmp_path / 'fixture.ps1'
    wrapper.write_text(r'''
param([string]$Repository,[string]$Install,[string]$Mode,[string]$CallsFile)
$ErrorActionPreference='Stop'
$global:ArRuntimeDiskCalls = New-Object 'Collections.Generic.List[string]'
function Start-Process { throw 'Already elevated fixture must never request another elevation' }
function wsl.exe {
    $global:ArRuntimeDiskCalls.Add(($args -join ' ')); $global:LASTEXITCODE=0
    if ($args -contains 'wslpath') { return '/mnt/test/portable' }
    # Source362: each disk's probe; only the runtimes disk is attached already in 'already_attached'.
    if ($args -contains 'inspect' -and -not ($Mode -eq 'already_attached' -and ($args -join ' ') -like '*runtime_volume.py*')) { $global:LASTEXITCODE=2 }
}
try {
    & (Join-Path $Repository 'packaging/windows/manage_model_storage.ps1') -Action Attach -InstallRoot $Install -RuntimeOnly:($Mode -eq 'runtime_only')
} finally { [IO.File]::WriteAllText($CallsFile, (ConvertTo-Json -InputObject @($global:ArRuntimeDiskCalls))) }
if ($LASTEXITCODE) { exit $LASTEXITCODE }
''', encoding='utf-8')
    result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',str(wrapper),
        '-Repository',str(ROOT),'-Install',str(install),'-Mode',mode,'-CallsFile',str(calls)],
        capture_output=True,text=True,timeout=30)
    commands = json.loads(calls.read_text())
    mounts = [command for command in commands if command.startswith('--mount')]
    assert all((storage / (name + '.vhdx')).read_bytes() == b'disk sentinel' for name in ('models','runtimes'))
    if mode == 'bad_runtime_guard':
        assert result.returncode != 0
        assert not commands, 'Both guards must be checked before attaching either disk'
    else:
        assert result.returncode == 0, result.stderr
        assert len(mounts) == (2 if mode == 'both' else 1)
        assert ('agent-rocko-runtimes-' + 'b' * 32 in mounts[-1]) == (mode != 'already_attached')
        assert ('agent-rocko-models-' + 'a' * 32 in mounts[0]) == (mode != 'runtime_only')
