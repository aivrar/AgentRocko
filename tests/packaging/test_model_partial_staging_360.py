"""Source360: one staging rule for both kinds. A model-disk copy killed mid-file (a real child process, SIGKILL)
resumes on the next run and verifies; its staging folder is empty afterwards. A leftover `<name>.ar-copy-partial` from
the code before is removed when no receipt names it, and refused with words when one does. Every tree is under the
test's own tmp folder; verify_volume is a stand-in that returns it."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest

MODULE = Path(__file__).resolve().parents[2] / 'packaging/linux/migrate_model_storage.py'
CONFIG = {'roots': ['models', 'downloads']}
BIG = 48 * 1024 * 1024

CHILD = r'''
import importlib.util, json, sys, time
from pathlib import Path
case = Path(sys.argv[2])
spec = importlib.util.spec_from_file_location('m', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
root = case / 'volume'
m.volume.verify_volume = lambda *args, **kwargs: root
config = json.loads((case / 'config.json').read_text())
targets = {key: case / 'old' / key for key in config['roots']}

def out(line):
    print(line, flush=True)
    row = json.loads(line)
    # Hold mid-file once a block of the big file is written, so the parent's SIGKILL lands inside that file.
    if (case / 'hold').exists() and row.get('phase') == 'copy' and 4096 < row['copied_bytes'] < 4096 + %BIG%:
        time.sleep(60)

progress = m.Progress(None, every_bytes=1, every_seconds=0, out=out)
result = m.copy(config, targets, root, None, kind='model', progress=progress)
print(json.dumps({'result': result}), flush=True)
'''.replace('%BIG%', str(BIG))


def load():
    spec = importlib.util.spec_from_file_location('migrate_model_storage_360', MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tree(tmp_path):
    case = tmp_path / 'case'
    for key in CONFIG['roots']:
        (case / 'old' / key).mkdir(parents=True)
        (case / 'volume' / key).mkdir(parents=True)
    (case / 'old/models/a.bin').write_bytes(os.urandom(4096))
    (case / 'old/models/big.bin').write_bytes(os.urandom(BIG))
    (case / 'old/downloads/c.bin').write_bytes(os.urandom(1000))
    (case / 'config.json').write_text(json.dumps(CONFIG))
    (case / 'child.py').write_text(CHILD)
    return case


def run(case, **kwargs):
    return subprocess.run([sys.executable, str(case / 'child.py'), str(MODULE), str(case)], capture_output=True,
                          text=True, timeout=300, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}, **kwargs)


def verified(m, case, monkeypatch):
    monkeypatch.setattr(m.volume, 'verify_volume', lambda *args, **kwargs: case / 'volume')
    targets = {key: case / 'old' / key for key in CONFIG['roots']}
    return m.validate_copy(CONFIG, targets, case / 'volume')['entries_verified']


def leftovers(case):
    staged = case / 'volume/.migration-partials'
    return ([path.name for path in staged.iterdir()] if staged.is_dir() else []) + \
        [str(path) for path in (case / 'volume').rglob('*.ar-copy-partial')]


def test_a_model_copy_killed_mid_file_resumes_and_verifies(tmp_path, monkeypatch):
    m = load()
    case = tree(tmp_path)
    (case / 'hold').write_text('')
    process = subprocess.Popen([sys.executable, str(case / 'child.py'), str(MODULE), str(case)],
                               stdout=subprocess.PIPE, text=True, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    for line in process.stdout:
        row = json.loads(line)
        if row.get('phase') == 'copy' and 4096 < row['copied_bytes'] < 4096 + BIG:  # Inside big.bin (after a.bin).
            process.send_signal(signal.SIGKILL)
            break
    process.stdout.close()
    assert process.wait(60) == -signal.SIGKILL
    assert leftovers(case), 'the kill left a partly written file behind'
    (case / 'hold').unlink()
    second = run(case)
    assert second.returncode == 0, second.stderr[-1500:]
    result = json.loads(second.stdout.splitlines()[-1])['result']
    assert result['phase'] == 'copied_and_verified'
    assert verified(m, case, monkeypatch) == result['entries']
    assert leftovers(case) == [], 'nothing staged is left after the resume'
    for name in ('models/a.bin', 'models/big.bin', 'downloads/c.bin'):
        assert hashlib.sha256((case / 'volume' / name).read_bytes()).digest() == \
            hashlib.sha256((case / 'old' / name).read_bytes()).digest()


def test_an_unreceipted_old_style_partial_is_removed_and_the_entry_copied(tmp_path, monkeypatch):
    m = load()
    case = tree(tmp_path)
    (case / 'volume/models/big.bin.ar-copy-partial').write_bytes(b'half a file from the code before')
    result = run(case)
    assert result.returncode == 0, result.stderr[-1500:]
    assert verified(m, case, monkeypatch) == json.loads(result.stdout.splitlines()[-1])['result']['entries']
    assert leftovers(case) == []


def test_a_receipted_entry_of_that_name_is_kept_and_refused_with_words(tmp_path, monkeypatch):
    """A source file really named `<name>.ar-copy-partial` is a copied entry once a receipt names it: it is never
    removed, and the copy of `<name>` beside it stops with words that say what to do."""
    m = load()
    case = tree(tmp_path)
    real = case / 'old/models/big.bin.ar-copy-partial'
    real.write_bytes(b'a real model file with that name')
    assert run(case).returncode == 0
    (case / 'volume/models/big.bin').unlink()  # So the next run copies big.bin again, beside the receipted entry.
    again = run(case)
    assert again.returncode != 0
    assert 'Interrupted file copy needs inspection' in again.stderr and 'Nothing was removed' in again.stderr
    assert (case / 'volume/models/big.bin.ar-copy-partial').read_bytes() == real.read_bytes()


def test_a_link_with_the_old_name_is_refused_and_kept(tmp_path):
    case = tree(tmp_path)
    (case / 'volume/models/big.bin.ar-copy-partial').symlink_to('/etc/hostname')
    result = run(case)
    assert result.returncode != 0 and 'Interrupted file copy needs inspection' in result.stderr
    assert (case / 'volume/models/big.bin.ar-copy-partial').is_symlink()
