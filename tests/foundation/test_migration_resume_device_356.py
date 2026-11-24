"""Source356: a migration resumes after the kernel gave the disks other device numbers (a VM restart or a reboot between
runs). Stand-ins as in test_migration_351 (a tmp folder is the volume; AR's real quiesce against a stand-in state); the
copies that are killed and resumed run in a real child process. The restart is made by rewriting the device field of
every saved identity (the roots receipt and each journal row, source and destination) to a number the disk does not
have, as rows from an earlier boot hold it. Nothing reads or writes /var/lib, /var/cache, /run or any path AR uses."""
import importlib.util
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys

import pytest

_spec = importlib.util.spec_from_file_location('migration_351_helpers', Path(__file__).with_name('test_migration_351.py'))
helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(helpers)
MODULE, CONFIG, load, case_tree, stand_in = (helpers.MODULE, helpers.CONFIG, helpers.load, helpers.case_tree,
                                             helpers.stand_in)
ENV = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}


def restart_device_numbers(case):
    """Every saved device field becomes a number this disk does not have. Returns that number."""
    number = os.stat(case).st_dev + 7
    volume = case / 'volume'
    roots = volume / '.migration-roots.json'
    body = json.loads(roots.read_text())
    for row in body['roots'].values():
        if row is not None:
            row['source_inode'][0] = number
    roots.write_text(json.dumps(body) + '\n')
    journal = volume / '.migration.jsonl'
    lines = []
    for line in journal.read_bytes().splitlines(keepends=True):
        if not line.endswith(b'\n'):
            lines.append(line)  # A torn tail stays as it is; the next run drops it.
            continue
        row = json.loads(line)
        row['source'][0] = number
        if 'destination' in row:
            row['destination'][0] = number
        lines.append(json.dumps(row, sort_keys=True).encode() + b'\n')
    journal.write_bytes(b''.join(lines))
    return number


def journal_rows(case):
    data = (case / 'volume/.migration.jsonl').read_bytes()
    return [json.loads(line) for line in data[:data.rfind(b'\n') + 1].splitlines()]


def run_child(case, *, kill_after_copy_rows=None):
    """One migration in a real child process; killed with SIGKILL after that many copy rows when given."""
    process = subprocess.Popen([sys.executable, str(case / 'child.py'), str(MODULE), str(case)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=ENV)
    seen, lines = 0, []
    for line in process.stdout:
        lines.append(line)
        row = json.loads(line) if line.startswith('{') else {}
        seen += row.get('phase') == 'copy'
        if kill_after_copy_rows is not None and seen >= kill_after_copy_rows:
            process.send_signal(signal.SIGKILL)
            break
    process.stdout.close()
    errors = process.stderr.read()
    process.stderr.close()
    return process.wait(300), lines, errors


def unique_file_bytes(case, keep=lambda key, relative: True):
    sizes = {}
    for key in CONFIG['roots']:
        root = case / 'targets' / key
        for directory, _, files in os.walk(root):
            for name in files:
                item = (Path(directory) / name).lstat()
                relative = (Path(directory) / name).relative_to(root).as_posix()
                if stat.S_ISREG(item.st_mode) and keep(key, relative):
                    sizes[item.st_ino] = item.st_size
    return sizes


def test_a_resume_after_the_device_numbers_changed_copies_only_what_was_not_receipted(tmp_path):
    """Run 1 is killed mid-copy; the device fields of its receipts are then another number (a restarted VM). Run 2
    accepts them (no refusal), copies only the files without a receipt, writes its own rows with no device number, and
    the final verify covers every entry."""
    m = load()
    case = case_tree(tmp_path, files=600, big=2)
    code, _, errors = run_child(case, kill_after_copy_rows=120)
    assert code == -signal.SIGKILL, errors[-1500:]
    rows_before = journal_rows(case)
    assert any(row['kind'] == 'file' for row in rows_before), 'run 1 left file receipts'
    restart_device_numbers(case)
    receipted = {(row['path'].split('/', 1)[0], row['path'].split('/', 1)[1])
                 for row in rows_before if row['kind'] == 'file'}
    receipted_inodes = set(unique_file_bytes(case, lambda key, relative: (key, relative) in receipted))
    expected = sum(size for inode, size in unique_file_bytes(case).items() if inode not in receipted_inodes)
    assert 0 < expected < sum(unique_file_bytes(case).values())
    code, lines, errors = run_child(case)
    assert code == 0, errors[-2500:]
    result = json.loads(lines[-1])['result']
    assert result['copied_bytes'] == expected, (result['copied_bytes'], expected)
    stages = [row['stage'] for row in map(json.loads, (line for line in lines if line.startswith('{'))) if 'stage' in row]
    assert stages[-1] == 'done' and 'failed' not in stages, stages
    written = journal_rows(case)[len(rows_before):]
    assert written and all(row['source'][0] is None for row in written), 'rows from now on hold no device number'
    assert all(row['destination'][0] is None for row in written if row['kind'] == 'file')
    roots = json.loads((case / 'volume/.migration-roots.json').read_text())
    assert all(row['source_inode'][0] is None for row in roots['roots'].values() if row)
    storage = stand_in(case)
    old = m.retained_roots(CONFIG, storage.TARGETS, storage=storage, kind='runtime')
    verified = m.validate_copy(CONFIG, old, case / 'volume', storage=storage, kind='runtime')
    entries = sum(1 for _ in m.entries(CONFIG, old, storage=storage, kind='runtime'))
    assert verified['entries_verified'] == entries == result['entries'] > 600


def test_an_activation_killed_after_the_renames_completes_after_the_device_numbers_changed(tmp_path):
    """The copy finishes, the originals are renamed, and the run is killed before the bind. After a restart (other
    device numbers) Migrate again verifies the copy against the retained originals and completes the bind."""
    case = case_tree(tmp_path, files=200, big=1)
    (case / 'kill-in-bind').write_text('')
    code, _, errors = run_child(case)
    assert code == -signal.SIGKILL, errors[-1500:]
    storage = stand_in(case)
    m = load()
    old = m.retained_roots(CONFIG, storage.TARGETS, storage=storage, kind='runtime')
    assert all(path.is_dir() for path in old.values()) and not (case / 'binds.jsonl').exists()
    restart_device_numbers(case)
    code, lines, errors = run_child(case)
    assert code == 0, errors[-2500:]
    assert json.loads(lines[-1])['result']['runtime_volume_verified'] is True
    assert (case / 'binds.jsonl').read_text().count('\n') == 1
    assert (case / 'volume/.migration-activated.json').exists()
    assert not (case / 'state/runtime-storage-migration.json').exists()


@pytest.mark.parametrize('interrupted', [False, True], ids=['cleanup', 'cleanup-resumed'])
def test_cleanup_of_the_retained_originals_after_the_device_numbers_changed(tmp_path, interrupted):
    """CleanupOriginals after a restart: the first run (validate_copy of the originals) and the resume of an
    interrupted one (the per-entry identity check of the retained originals) both accept rows from another boot."""
    m = load()
    case = case_tree(tmp_path, files=120, big=1)
    storage = stand_in(case)
    quiet = m.Progress(out=lambda text: None)
    m.migrate_runtime(CONFIG, 10 ** 12, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                      state=case / 'state', progress=quiet)
    old = m.retained_roots(CONFIG, storage.TARGETS, storage=storage, kind='runtime')
    if interrupted:
        storage.write_config(CONFIG, case / 'volume/.migration-cleanup-started.json')
    restart_device_numbers(case)
    result = m.cleanup_originals(CONFIG, storage.TARGETS, case / 'volume', case / 'state', storage=storage,
                                 kind='runtime')
    assert result['originals_removed'] and not any(path.exists() for path in old.values())


def test_a_real_change_still_refuses_after_the_device_numbers_changed(tmp_path):
    """Only the device number is left out. A source root replaced by another folder (another inode), a root's mode,
    a receipted file changed after its copy, a copied file changed on the disk, and a receipted path that left the
    source all still refuse; a file changed before its copy was finished is copied again with its new content."""
    m = load()
    case = case_tree(tmp_path, files=120, big=1)
    storage = stand_in(case)
    quiet = m.Progress(out=lambda text: None)
    volume = case / 'volume'
    m.copy(CONFIG, storage.TARGETS, volume, 10 ** 12, storage=storage, kind='runtime', progress=quiet)
    restart_device_numbers(case)
    assert m.validate_copy(CONFIG, storage.TARGETS, volume, storage=storage, kind='runtime')['entries_verified'] > 120

    releases = storage.TARGETS['releases']
    os.rename(releases, releases.with_name('releases-moved'))
    os.rename(releases.with_name('releases-moved'), releases)
    m.copy(CONFIG, storage.TARGETS, volume, 10 ** 12, storage=storage, kind='runtime', progress=quiet)  # Same inode.
    replacement = releases.with_name('releases-new')
    replacement.mkdir()
    os.chmod(replacement, stat.S_IMODE(releases.stat().st_mode))
    for child in releases.iterdir():
        os.rename(child, replacement / child.name)
    releases.rmdir()
    os.rename(replacement, releases)
    restart_device_numbers(case)
    with pytest.raises(ValueError, match='Runtime source root ownership changed since copying began'):
        m.copy(CONFIG, storage.TARGETS, volume, 10 ** 12, storage=storage, kind='runtime', progress=quiet)
    with pytest.raises(ValueError, match='Runtime source root changed after copying'):
        m.validate_runtime_roots(CONFIG, volume, storage, storage.TARGETS)

    case = case_tree(tmp_path / 'mode', files=60, big=1)
    storage = stand_in(case)
    volume = case / 'volume'
    m.copy(CONFIG, storage.TARGETS, volume, 10 ** 12, storage=storage, kind='runtime', progress=quiet)
    restart_device_numbers(case)
    mode = stat.S_IMODE(storage.TARGETS['components'].stat().st_mode)
    os.chmod(storage.TARGETS['components'], 0o700 if mode != 0o700 else 0o750)
    with pytest.raises(ValueError, match='Runtime source root ownership changed since copying began'):
        m.copy(CONFIG, storage.TARGETS, volume, 10 ** 12, storage=storage, kind='runtime', progress=quiet)
    os.chmod(storage.TARGETS['components'], mode)

    receipted = next(row['path'] for row in journal_rows(case) if row['kind'] == 'file' and 'big' not in row['path'])
    source = storage.TARGETS[receipted.split('/')[0]] / receipted.split('/', 1)[1]
    item = source.stat()
    os.utime(source, ns=(item.st_atime_ns, item.st_mtime_ns + 10 ** 9))
    with pytest.raises(ValueError, match='Migration source changed after verification'):
        m.validate_copy(CONFIG, storage.TARGETS, volume, storage=storage, kind='runtime')
    source.write_bytes(source.read_bytes() + b'changed before its copy finished')
    again = m.copy(CONFIG, storage.TARGETS, volume, 10 ** 12, storage=storage, kind='runtime', progress=quiet)
    assert again['copied_bytes'] == source.stat().st_size
    assert (volume / receipted).read_bytes() == source.read_bytes()
    assert m.validate_copy(CONFIG, storage.TARGETS, volume, storage=storage, kind='runtime')['entries_verified']

    copied = volume / receipted
    item = copied.stat()
    os.utime(copied, ns=(item.st_atime_ns, item.st_mtime_ns + 10 ** 9))
    with pytest.raises(ValueError, match='Copied runtime changed after verification'):
        m.validate_copy(CONFIG, storage.TARGETS, volume, storage=storage, kind='runtime')
    os.utime(copied, ns=(item.st_atime_ns, item.st_mtime_ns))

    # A path that leaves the source between runs: the resumed copy receipts its folder again, and its own receipt stays.
    gone = next(row['path'] for row in reversed(journal_rows(case)) if row['kind'] == 'file'
                and 'big' not in row['path'] and row['path'] != receipted)
    (storage.TARGETS[gone.split('/')[0]] / gone.split('/', 1)[1]).unlink()
    restart_device_numbers(case)
    m.copy(CONFIG, storage.TARGETS, volume, 10 ** 12, storage=storage, kind='runtime', progress=quiet)
    with pytest.raises(ValueError, match=r'inventory changed after copy: [\d,]+ entries in the source, [\d,]+ copied\. '
                                         r'Nothing was removed\. Running Migrate again gives the same answer\. Before '
                                         r'activation: run Abort, remove the partial runtimes disk'):
        m.validate_copy(CONFIG, storage.TARGETS, volume, storage=storage, kind='runtime')
