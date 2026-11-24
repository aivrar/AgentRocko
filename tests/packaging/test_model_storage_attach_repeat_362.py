"""Source362: Attach is safe to repeat. A disk already attached that verifies as this installation's counts as attached,
for the models disk and the runtimes disk alike; one attached as anything else refuses with the words of both wsl and
the check. Windows PowerShell 5.1 runs the real script. wsl.exe is a real stand-in program found first on PATH: it
records the exact arguments Windows handed it (so a quote PowerShell drops on the way is seen) and runs the probe code
with a real Python against stand-in disks. Elevation is a stand-in (as in test_model_storage_attach_words); nothing
prompts, mounts or is elevated."""
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    os.name != 'nt' or ctypes.windll.shell32.IsUserAnAdmin(),
    reason='Needs an unelevated Windows session so the script takes its elevation branch; never prompts')

IDS = {'models': ['a' * 32, '01234567-89ab-cdef-0123-456789abcdef'],
       'runtimes': ['b' * 32, '11234567-89ab-cdef-0123-456789abcdef']}
LINUX_ROOT = '/mnt/test/portable'  # What the stand-in's wslpath answers for the install root.
SOURCE = LINUX_ROOT + '/packaging/linux/'
PROBE = {kind: ['-d', 'linbox-Agent_Rocko', '-u', 'root', '--exec', '/usr/local/bin/python3.14', '-I', '-B',
                SOURCE + entry, 'inspect', '--volume-id', IDS[kind][0], '--filesystem-uuid', IDS[kind][1]]
         for kind, entry in (('models', 'model_volume.py'), ('runtimes', 'runtime_volume.py'))}

WSL_CS = r'''
using System; using System.Diagnostics; using System.IO; using System.Text;
public static class StandInWsl {
    public static int Main(string[] args) {
        var line = new StringBuilder("[");
        for (int i = 0; i < args.Length; i++) {
            if (i > 0) line.Append(',');
            line.Append('"');
            foreach (char c in args[i]) {
                if (c == '"' || c == '\\') { line.Append('\\'); line.Append(c); }
                else if (c < ' ') line.AppendFormat("\\u{0:x4}", (int)c);
                else line.Append(c);
            }
            line.Append('"');
        }
        line.Append(']');
        File.AppendAllText(Environment.GetEnvironmentVariable("AR_WSL_LOG"), line.ToString() + "\n", new UTF8Encoding(false));
        var start = new ProcessStartInfo(Environment.GetEnvironmentVariable("AR_WSL_PYTHON"),
            "-I \"" + Environment.GetEnvironmentVariable("AR_WSL_STANDIN") + "\"");
        start.UseShellExecute = false;
        using (var child = Process.Start(start)) { child.WaitForExit(); return child.ExitCode; }
    }
}
'''

STAND_IN = r'''
"""What wsl.exe does here: --mount attaches a stand-in disk (or answers WSL_E_DISK_ALREADY_MOUNTED as wsl does, in
UTF-16); `-d … --exec python3.14 …` runs the probe with this real Python against the stand-in disks."""
import json, os, sys, traceback, types
argv = json.loads(open(os.environ['AR_WSL_LOG'], encoding='utf-8').read().splitlines()[-1])
path = os.environ['AR_WSL_STATE']
state = json.load(open(path))
ids = state['ids']

def save():
    json.dump(state, open(path, 'w'))

def wide(text):
    sys.stdout.buffer.write((text + '\r\n').encode('utf-16-le'))
    sys.stdout.flush()

def verify(kind, volume_id, uuid):
    if state.get('fail_first_probe') == kind:  # Attached by someone else between the check and the mount.
        state.pop('fail_first_probe'); save()
        raise ValueError(f'{kind} disk is not mounted')
    if not state['attached'][kind]:
        raise ValueError(f'{kind} disk is not mounted')
    if state['attached'][kind] != 'right' or [volume_id, uuid] != ids[kind]:
        raise ValueError('mounted filesystem identity differs')

if argv[:6] == ['-d', 'linbox-Agent_Rocko', '-u', 'root', '--exec', 'wslpath']:
    if state.get('wslpath') == 'fail':
        wide('There is no distribution with the supplied name.')
        wide('Error code: Wsl/Service/WSL_E_DISTRO_NOT_FOUND')
        sys.exit(-1)
    print('/mnt/test/portable')
    sys.exit(0)
if argv[:1] == ['--mount']:
    kind = 'models' if argv[argv.index('--name') + 1].startswith('agent-rocko-models-') else 'runtimes'
    if state['attached'][kind]:
        wide('That volume is already mounted inside WSL2.')
        wide('Error code: Wsl/Service/AttachDisk/WSL_E_DISK_ALREADY_MOUNTED')
        sys.exit(-1)
    state['attached'][kind] = 'right'; save()
    wide('The operation completed successfully.')
    sys.exit(0)
assert argv[:6] == ['-d', 'linbox-Agent_Rocko', '-u', 'root', '--exec', '/usr/local/bin/python3.14'], argv
rest = argv[6:]
if '-c' in rest:  # An inline probe: its code runs as Python received it, against a stand-in runtime_storage.
    at = rest.index('-c')
    sys.argv = ['-c', *rest[at + 2:]]
    module = types.ModuleType('agent_rocko.runtime_storage')
    module.read_config = lambda path=None: {'volume_id': ids['runtimes'][0], 'filesystem_uuid': ids['runtimes'][1]}
    module.verify_volume = lambda config, root=None: verify('runtimes', config['volume_id'], config['filesystem_uuid'])
    package = types.ModuleType('agent_rocko'); package.runtime_storage = module
    sys.modules.update({'agent_rocko': package, 'agent_rocko.runtime_storage': module})
    try:
        exec(compile(rest[at + 1], '<string>', 'exec'), {'__name__': '__main__'})
    except BaseException:
        traceback.print_exc(); sys.exit(1)
    sys.exit(0)
source = '/mnt/test/portable/packaging/linux/'
kind = {source + 'model_volume.py': 'models', source + 'runtime_volume.py': 'runtimes'}[rest[2]]
assert rest[:2] == ['-I', '-B'] and rest[3:] == ['inspect', '--volume-id', rest[5], '--filesystem-uuid', rest[7]], rest
try:
    verify(kind, rest[5], rest[7])
except ValueError as error:
    print(f'Model storage refused: {error}', file=sys.stderr); sys.exit(2)
print(json.dumps({'verified': True}))
'''

FAKES = r'''
function New-Object {
    param([string]$TypeName, [object[]]$ArgumentList)
    if ($TypeName -eq 'Security.Principal.WindowsPrincipal' -and $Elevated) {
        return [pscustomobject]@{} | Add-Member -MemberType ScriptMethod -Name IsInRole -Value { $true } -PassThru
    }
    if ($null -eq $ArgumentList) { return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName }
    return Microsoft.PowerShell.Utility\New-Object -TypeName $TypeName -ArgumentList $ArgumentList
}
'''

CHILD = r'''
param([string]$Encoded)
$Elevated = $true
''' + FAKES + r'''
Invoke-Expression ([Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($Encoded)))
'''

PARENT = r'''
param([string]$Script, [string]$Install, [string]$Child, [switch]$RuntimeOnly)
$ErrorActionPreference = 'Stop'
$Elevated = $false
''' + FAKES + r'''
function Start-Process {
    param([string]$FilePath, [string]$Verb, [string]$WindowStyle, [switch]$PassThru, [object[]]$ArgumentList)
    if ($Verb -cne 'RunAs') { throw 'stand-in expects the elevation request' }
    $encoded = $ArgumentList[[Array]::IndexOf($ArgumentList, '-EncodedCommand') + 1]
    $process = Microsoft.PowerShell.Management\Start-Process -FilePath 'powershell.exe' -PassThru -NoNewWindow -ArgumentList @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$Child`"", '-Encoded', $encoded)
    $null = $process.Handle
    return $process
}
& $Script -Action Attach -InstallRoot $Install -RuntimeOnly:$RuntimeOnly
exit $LASTEXITCODE
'''


@pytest.fixture(scope='module')
def stand_in_wsl(tmp_path_factory):
    folder = tmp_path_factory.mktemp('wsl-stand-in')
    source = folder / 'StandInWsl.cs'
    source.write_text(WSL_CS, encoding='utf-8')
    built = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                            f"Add-Type -Path '{source}' -OutputAssembly '{folder / 'wsl.exe'}' "
                            "-OutputType ConsoleApplication; $PSVersionTable.PSVersion.Major"],
                           capture_output=True, text=True, timeout=120)
    assert built.returncode == 0 and (folder / 'wsl.exe').is_file(), built.stderr
    assert built.stdout.strip() == '5', 'runs under Windows PowerShell 5.1'
    (folder / 'stand_in_wsl.py').write_text(STAND_IN, encoding='utf-8')
    return folder


def install_tree(tmp_path):
    install = tmp_path / "Portable With Spaces's"
    windows = install / 'packaging' / 'windows'
    windows.mkdir(parents=True)
    for name in ('manage_model_storage.ps1', 'model_storage_instance.ps1', 'prepare_model_storage.ps1',
                 'runtime_storage_guardian.ps1'):
        shutil.copyfile(ROOT / 'packaging' / 'windows' / name, windows / name)
    (install / 'packaging' / 'linux').mkdir()
    for name in ('model_volume.py', 'runtime_volume.py'):
        shutil.copyfile(ROOT / 'packaging' / 'linux' / name, install / 'packaging' / 'linux' / name)
    (install / 'guardian-state').mkdir()
    (install / 'app.json').write_text(json.dumps({'distro': 'linbox-Agent_Rocko'}))
    storage = install / 'storage'
    storage.mkdir()
    for kind, header in (('models', 'AGENT_ROCKO_MODEL_VOLUME'), ('runtimes', 'AGENT_ROCKO_RUNTIME_VOLUME')):
        (storage / f'{kind}.vhdx').write_bytes(b'disk sentinel')
        (storage / f'{kind}.guard').write_text(f'{header}\t1\nvolume_id\t{IDS[kind][0]}\nfilesystem_uuid\t{IDS[kind][1]}\n')
    return install


def attach(tmp_path, wsl, attached, runtime_only=False, missing=None, **extra):
    install = install_tree(tmp_path)
    if missing:
        (install / 'packaging' / 'linux' / missing).unlink()
    state, calls = tmp_path / 'disks.json', tmp_path / 'wsl-calls.jsonl'
    state.write_text(json.dumps({'ids': IDS, 'attached': attached, **extra}))
    child, parent = tmp_path / 'child.ps1', tmp_path / 'parent.ps1'
    child.write_text(CHILD, encoding='utf-8')
    parent.write_text(PARENT, encoding='utf-8')
    command = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(parent),
               '-Script', str(install / 'packaging/windows/manage_model_storage.ps1'), '-Install', str(install),
               '-Child', str(child)] + (['-RuntimeOnly'] if runtime_only else [])
    env = {**os.environ, 'PATH': str(wsl) + os.pathsep + os.environ['PATH'], 'AR_WSL_LOG': str(calls),
           'AR_WSL_STATE': str(state), 'AR_WSL_PYTHON': sys.executable, 'AR_WSL_STANDIN': str(wsl / 'stand_in_wsl.py')}
    result = subprocess.run(command, capture_output=True, text=True, timeout=180, env=env)
    log = install / 'guardian-state/model-storage.log'
    rows = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []
    made = [json.loads(line) for line in calls.read_text(encoding='utf-8').splitlines()] if calls.exists() else []
    code = result.returncode if result.returncode < 2 ** 31 else result.returncode - 2 ** 32
    if made and made[0][5:6] == ['wslpath']:  # The install root's Linux path, asked with the exact Windows path.
        assert made[0] == ['-d', 'linbox-Agent_Rocko', '-u', 'root', '--exec', 'wslpath', '-a', str(install)], made[0]
    return code, result, rows, made, json.loads(state.read_text())['attached']


def mounts(made):
    return [call[call.index('--name') + 1].split('-')[2] for call in made if call[0] == '--mount']


def probes(made):
    return [call for call in made if call[0] == '-d' and 'inspect' in call]


@pytest.mark.parametrize('attached, mounted, already', [
    ({'models': False, 'runtimes': False}, ['models', 'runtimes'], []),
    ({'models': False, 'runtimes': 'right'}, ['models'], ['runtimes']),
    ({'models': 'right', 'runtimes': False}, ['runtimes'], ['models']),
    ({'models': 'right', 'runtimes': 'right'}, [], ['models', 'runtimes']),  # A Retry after a half-done attempt.
], ids=['both-fresh', 'runtimes-attached', 'models-attached', 'both-attached'])
def test_attach_counts_a_disk_already_attached_as_this_installations(tmp_path, stand_in_wsl, attached, mounted,
                                                                     already):
    code, result, rows, made, after = attach(tmp_path, stand_in_wsl, attached)
    assert code == 0, (result.stdout, result.stderr, rows)
    assert mounts(made) == mounted
    assert probes(made) == [PROBE['models'], PROBE['runtimes']], 'each disk checked once, its ids intact'
    assert after == {'models': 'right', 'runtimes': 'right'}
    assert [row['disk'] for row in rows if row['stage'] == 'already_attached'] == already
    assert all(row['message'] == 'attached before this run and verified' for row in rows if row.get('disk'))
    assert [row['stage'] for row in rows if row['stage'] != 'already_attached'] == \
        ['started', 'elevation_requested', 'started', 'completed']
    assert 'Model storage stopped' not in result.stdout


def test_a_runtime_only_attach_of_an_attached_runtimes_disk_mounts_nothing(tmp_path, stand_in_wsl):
    code, result, rows, made, _ = attach(tmp_path, stand_in_wsl, {'models': False, 'runtimes': 'right'},
                                         runtime_only=True)
    assert code == 0, (result.stdout, result.stderr, rows)
    assert mounts(made) == [] and probes(made) == [PROBE['runtimes']]
    assert [row['disk'] for row in rows if row['stage'] == 'already_attached'] == ['runtimes']


def test_already_mounted_then_verified_is_success_with_one_row_saying_so(tmp_path, stand_in_wsl):
    code, result, rows, made, _ = attach(tmp_path, stand_in_wsl, {'models': 'right', 'runtimes': 'right'},
                                         fail_first_probe='runtimes')
    assert code == 0, (result.stdout, result.stderr, rows)
    assert mounts(made) == ['runtimes'] and probes(made) == [PROBE['models'], PROBE['runtimes'], PROBE['runtimes']]
    [row] = [row for row in rows if row.get('disk') == 'runtimes']
    assert row['stage'] == 'already_attached' and 'WSL_E_DISK_ALREADY_MOUNTED' in row['message']
    assert 'failed' not in [row['stage'] for row in rows]


def test_a_disk_attached_as_something_else_refuses_with_both_words(tmp_path, stand_in_wsl):
    code, result, rows, made, _ = attach(tmp_path, stand_in_wsl, {'models': 'right', 'runtimes': 'wrong'})
    assert code == -1, (result.stdout, result.stderr, rows)
    assert mounts(made) == ['runtimes']
    [failed] = [row for row in rows if row['stage'] == 'failed']
    assert failed['message'].startswith('Could not attach the runtimes disk (wsl --mount exit -1): ')
    assert failed['message'].endswith('WSL_E_DISK_ALREADY_MOUNTED') and '\x00' not in failed['message']
    assert failed['probe'].endswith('Model storage refused: mounted filesystem identity differs'), failed
    assert 'Model storage stopped: Could not attach the runtimes disk' in result.stdout


def test_a_missing_check_script_refuses_and_names_it_before_any_wsl_call(tmp_path, stand_in_wsl):
    code, result, rows, made, _ = attach(tmp_path, stand_in_wsl, {'models': False, 'runtimes': 'right'},
                                         missing='runtime_volume.py')
    assert code == 1, (result.stdout, result.stderr, rows)
    assert made == []
    [failed] = [row for row in rows if row['stage'] == 'failed']
    message = 'Cannot check the runtimes disk: packaging/linux/runtime_volume.py is missing from this installation.'
    assert failed['message'] == message and failed['disk'] == 'runtimes'
    assert f'Model storage stopped: {message}' in result.stdout


def test_a_failed_path_lookup_refuses_with_wsl_words(tmp_path, stand_in_wsl):
    code, result, rows, made, _ = attach(tmp_path, stand_in_wsl, {'models': False, 'runtimes': False},
                                         wslpath='fail')
    assert code == -1, (result.stdout, result.stderr, rows)
    assert mounts(made) == [] and probes(made) == []
    [failed] = [row for row in rows if row['stage'] == 'failed']
    assert failed['message'].startswith("Cannot resolve this installation's Linux path (wsl exit -1): ")
    assert failed['message'].endswith('WSL_E_DISTRO_NOT_FOUND') and '\x00' not in failed['message']
