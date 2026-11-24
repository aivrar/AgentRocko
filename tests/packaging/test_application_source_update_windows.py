"""Public updater refuses queued/recovering or mismatched runtime baselines."""
import json
import os
from pathlib import Path
import subprocess
import shutil

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows maintenance wrapper')


@pytest.fixture(scope='module')
def gui_guardian(tmp_path_factory):
    # Compile only a tiny Windows GUI-subsystem stand-in, never the app. A
    # mocked PowerShell function would hide the real process-waiting contract.
    folder = tmp_path_factory.mktemp('gui-guardian')
    compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    if not compiler.is_file():
        pytest.skip('Windows .NET Framework C# compiler unavailable')
    source = folder / 'Guardian.cs'
    source.write_text('using System;\nclass Guardian { static int Main(string[] args) {\nif(args.Length != 1 || args[0] != "--guardian-status") return 97;\nConsole.WriteLine(Environment.GetEnvironmentVariable("AR_UPDATER_TEST_STATUS"));\nreturn int.Parse(Environment.GetEnvironmentVariable("AR_UPDATER_TEST_EXIT") ?? "0");\n} }\n', encoding='utf-8')
    executable = folder / 'Guardian.exe'
    result = subprocess.run([str(compiler), '/nologo', '/target:winexe',
        '/out:' + str(executable), str(source)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return executable


@pytest.mark.parametrize('action,state', [
    ('Prepare', 'ready'), ('Prepare', 'guardian_pending'),
    ('Apply', 'guardian_pending'), ('Recover', 'wsl_pending'),
    ('Prepare', 'safe_mode'), ('Apply', 'recovery'),
    ('Prepare', 'build_mismatch'), ('Recover', 'build_read_failed'),
    ('Prepare', 'guardian_failure'),
])
def test_public_updater_requires_stable_matching_runtime(tmp_path, gui_guardian, action, state):
    install = tmp_path / 'Portable With Spaces'
    (install / 'guardian-state/wsl-replacement').mkdir(parents=True)
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    shutil.copyfile(gui_guardian, install / 'AgentRocko.exe')
    marker = {'guardian_pending': 'pending.guard', 'wsl_pending': 'wsl-replacement/pending.guard',
              'safe_mode': 'safe-mode.guard'}.get(state)
    if marker:
        (install / 'guardian-state' / marker).write_bytes(b'pending sentinel')
    source = (ROOT / 'packaging/windows/update_application_source.ps1').read_text()
    helper = tmp_path / 'updater.ps1'
    helper.write_text(source, encoding='utf-8')
    calls = tmp_path / 'calls.json'
    wrapper = tmp_path / 'fixture.ps1'
    wrapper.write_text(r'''
param([string]$Helper,[string]$Install,[string]$Action,[string]$State,[string]$Calls)
$ErrorActionPreference='Stop'
$global:ArUpdaterCalls=New-Object 'Collections.Generic.List[string]'
function Get-ChildItem { param([string]$Path) return [pscustomobject]@{DistributionName='linbox-Agent_Rocko';BasePath=$Install} }
function Get-ItemProperty { param([Parameter(ValueFromPipeline=$true)]$InputObject) process { return $InputObject } }
function wsl.exe {
    $global:ArUpdaterCalls.Add(($args -join ' '));$global:LASTEXITCODE=0
    if ($args -contains 'wslpath') { return '/mnt/portable' }
    if (($args -join ' ') -match '/etc/agent-rocko-build-id') {
        if ($State -eq 'build_read_failed') { $global:LASTEXITCODE=1; return '' }
        if ($State -eq 'build_mismatch') { return ('build-'+('b'*64)) }
        return ('build-'+('a'*64))
    }
    return '{}'
}
try {
    & $Helper -InstallRoot $Install -SourceRoot $Install -Action $Action `
        -Bundle '/var/lib/agent-rocko/application-updates/bundles/test' -ManifestSha256 ('c'*64)
} finally {
    [IO.File]::WriteAllText($Calls, (ConvertTo-Json -InputObject @($global:ArUpdaterCalls)))
}
''', encoding='utf-8')
    environment = dict(os.environ, AR_UPDATER_TEST_STATUS=json.dumps({
        'guardian_id': 'agent-rocko.windows-guardian/1', 'active_build_id': 'build-' + 'a' * 64,
        'pending_replacement': False, 'safe_mode': False, 'recovery_required': state == 'recovery'}),
        AR_UPDATER_TEST_EXIT='7' if state == 'guardian_failure' else '0')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File', str(wrapper),
        '-Helper', str(helper), '-Install', str(install), '-Action', action,
        '-State', state, '-Calls', str(calls)], capture_output=True, text=True, timeout=30, env=environment)
    commands = json.loads(calls.read_text())
    dispatched = any('update_application_source.py' in command for command in commands)
    if state == 'ready':
        assert result.returncode == 0, result.stderr
        assert dispatched
    else:
        assert result.returncode != 0
        assert not dispatched
        assert ('guardian state' if state == 'guardian_failure' else 'runtime') in result.stderr.lower()
        if marker:
            assert commands == []
            assert (install / 'guardian-state' / marker).read_bytes() == b'pending sentinel'
