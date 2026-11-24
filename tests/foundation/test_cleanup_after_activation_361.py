"""Source361: CleanupOriginals after activation. The new disk is AR's live data by then (AR writes it), so cleanup
compares only the frozen retained originals with their receipts, never the new disk. A real child process runs the
migration and the cleanup; the storage is a stand-in (verify_volume returns a tmp folder, bind records its call).
Every tree is under the test's own tmp folder; nothing reads or writes a path AR uses."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

MODULE = Path(__file__).resolve().parents[2] / 'packaging/linux/migrate_model_storage.py'
VOLUME_ID = 'a' * 32
CONFIG = {'schema': 1, 'kind': 'runtimes', 'volume_id': VOLUME_ID,
          'filesystem_uuid': '01234567-89ab-cdef-0123-456789abcdef', 'roots': ['components', 'releases']}

STAND_IN = r'''
import json, os
from pathlib import Path

class StandIn:
    """Runtime storage stand-in: a tmp folder is the volume; bind only records."""
    def __init__(self, case):
        self.case = Path(case)
        self.TARGETS = {'components': self.case / 'targets/components', 'releases': self.case / 'targets/releases'}
    def plain(self, path):
        return Path(os.path.abspath(path))
    def require(self, condition, message):
        if not condition:
            raise ValueError(message)
    def verify_volume(self, config, root=None):
        root = self.plain(root)
        self.require(root.is_dir(), 'stand-in volume missing')
        return root
    def read(self, path):
        return json.loads(Path(path).read_bytes())
    def write_config(self, config, path):
        path = Path(path)
        if path.exists():
            self.require(self.read(path) == config, 'existing configuration differs')
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config, sort_keys=True) + '\n')
    def bind(self, config, root, targets):
        with (self.case / 'binds.jsonl').open('a') as stream:
            stream.write(json.dumps({key: str(value) for key, value in targets.items()}) + '\n')
        return {'runtime_volume_verified': True, 'volume_id': config['volume_id']}
    def verify_bindings(self, config, root=None, targets=None):
        return {'runtime_volume_verified': True}
'''

CHILD = r'''
import importlib.util, json, os, signal, sys
from pathlib import Path
case, action = Path(sys.argv[2]), sys.argv[3]
spec = importlib.util.spec_from_file_location('m', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
exec(compile((case / 'stand_in.py').read_text(), 'stand_in', 'exec'))
storage = StandIn(case)
config = json.loads((case / 'config.json').read_text())
if action == 'migrate':
    result = m.migrate_runtime(config, 10 ** 12, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                               state=case / 'state', progress=m.Progress(None, out=lambda text: None))
else:
    if os.environ.get('KILL_IN_REMOVAL'):
        # Cut off after the intent: the first retained root goes whole, half the files of the second, then SIGKILL.
        real, calls = m.shutil.rmtree, []
        def rmtree(path):
            calls.append(path)
            if len(calls) == 1:
                return real(path)
            files = sorted(p for p in Path(path).rglob('*') if p.is_file() and not p.is_symlink())
            for p in files[:len(files) // 2]:
                p.unlink()
            os.kill(os.getpid(), signal.SIGKILL)
        m.shutil.rmtree = rmtree
    result = m.cleanup_originals(config, storage.TARGETS, case / 'volume', case / 'state', storage=storage,
                                 kind='runtime')
print(json.dumps(result), flush=True)
'''


def tree(tmp_path):
    case = tmp_path / 'case'
    for key in CONFIG['roots']:
        root = case / 'targets' / key
        for index in range(40):
            folder = root / f'pkg{index // 10}' / 'lib'
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f'f{index:03d}.py').write_bytes(os.urandom(100 + index))
        (root / 'bin').mkdir()
        (root / 'bin/engine').write_bytes(os.urandom(4096))
        os.link(root / 'bin/engine', root / 'bin/engine-link')
        os.symlink('engine', root / 'bin/alias')
        (case / 'volume' / key).mkdir(parents=True)
    (case / 'state').mkdir()
    (case / 'config.json').write_text(json.dumps(CONFIG))
    (case / 'stand_in.py').write_text(STAND_IN)
    (case / 'child.py').write_text(CHILD)
    return case


def run(case, action, **env):
    return subprocess.run([sys.executable, str(case / 'child.py'), str(MODULE), str(case), action],
                          capture_output=True, text=True, timeout=300,
                          env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', **env})


def retained(case):
    return {key: Path(str(case / 'targets' / key) + '.pre-runtime-volume-' + VOLUME_ID) for key in CONFIG['roots']}


def snapshot(roots):
    rows = {}
    for root in roots:
        for directory, folders, files in os.walk(root):
            for name in folders + files:
                item = (Path(directory) / name).lstat()
                rows[str(Path(directory) / name)] = (item.st_mode, item.st_size, item.st_mtime_ns)
    return rows


def migrated(tmp_path):
    case = tree(tmp_path)
    done = run(case, 'migrate')
    assert done.returncode == 0, done.stderr[-1500:]
    assert json.loads(done.stdout.splitlines()[-1])['originals_retained']
    assert all(path.is_dir() for path in retained(case).values())
    return case


def use_the_new_disk(volume):
    """What AR's use does to the new disk after activation, and more: a file written in place, one replaced, one
    added, one removed, a copied folder removed, a link changed, a mode and a root's mode changed, a use claim
    written and deleted."""
    with (volume / 'components/pkg0/lib/f000.py').open('ab') as stream:
        stream.write(b'written in place')
    fresh = volume / 'releases/pkg1/lib/f010.py.new'
    fresh.write_bytes(b'replaced')
    os.replace(fresh, volume / 'releases/pkg1/lib/f010.py')
    (volume / 'components/pkg0/lib/added.py').write_bytes(b'added')
    (volume / 'releases/pkg2/lib/f020.py').unlink()
    shutil.rmtree(volume / 'components/pkg3')
    (volume / 'releases/bin/alias').unlink()
    os.symlink('engine-link', volume / 'releases/bin/alias')
    os.chmod(volume / 'components/bin/engine', 0o700)
    os.chmod(volume / 'releases', 0o700)
    uses = volume / 'components/bin/.component-runtime-use'
    uses.mkdir()
    (uses / 'claim.json').write_text('{"pid": 1}')
    (uses / 'claim.json').unlink()


def test_cleanup_after_activation_passes_while_ar_has_used_the_new_disk(tmp_path):
    case = migrated(tmp_path)
    volume = case / 'volume'
    use_the_new_disk(volume)
    cleaned = run(case, 'cleanup')
    assert cleaned.returncode == 0, cleaned.stderr[-1500:]
    assert json.loads(cleaned.stdout.splitlines()[-1])['originals_removed']
    assert not any(path.exists() or path.is_symlink() for path in retained(case).values())
    assert (volume / '.migration-originals-removed.json').is_file()
    # The new disk is left as AR left it.
    assert (volume / 'components/pkg0/lib/f000.py').read_bytes().endswith(b'written in place')
    assert (volume / 'releases/pkg1/lib/f010.py').read_bytes() == b'replaced'
    assert (volume / 'components/pkg0/lib/added.py').is_file() and os.readlink(volume / 'releases/bin/alias') == 'engine-link'


@pytest.mark.parametrize('what', ['changed', 'added', 'removed'])
def test_a_retained_original_that_moved_after_activation_refuses_and_removes_nothing(tmp_path, what):
    case = migrated(tmp_path)
    old = retained(case)
    with (case / 'volume/components/pkg0/lib/f000.py').open('ab') as stream:
        stream.write(b'AR used the new disk too')
    folder = old['releases'] / 'pkg1/lib'
    if what == 'changed':
        with (folder / 'f010.py').open('ab') as stream:
            stream.write(b'changed')
    elif what == 'added':
        (folder / 'extra.py').write_bytes(b'added')
    else:
        (folder / 'f011.py').unlink()
    before = snapshot(old.values())
    refused = run(case, 'cleanup')
    assert refused.returncode != 0
    assert 'Retained runtime originals changed after activation' in refused.stderr, refused.stderr[-1500:]
    assert 'Nothing was removed' in refused.stderr
    assert snapshot(old.values()) == before
    assert not (case / 'volume/.migration-cleanup-started.json').exists()
    assert not (case / 'volume/.migration-originals-removed.json').exists()


def test_a_cleanup_cut_off_after_its_intent_finishes_after_the_new_disk_changed(tmp_path):
    case = migrated(tmp_path)
    old = retained(case)
    cut = run(case, 'cleanup', KILL_IN_REMOVAL='1')
    assert cut.returncode == -signal.SIGKILL, cut.stderr[-1500:]
    assert (case / 'volume/.migration-cleanup-started.json').is_file()
    assert not old['components'].exists() and old['releases'].is_dir()
    assert not (case / 'volume/.migration-originals-removed.json').exists()
    use_the_new_disk(case / 'volume')
    again = run(case, 'cleanup')
    assert again.returncode == 0, again.stderr[-1500:]
    assert not any(path.exists() or path.is_symlink() for path in old.values())
    assert (case / 'volume/.migration-originals-removed.json').is_file()
