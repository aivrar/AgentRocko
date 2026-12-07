"""Migration refuses old/unqualified launchers before any WSL data operation."""
import json
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows maintenance admission')


@pytest.mark.parametrize('mode', ['old', 'missing_receipt', 'wrong_binary', 'wrong_helper', 'qualified'])
def test_runtime_guardian_gate_matches_installed_binary_and_completed_handoff(tmp_path, mode):
    install = tmp_path / 'Portable With Spaces'
    state = install / 'guardian-state'
    journal = state / 'guardian-updates' / ('a' * 64)
    journal.mkdir(parents=True)
    exe = install / 'AgentRocko.exe'
    exe.write_bytes(b'qualified fixture; never executed')
    import hashlib
    digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    caps = {'schema': 1, 'runtime_archive_sha256': 'b'*64, 'runtime_helper_sha256': 'c'*64}
    observation = {'guardian_id': 'agent-rocko.windows-guardian/1', 'safe_mode': False,
        'pending_replacement': False, 'recovery_required': False, 'storage_capabilities': caps}
    if mode == 'old':
        observation.pop('storage_capabilities')
    proof = {'phase': 'completed', 'intent': {'candidate_sha256': digest}, 'storage_capabilities': dict(caps)}
    if mode == 'wrong_binary':
        proof['intent']['candidate_sha256'] = 'd'*64
    if mode == 'wrong_helper':
        proof['storage_capabilities']['runtime_archive_sha256'] = 'e'*64
    if mode != 'missing_receipt':
        (journal / 'update.json').write_text(json.dumps(proof))
    result = run_gate(tmp_path, install, observation)
    assert (result.returncode == 0) == (mode == 'qualified'), result.stderr
    assert exe.read_bytes() == b'qualified fixture; never executed'
    assert not list(state.glob('runtime-capability-*.out'))
    assert not list(state.glob('runtime-capability-*.err'))


def qualified_install(tmp_path):
    import hashlib
    install = tmp_path / 'Portable With Spaces'
    updates = install / 'guardian-state' / 'guardian-updates'
    updates.mkdir(parents=True)
    exe = install / 'AgentRocko.exe'
    exe.write_bytes(b'qualified fixture; never executed')
    caps = {'schema': 1, 'runtime_archive_sha256': 'b'*64, 'runtime_helper_sha256': 'c'*64}
    observation = {'guardian_id': 'agent-rocko.windows-guardian/1', 'safe_mode': False,
        'pending_replacement': False, 'recovery_required': False, 'storage_capabilities': caps}
    journal = updates / ('a' * 64)
    journal.mkdir()
    (journal / 'update.json').write_text(json.dumps({'phase': 'completed', 'storage_capabilities': dict(caps),
        'intent': {'candidate_sha256': hashlib.sha256(exe.read_bytes()).hexdigest()}}))
    return install, updates, observation


def history(updates, count, phase, offset=0):
    for number in range(count):
        folder = updates / f'{number + offset:064x}'
        folder.mkdir()
        (folder / 'update.json').write_text(json.dumps({'phase': phase, 'intent': {'candidate_sha256': 'd'*64}}))


def test_settled_guardian_update_history_never_blocks_a_move(tmp_path):
    install, updates, observation = qualified_install(tmp_path)
    history(updates, 50, 'completed', offset=1)
    history(updates, 50, 'rolled_back', offset=1000)
    history(updates, 63, 'prepared', offset=2000)
    result = run_gate(tmp_path, install, observation)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('unresolved', ['prepared', 'missing_record'])
def test_more_than_64_unresolved_guardian_updates_still_refuse(tmp_path, unresolved):
    install, updates, observation = qualified_install(tmp_path)
    history(updates, 65, 'prepared', offset=1)
    if unresolved == 'missing_record':
        for folder in list(updates.iterdir())[:10]:
            if folder.name != 'a' * 64:
                (folder / 'update.json').unlink()
    result = run_gate(tmp_path, install, observation)
    assert result.returncode != 0
    assert 'inventory exceeds its bound' in result.stderr


def run_gate(tmp_path, install, observation):
    status = tmp_path / 'status.json'
    status.write_text(json.dumps(observation))
    wrapper = tmp_path / 'fixture.ps1'
    wrapper.write_text(r'''
param([string]$Repository,[string]$Install,[string]$Status)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
function Assert-Plain([string]$Path) {
    $cursor=[IO.Path]::GetFullPath($Path)
    while($cursor) {
        if((Test-Path -LiteralPath $cursor) -and ((Get-Item -LiteralPath $cursor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {throw 'reparse path'}
        $cursor=[IO.Path]::GetDirectoryName($cursor)
    }
}
function Start-Process {
    param($FilePath,$ArgumentList,$WindowStyle,[switch]$PassThru,$RedirectStandardOutput,$RedirectStandardError)
    if($ArgumentList -cne '--guardian-status') {throw 'Only read-only status is permitted'}
    Copy-Item -LiteralPath $Status -Destination $RedirectStandardOutput
    [IO.File]::WriteAllText($RedirectStandardError,'')
    $fake=[pscustomobject]@{ExitCode=0;Handle=1}
    $fake | Add-Member -MemberType ScriptMethod -Name WaitForExit -Value {param($Timeout) return $true}
    $fake | Add-Member -MemberType ScriptMethod -Name Refresh -Value {}
    return $fake
}
function wsl.exe {throw 'Capability admission must not start WSL'}
. (Join-Path $Repository 'packaging/windows/runtime_storage_guardian.ps1')
Assert-RuntimeStorageGuardian $Install
''', encoding='utf-8')
    return subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',str(wrapper),
        '-Repository',str(ROOT),'-Install',str(install),'-Status',str(status)],
        capture_output=True,text=True,timeout=60)
