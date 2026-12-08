import hashlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import sys
import tarfile

import pytest

from agent_rocko import javascript_runtime as runtime
from agent_rocko import self_build_behavioral_qualification as gate


# The real runs make their own cgroup under /sys/fs/cgroup, start bubblewrap and run the image's verified Node: root
# on Linux with /usr/bin/bwrap and the installed runtime, as AR's distro is (a hosted CI runner is not).
real_sandbox = pytest.mark.skipif(
    sys.platform != 'linux' or not Path('/usr/bin/bwrap').exists() or os.geteuid() != 0
    or not (runtime.NODE_ROOT / 'node').exists(), reason='needs the Linux sandbox, root and the installed Node')


@pytest.fixture
def installer(monkeypatch, tmp_path):
    source = Path(__file__).resolve().parents[2] / 'packaging/linux/install_javascript_runtime.py'
    spec = importlib.util.spec_from_file_location('qa_node_installer', source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    files = {'node': b'fixture interpreter', 'LICENSE': b'fixture license'}
    locks = {name: (len(raw), hashlib.sha256(raw).hexdigest()) for name, raw in files.items()}
    monkeypatch.setattr(runtime, 'NODE_FILES', locks)
    monkeypatch.setattr(module, 'NODE_FILES', locks)
    archive = tmp_path / 'node.tar.xz'
    with tarfile.open(archive, 'w:xz') as package:
        for name, raw in files.items():
            suffix = 'bin/node' if name == 'node' else name
            info = tarfile.TarInfo(f'node-{runtime.NODE_VERSION}-linux-x64/{suffix}')
            info.size = len(raw)
            package.addfile(info, io.BytesIO(raw))
    monkeypatch.setattr(module, 'NODE_ARCHIVE_SHA256', hashlib.sha256(archive.read_bytes()).hexdigest())
    return module, archive, tmp_path / 'runtime' / runtime.NODE_VERSION


def test_installs_only_verified_interpreter_and_license_and_reuses_it(installer):
    module, archive, target = installer
    assert module.install(archive, target) == 'installed'
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in target.iterdir()}
    assert set(before) == {'node', 'LICENSE'}
    assert module.install(archive, target) == 'verified_existing'
    assert before == {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in target.iterdir()}


@pytest.mark.parametrize('change', ['corrupt', 'symlink', 'directory'])
def test_rejects_untrusted_archive_without_partial_install(installer, tmp_path, change):
    module, archive, target = installer
    if change == 'corrupt':
        archive.write_bytes(b'not the locked archive')
    elif change == 'symlink':
        linked = tmp_path / 'linked'; linked.symlink_to(archive); archive = linked
    else:
        archive = tmp_path
    with pytest.raises((OSError, ValueError)):
        module.install(archive, target)
    assert not target.exists()


@pytest.mark.parametrize('change', ['bytes', 'symlink', 'hardlink', 'writable', 'not_executable'])
def test_rejects_changed_installed_binary_without_overwriting_it(installer, tmp_path, change):
    module, archive, target = installer
    module.install(archive, target)
    node = target / 'node'
    original = node.read_bytes()
    if change == 'bytes':
        node.write_bytes(b'x' * len(original))
    elif change in {'symlink', 'hardlink'}:
        other = tmp_path / 'outside'; other.write_bytes(original); other.chmod(0o755)
        node.unlink()
        node.symlink_to(other) if change == 'symlink' else os.link(other, node)
    elif change == 'writable':
        node.chmod(0o777)
    else:
        node.chmod(0o644)
    before = node.read_bytes()
    with pytest.raises((OSError, ValueError)):
        module.install(archive, target)
    assert node.read_bytes() == before


def test_install_refuses_another_installer_owner(installer):
    import fcntl
    module, archive, target = installer
    target.parent.mkdir()
    with (target.parent / '.install.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            module.install(archive, target)
    assert not target.exists()


@real_sandbox
@pytest.mark.parametrize('passes', [True, False])
def test_real_javascript_runs_with_existing_containment_and_propagates_failure(tmp_path, passes):
    # Copy only the product and replace its candidate tests with one JS exercise.
    # The installed interpreter is read-only inside bwrap; no Windows escape route.
    source = Path(runtime.__file__).resolve().parents[1]
    def ignore(directory, names):
        if Path(directory).name == 'self_build_tests':
            return [name for name in names if name != '__init__.py']
        return [name for name in names if name in {'__pycache__', '.pytest_cache'}]
    shutil.copytree(source, tmp_path / 'src', ignore=ignore)
    javascript = '''import assert from 'node:assert/strict';
import fs from 'node:fs';
assert.equal(fs.existsSync('/var/lib/agent-rocko'), false);
assert.throws(() => fs.writeFileSync('/candidate/forbidden', 'x'));
fs.writeFileSync('/tmp/allowed', 'x');
assert.equal(fs.readFileSync('/tmp/allowed', 'utf8'), 'x');
assert.equal(1 + 1, EXPECTED);
'''.replace('EXPECTED', '2' if passes else '3')
    test = tmp_path / 'src/agent_rocko/self_build_tests/test_javascript_fixture.py'
    test.write_text('import subprocess, unittest\n'
        'from agent_rocko.javascript_runtime import javascript_test_command\n'
        'class JavaScript(unittest.TestCase):\n'
        '    def test_script(self):\n'
        '        result = subprocess.run(javascript_test_command() + ["--input-type=module"],\n'
        f'            input={javascript!r}, text=True, capture_output=True, timeout=15)\n'
        '        self.assertEqual(result.returncode, 0, result.stderr[-4096:])\n')
    result = gate.qualify(tmp_path)
    assert result['outcome'] == ('passed' if passes else 'failed'), result
    assert result['completion']['candidate']['tests'] == 1
    assert result['completion']['candidate']['failures'] == (0 if passes else 1)
    assert result['completion']['candidate']['errors'] == 0
    assert result['aggregate_containment']['enforced']
    assert result['aggregate_containment']['cleanup']['complete']



@real_sandbox
@pytest.mark.parametrize("passes", [True, False])
def test_workspace_python_command_can_execute_bundled_javascript_without_node_on_path(tmp_path, passes):
    # Exercise the same workspace-command sandbox used by a chat-created project,
    # rather than only the separate source self-build qualification path.
    expected = 2 if passes else 3
    javascript = (
        "const fs = require('node:fs'); const assert = require('node:assert/strict');"
        "assert.equal(fs.existsSync('/var/lib/agent-rocko'), false);"
        "fs.writeFileSync('/candidate/discarded', 'x');"
        f"assert.equal(1 + 1, {expected}); console.log('actual-workspace-javascript');"
    )
    (tmp_path / 'test_game.py').write_text(
        'import os, shutil, subprocess, sys\n'
        'from agent_rocko.javascript_runtime import javascript_test_command\n'
        'os.environ["PATH"] = "/unavailable-in-workspace-test"\n'
        'assert shutil.which("node") is None and shutil.which("nodejs") is None\n'
        'result = subprocess.run(javascript_test_command() + ["--input-type=commonjs"],\n'
        f'    input={javascript!r}, text=True, capture_output=True, timeout=15)\n'
        'print(result.stdout, end=""); print(result.stderr, file=sys.stderr, end="")\n'
        'raise SystemExit(result.returncode)\n', encoding='utf-8')
    result = gate.qualify(tmp_path, workspace_command=['python', 'test_game.py'], workspace_timeout_seconds=30)
    assert result['outcome'] == 'completed', result
    assert (result['returncode'] == 0) is passes, result
    assert ('actual-workspace-javascript' in result['log_tail']) is passes
    assert result['aggregate_containment']['enforced']
    assert result['aggregate_containment']['cleanup']['complete']
    assert not (tmp_path / 'discarded').exists()
