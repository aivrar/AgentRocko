"""Source351: runtime-disk migration on stand-ins (no mount). Every tree here is under the test's own tmp folder; the
storage object is a stand-in (verify_volume returns a tmp folder, bind records its call); quiesce is AR's real one
against a stand-in state. Nothing reads or writes /var/lib, /var/cache, /run or any path AR uses."""
import gc
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tracemalloc

import pytest

MODULE = Path(__file__).resolve().parents[2] / 'packaging/linux/migrate_model_storage.py'
CONFIG = {'schema': 1, 'kind': 'runtimes', 'volume_id': 'a' * 32,
          'filesystem_uuid': '01234567-89ab-cdef-0123-456789abcdef', 'roots': ['components', 'releases']}


def load():
    spec = importlib.util.spec_from_file_location('migrate_model_storage_351', MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STAND_IN = r'''
import json, os, signal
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
        flag = self.case / 'kill-in-bind'
        if flag.exists():  # A kill after the originals were renamed and before the bind (a power loss there).
            flag.unlink()
            os.kill(os.getpid(), signal.SIGKILL)
        with (self.case / 'binds.jsonl').open('a') as stream:
            stream.write(json.dumps({key: str(value) for key, value in targets.items()}) + '\n')
        return {'runtime_volume_verified': True, 'volume_id': config['volume_id']}
    def verify_bindings(self, config, root=None, targets=None):
        return {'runtime_volume_verified': True}
'''

CHILD = r'''
import errno, importlib.util, json, os, sys
from pathlib import Path
case = Path(sys.argv[2])
spec = importlib.util.spec_from_file_location('m', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.BATCH_ENTRIES = 25  # Small batches, so kills land between them with receipts not yet written.
if os.environ.get('FAULT') == 'short-write':
    # Disk full while appending receipts: the 3rd journal append writes half its bytes, the retry gets ENOSPC.
    real_write, appends = os.write, []
    def write(fd, data):
        try:
            journal = os.readlink(f'/proc/self/fd/{fd}').endswith('/.migration.jsonl')
        except OSError:
            journal = False
        if not journal:
            return real_write(fd, data)
        appends.append(len(data))
        if len(appends) == 3:
            return real_write(fd, bytes(data)[:len(data) // 2])
        if len(appends) > 3:
            raise OSError(errno.ENOSPC, 'No space left on device')
        return real_write(fd, data)
    m.os.write = write
exec(compile((case / 'stand_in.py').read_text(), 'stand_in', 'exec'))
from agent_rocko.operation_debug_log import OperationDebugLog
storage = StandIn(case)
config = json.loads((case / 'config.json').read_text())
progress = m.Progress(OperationDebugLog(case / 'logs'), every_bytes=1, every_seconds=0)
result = m.migrate_runtime(config, 10 ** 12, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                           state=case / 'state', progress=progress)
print(json.dumps({'result': result}), flush=True)
'''


def case_tree(tmp_path, files=1500, big=2):
    """Stand-in runtimes: many small files in many folders, two big ones, a hard link pair and a symlink."""
    case = tmp_path / 'case'
    for key in ('components', 'releases'):
        root = case / 'targets' / key
        for index in range(files // 2):
            folder = root / f'pkg{index // 20:03d}' / 'site-packages' / f'mod{index % 7}'
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f'file{index:05d}.py').write_bytes(os.urandom(64 + index % 4000))
        for index in range(big):
            (root / f'big{index}.bin').write_bytes(os.urandom(24 * 1024 * 1024))
        os.link(root / 'big0.bin', root / 'big0-link.bin')
        os.symlink('big1.bin', root / 'big1-alias.bin')
    (case / 'volume' / 'components').mkdir(parents=True)
    (case / 'volume' / 'releases').mkdir()
    (case / 'state').mkdir()
    (case / 'config.json').write_text(json.dumps(CONFIG))
    (case / 'stand_in.py').write_text(STAND_IN)
    (case / 'child.py').write_text(CHILD)
    return case


def stand_in(case):
    scope = {}
    exec(compile(STAND_IN, 'stand_in', 'exec'), scope)
    return scope['StandIn'](case)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(root):
    rows = {}
    for directory, folders, files in os.walk(root):
        for name in folders + files:
            path = Path(directory) / name
            item = path.lstat()
            rows[str(path)] = (item.st_mode, item.st_size, item.st_mtime_ns)
    return rows


def test_one_entry_costs_less_memory_than_the_bound_assumes(tmp_path):
    """C5: ENTRY_MEMORY_BYTES covers the peak a real copy() holds per entry (receipts loaded once, the inode map, the
    size map, the batch), on a fresh copy and on a resume where every receipt is loaded, with long runtime paths."""
    m = load()
    case = tmp_path / 'case'
    for index in range(4000):
        folder = (case / 'targets/releases' / f'{index // 400:064x}' / 'runtime/python/lib/python3.12/site-packages'
                  / f'package_{index // 40}' / 'subpackage')
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f'module_{index}.cpython-312-x86_64-linux-gnu.so').write_bytes(b'x' * (index % 300))
    (case / 'targets/components').mkdir(parents=True)
    for key in ('components', 'releases'):
        (case / 'volume' / key).mkdir(parents=True)
    storage = stand_in(case)
    quiet = m.Progress(out=lambda text: None)
    peaks = []
    for _run in ('fresh', 'resume'):
        gc.collect()
        tracemalloc.start()
        tracemalloc.reset_peak()
        baseline = tracemalloc.get_traced_memory()[0]
        result = m.copy(CONFIG, storage.TARGETS, case / 'volume', 10 ** 12, storage=storage, kind='runtime',
                        progress=quiet)
        peaks.append((tracemalloc.get_traced_memory()[1] - baseline) / result['entries'])
        tracemalloc.stop()
    print(f'peak per entry: fresh {peaks[0]:.0f} B, resume {peaks[1]:.0f} B; the bound assumes {m.ENTRY_MEMORY_BYTES}')
    assert result['entries'] > 4000
    assert max(peaks) < m.ENTRY_MEMORY_BYTES


def test_the_entry_limit_follows_the_memory_free_now(tmp_path):
    m = load()
    meminfo = tmp_path / 'meminfo'
    meminfo.write_text('MemTotal: 53000000 kB\nMemFree: 1000 kB\nMemAvailable: 40000000 kB\n')
    assert m.entry_limit(meminfo) == 40000000 * 1024 // 4 // m.ENTRY_MEMORY_BYTES  # 1,666,666 entries
    meminfo.write_text('MemAvailable: 400000 kB\n')
    assert m.entry_limit(meminfo) == 200000, 'C4: never below the former fixed bound (16,276 from memory alone)'
    assert m.entry_limit(tmp_path / 'missing') >= 200000, 'no meminfo: the free-pages figure, with the same floor'
    decided = m.run_entry_limit()
    m.entry_limit = lambda meminfo=None: 1  # Memory pressure later in the run changes nothing.
    assert m.run_entry_limit() == decided >= 200000


def test_preflight_counts_with_nothing_locked_or_written_and_refuses_before_anything_stops(tmp_path):
    m = load()
    case = case_tree(tmp_path, files=200, big=1)
    storage = stand_in(case)
    before = snapshot(case)
    result = m.preflight(CONFIG, storage.TARGETS, budget=10 ** 12, storage=storage, state=case / 'state')
    assert result['ready'] and result['entries'] > 200 and result['stops_ar'] is False and result['estimate']
    assert result['unique_file_bytes'] > 48 * 1024 ** 2
    assert snapshot(case) == before, 'read only: nothing created, changed or locked'
    with pytest.raises(ValueError, match='more than one run can hold in the memory free now; nothing was stopped'):
        m.preflight(CONFIG, storage.TARGETS, budget=10 ** 12, storage=storage, state=case / 'state', limit=100)
    with pytest.raises(ValueError, match='GB to copy, but the drive can take .* nothing was stopped or copied'):
        m.preflight(CONFIG, storage.TARGETS, budget=1024, storage=storage, state=case / 'state')
    removing = case / 'targets/releases' / ('.superseded-removing-' + 'b' * 64)
    removing.mkdir()
    with pytest.raises(ValueError, match='An old engine copy is still being removed. Start AR'):
        m.preflight(CONFIG, storage.TARGETS, budget=10 ** 12, storage=storage, state=case / 'state')
    removing.rmdir()
    # C6: a folder removed under the count is an error, never silently left out (os.walk's default skips it).
    # The leaf folder is removed right after its own name was counted and before the walk lists its contents.
    order = [name for name, _ in m.entries(CONFIG, storage.TARGETS, storage=storage, kind='runtime')]
    victim = max(name for name in order if name.startswith('releases/') and name.count('/') == 3)
    at, doomed = order.index(victim) + 1, storage.TARGETS['releases'] / victim.split('/', 1)[1]
    assert doomed.is_dir() and any(doomed.iterdir())

    class Remover:
        def walking(self, step, done):
            if done == at:
                shutil.rmtree(doomed)
    with pytest.raises(FileNotFoundError):
        m.preflight(CONFIG, storage.TARGETS, budget=10 ** 12, storage=storage, state=case / 'state',
                    progress=Remover())
    refusal = m.preflight_refusal(FileNotFoundError(2, 'No such file or directory', str(doomed)))
    assert refusal['reason'] == 'files changed while counting; run it again' and refusal['failure_type']
    assert 'nothing was stopped or changed' in m.preflight_refusal(PermissionError(13, 'denied'))['reason']
    (case / 'state/runtime-storage-migration.json').write_text('{}')
    with pytest.raises(ValueError, match='already in progress'):
        m.preflight(CONFIG, storage.TARGETS, budget=10 ** 12, storage=storage, state=case / 'state')


def test_the_copy_refuses_a_leftover_removal_folder_and_copies_nothing(tmp_path):
    m = load()
    case = case_tree(tmp_path, files=40, big=1)
    storage = stand_in(case)
    (case / 'targets/releases' / ('.superseded-removing-' + 'c' * 64)).mkdir()
    with pytest.raises(ValueError, match='still being removed'):
        m.migrate_runtime(CONFIG, 10 ** 12, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                          state=case / 'state', progress=m.Progress(out=lambda text: None))
    assert not (case / 'state/runtime-storage-migration.json').exists(), 'refused before the fence was written'
    assert not (case / 'volume/.migration.jsonl').exists()


def test_a_migration_killed_at_any_point_resumes_from_its_receipts(tmp_path):
    """A real child process runs the migration (real quiesce, real batching, AR's real operation log) and is killed
    with SIGKILL: mid-copy several times, once right as activation starts, and once after the originals were renamed
    but before the bind. Each run resumes from the receipts; the last one completes."""
    m = load()
    case = case_tree(tmp_path)
    child = [sys.executable, str(case / 'child.py')]
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    journal = case / 'volume/.migration.jsonl'
    kills, points = [], [5, 'short-write', 60, 200, 'verifying_and_activating', 'bind']
    for point in points:
        if point == 'short-write':
            # C1: disk full on a receipt append. The run stops with an error; the torn row is the last bytes of the
            # journal (nothing was appended after it), and the next run drops it and resumes.
            failed = subprocess.run([*child, str(MODULE), str(case)], capture_output=True, text=True,
                                    env={**env, 'FAULT': 'short-write'}, timeout=300)
            assert failed.returncode != 0 and 'No space left on device' in failed.stderr, failed.stderr[-1500:]
            data = journal.read_bytes()
            assert not data.endswith(b'\n'), 'the torn row is the tail'
            torn = data[data.rfind(b'\n') + 1:]
            assert torn and b'\n' not in torn
            assert all(json.loads(line) for line in data[:data.rfind(b'\n')].splitlines())
            kills.append((point, -signal.SIGKILL, {'stage': 'short write'}))
            continue
        if point == 'bind':
            (case / 'kill-in-bind').write_text('')
        process = subprocess.Popen([*child, str(MODULE), str(case)], stdout=subprocess.PIPE, text=True, env=env)
        seen, last = 0, None
        for line in process.stdout:
            last = json.loads(line) if line.startswith('{') else None
            seen += (last or {}).get('phase') == 'copy'
            if point != 'bind' and ((isinstance(point, int) and seen >= point)
                                    or (last or {}).get('stage') == point):
                process.send_signal(signal.SIGKILL)
                break
        process.stdout.close()
        code = process.wait(120)
        kills.append((point, code, last))
    assert all(code == -signal.SIGKILL for _, code, _ in kills), kills
    receipts_before_final = (case / 'volume/.migration.jsonl').read_bytes().count(b'\n')
    # C2: the last run's window closes after its first line. The run still finishes; its rows go on to the log.
    final = subprocess.Popen([*child, str(MODULE), str(case)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env)
    final.stdout.readline()
    final.stdout.close()
    _, errors = final.communicate(timeout=300)
    assert final.returncode == 0, errors[-2000:]
    assert b'Traceback' not in errors and b'BrokenPipe' not in errors, errors[-2000:]
    logged = [json.loads(line) for line in (case / 'logs/operations.jsonl').read_text().splitlines()]
    last = [row['details'] for row in logged if row['event_type'] == 'storage.migration.stage'][-1]
    assert last['stage'] == 'done', last
    storage = stand_in(case)
    old = m.retained_roots(CONFIG, storage.TARGETS, storage=storage, kind='runtime')
    assert all(path.is_dir() for path in old.values()), 'originals renamed and kept'
    assert m.validate_copy(CONFIG, old, case / 'volume', storage=storage, kind='runtime')['entries_verified'] > 1500
    for key, original in old.items():
        for directory, _, files in os.walk(original):
            for name in files:
                source = Path(directory) / name
                copied = case / 'volume' / key / source.relative_to(original)
                if source.is_symlink():
                    assert os.readlink(copied) == os.readlink(source)
                else:
                    assert digest(copied) == digest(source) and copied.stat().st_mode == source.stat().st_mode
        big, link = case / 'volume' / key / 'big0.bin', case / 'volume' / key / 'big0-link.bin'
        assert big.stat().st_ino == link.stat().st_ino, 'the hard link is kept as a hard link'
    assert not any((case / 'volume/.migration-partials').iterdir()), 'no partial copy left'
    assert (case / 'volume/.migration-activated.json').exists() and not (case / 'state/runtime-storage-migration.json').exists()
    assert receipts_before_final > 0
    rows = [json.loads(line) for line in (case / 'logs/operations.jsonl').read_text().splitlines()]
    kinds = [row['event_type'] for row in rows]
    assert 'storage.migration.progress' in kinds and 'storage.migration.stage' in kinds
    stages = [row['details'].get('stage') for row in rows if row['event_type'] == 'storage.migration.stage']
    assert stages.count('copying') >= 3 and stages[-1] == 'done', stages
    print('kills:', [(point, (last or {}).get('stage') or (last or {}).get('phase')) for point, _, last in kills])


def test_budget_refusal_abort_before_activation_refusal_after_and_cleanup_originals(tmp_path):
    m = load()
    case = case_tree(tmp_path, files=60, big=1)
    storage = stand_in(case)
    quiet = m.Progress(out=lambda text: None)
    with pytest.raises(ValueError, match='budget; nothing was copied'):
        m.migrate_runtime(CONFIG, 1024, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                          state=case / 'state', progress=quiet)
    assert not (case / 'state/runtime-storage-migration.json').exists()
    # Copy part way (a real kill is the test above), then abort: the fence goes, originals stay untouched.
    m.BATCH_ENTRIES = 5
    calls = []
    real_copied = m.Progress.copied

    def stop_part_way(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == 30:
            raise KeyboardInterrupt
        return real_copied(self, *args, **kwargs)
    m.Progress.copied = stop_part_way
    before = snapshot(case / 'targets')
    with pytest.raises(KeyboardInterrupt):
        m.migrate_runtime(CONFIG, 10 ** 12, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                          state=case / 'state', progress=quiet)
    m.Progress.copied = real_copied
    assert (case / 'state/runtime-storage-migration.json').exists()
    aborted = m.abort_runtime(CONFIG, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                              state=case / 'state')
    assert aborted['originals_untouched'] and not (case / 'state/runtime-storage-migration.json').exists()
    after = {path: row for path, row in snapshot(case / 'targets').items() if '.component-runtime-use' not in path}
    assert after == {path: row for path, row in before.items() if '.component-runtime-use' not in path}
    # Resume to the end, then abort is refused and cleanup removes the renamed originals only.
    done = m.migrate_runtime(CONFIG, 10 ** 12, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                             state=case / 'state', progress=quiet)
    assert done['originals_retained']
    with pytest.raises(ValueError, match='Activation has begun'):
        m.abort_runtime(CONFIG, storage=storage, targets=storage.TARGETS, root=case / 'volume', state=case / 'state')
    old = m.retained_roots(CONFIG, storage.TARGETS, storage=storage, kind='runtime')
    cleaned = m.cleanup_originals(CONFIG, storage.TARGETS, case / 'volume', case / 'state', storage=storage,
                                  kind='runtime')
    assert cleaned['originals_removed'] and not any(path.exists() for path in old.values())
    assert (case / 'volume/components/big0.bin').is_file()


def test_progress_rows_have_the_fields_the_window_prints():
    m = load()
    lines = []
    progress = m.Progress(out=lines.append, every_bytes=10, every_seconds=3600)
    progress.stage('copying', entries_total=5, bytes_total=100)
    progress.copied(1, 5, entries_total=5, bytes_total=100)  # Under every_bytes: no row.
    progress.copied(2, 20, entries_total=5, bytes_total=100)
    progress.stage('refused', reason='plain words')
    rows = [json.loads(line) for line in lines]
    assert [row['phase'] for row in rows] == ['stage', 'copy', 'stage']
    assert {'stage', 'elapsed_s'} <= set(rows[0]) and rows[2]['reason'] == 'plain words'
    assert {'entries', 'entries_total', 'copied_bytes', 'bytes_total', 'elapsed_s'} <= set(rows[1])
    ps = (MODULE.parents[1] / 'windows/migrate_model_storage.ps1').read_text(encoding='utf-8')
    for field in ('copied_bytes', 'bytes_total', 'entries_total', 'elapsed_s', 'entries'):
        assert f"$names '{field}'" in ps, field
    for field in ('stage', 'reason', 'step'):
        assert f'$row.{field}' in ps and f"$names -contains '{field}'" in ps, field


SAY_CHILD = r'''
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('m', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
progress = m.Progress(every_seconds=0)
for index in range(2000):  # The parent closes the pipe after the first line.
    progress.stage('copying', entries=index)
progress.stage('failed', action='migrate', failure_type='ValueError', reason='Runtime storage: x /var/lib/y')
m.say('{"result": "still here"}')
Path(sys.argv[2]).write_text('survived')
'''


def test_a_closed_window_never_fails_the_rows_or_the_failure_handler(tmp_path):
    """C2: stdout closed after one line; later rows, the failure row and the final print do not raise, and the
    process exits 0 with no BrokenPipe at its exit-time flush."""
    (tmp_path / 'child.py').write_text(SAY_CHILD)
    marker = tmp_path / 'marker'
    process = subprocess.Popen([sys.executable, str(tmp_path / 'child.py'), str(MODULE), str(marker)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    process.stdout.readline()
    process.stdout.close()
    _, errors = process.communicate(timeout=60)
    assert process.returncode == 0 and marker.read_text() == 'survived', errors[-2000:]
    assert b'BrokenPipe' not in errors and b'Traceback' not in errors, errors[-2000:]


def test_log_rows_carry_no_path_but_the_window_keeps_the_full_text():
    """M3: a require() message with paths goes to the window whole and to AR's log with each path replaced."""
    m = load()
    rows, lines = [], []

    class Log:
        def emit(self, **row):
            rows.append(row)
    progress = m.Progress(Log(), out=lines.append)
    message = 'Runtime storage: Special file in runtime storage: /var/lib/agent-rocko/components/runtime/x.sock'
    progress.stage('failed', action='migrate', failure_type='ValueError', reason=message,
                   detail='E:\\AgentRocko\\storage\\runtimes.vhdx and /mnt/wsl/agent-rocko-runtimes-abc')
    assert json.loads(lines[0])['reason'] == message
    logged = rows[0]['details']
    assert logged['failure_type'] == 'ValueError' and '<path>' in logged['reason']
    assert '/var' not in logged['reason'] and 'AgentRocko' not in logged['detail'] and '/mnt' not in logged['detail']


def test_counting_and_verifying_leave_rows_while_they_walk(tmp_path):
    """M4: a long walk writes a time-based row (entries so far) for the window and the log."""
    m = load()
    case = case_tree(tmp_path, files=100, big=1)
    storage = stand_in(case)
    lines = []
    progress = m.Progress(out=lines.append, every_seconds=0)
    m.inspect_sources(CONFIG, storage.TARGETS, storage=storage, kind='runtime', progress=progress)
    walks = [json.loads(line) for line in lines if json.loads(line)['phase'] == 'walk']
    assert walks and walks[-1]['step'] == 'counting' and walks[-1]['entries'] > 100 and 'elapsed_s' in walks[-1]


def test_runtime_refusals_name_runtimes_and_model_ones_are_unchanged(tmp_path):
    """M5: the refusals a user reads use the kind's own word."""
    m = load()
    case = case_tree(tmp_path, files=4, big=1)
    storage = stand_in(case)
    targets = {**storage.TARGETS, 'components': case / 'not-a-folder'}
    (case / 'not-a-folder').write_text('')
    with pytest.raises(ValueError, match='^Runtime source must be an unmounted directory'):
        list(m.entries(CONFIG, targets, storage=storage, kind='runtime'))
    with pytest.raises(ValueError, match='^Model source must be an unmounted directory'):
        list(m.entries(CONFIG, targets, storage=storage, kind='model'))
    source = MODULE.read_text(encoding='utf-8')
    assert "'Model volume needs" not in source and '{w} volume needs additional free space' in source


def test_a_torn_tail_is_dropped_by_seeking_and_nothing_else_is(tmp_path):
    """C5: drop_partial_tail cuts only an unfinished last row; a whole journal and an empty one are left alone."""
    m = load()
    journal = tmp_path / '.migration.jsonl'
    rows = b''.join(json.dumps({'path': f'components/{index}'}).encode() + b'\n' for index in range(5000))
    journal.write_bytes(rows + b'{"path": "compo')
    m.drop_partial_tail(journal)
    assert journal.read_bytes() == rows
    m.drop_partial_tail(journal)
    assert journal.read_bytes() == rows
    journal.write_bytes(b'{"no newline at all')
    m.drop_partial_tail(journal)
    assert journal.read_bytes() == b''
    m.drop_partial_tail(journal)
    assert journal.read_bytes() == b''


def make_socket_and_pipe(folder):
    """Source351b: a real unix socket (bound, then closed: the file stays, as a killed worker leaves it) and a real
    FIFO in `folder`. The bind uses a relative name, since a socket path is limited to 108 bytes."""
    import socket
    folder.mkdir(parents=True, exist_ok=True)
    here = os.getcwd()
    os.chdir(folder)
    try:
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind('ipc-0e8a.sock')
        listener.close()
    finally:
        os.chdir(here)
    os.mkfifo(folder / 'pipe.fifo')
    made = [folder / 'ipc-0e8a.sock', folder / 'pipe.fifo']
    assert stat.S_ISSOCK(made[0].lstat().st_mode) and stat.S_ISFIFO(made[1].lstat().st_mode)
    return made


def test_sockets_and_pipes_are_counted_left_behind_and_cleaned_with_the_originals(tmp_path):
    """Source351b: preflight passes and counts them; a full migrate copies everything else, validates and activates;
    the destination has neither; one stage row with no path; the retained originals keep them; cleanup removes them."""
    m = load()
    case = case_tree(tmp_path, files=60, big=1)
    storage = stand_in(case)
    made = (make_socket_and_pipe(case / 'targets/releases/pkg000/tmp')
            + make_socket_and_pipe(case / 'targets/components'))
    rows = []
    progress = m.Progress(out=rows.append)
    ready = m.preflight(CONFIG, storage.TARGETS, budget=10 ** 12, storage=storage, state=case / 'state',
                        progress=progress)
    assert ready['ready'] and ready['sockets_or_pipes_left'] == 4
    counted = m.inspect_sources(CONFIG, storage.TARGETS, storage=storage, kind='runtime')
    assert counted['sockets_or_pipes_left'] == 4 and counted['entries'] == ready['entries']
    done = m.migrate_runtime(CONFIG, 10 ** 12, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                             state=case / 'state', progress=progress)
    assert done['originals_retained'] and done['sockets_or_pipes_left'] == 4
    left = [json.loads(row) for row in rows if json.loads(row).get('stage') == 'left_behind']
    assert len(left) == 1 and left[0]['reason'] == '4 sockets or pipes left behind; they hold no data'
    assert left[0]['sockets_or_pipes_left'] == 4 and '/' not in json.dumps(left[0])
    # The destination: every regular file, link and folder of the originals, and no socket or pipe.
    old = m.retained_roots(CONFIG, storage.TARGETS, storage=storage, kind='runtime')
    # The stopped count includes the quiesce guard's own lease files, so it is checked against a recount of the
    # retained originals, not against the preflight's estimate.
    recount = m.inspect_sources(CONFIG, old, storage=storage, kind='runtime')
    assert recount['entries'] == done['entries'] >= ready['entries'] and recount['sockets_or_pipes_left'] == 4
    compared = 0
    for key, original in old.items():
        for directory, folders, files in os.walk(original):
            for name in folders + files:
                path = Path(directory) / name
                copied = case / 'volume' / key / path.relative_to(original)
                mode = path.lstat().st_mode
                if m.holds_no_data(mode):
                    assert not copied.exists() and not copied.is_symlink(), copied
                elif stat.S_ISREG(mode):
                    assert digest(copied) == digest(path)
                    compared += 1
                elif stat.S_ISLNK(mode):
                    assert os.readlink(copied) == os.readlink(path)
                else:
                    assert copied.is_dir() and not copied.is_symlink()
    assert compared >= 60
    for directory, folders, files in os.walk(case / 'volume'):
        for name in folders + files:
            assert not m.holds_no_data((Path(directory) / name).lstat().st_mode)
    assert (case / 'volume/releases/pkg000/tmp').is_dir()
    # The retained originals still hold them; cleanup's checks do not trip on them and remove them with the roots.
    for path in made:
        key = path.relative_to(case / 'targets').parts[0]
        assert m.holds_no_data((old[key] / path.relative_to(case / 'targets' / key)).lstat().st_mode)
    cleaned = m.cleanup_originals(CONFIG, storage.TARGETS, case / 'volume', case / 'state', storage=storage,
                                  kind='runtime')
    assert cleaned['originals_removed'] and not any(path.exists() for path in old.values())


def test_a_device_is_still_refused_before_anything_is_copied(tmp_path):
    """Source351b: only sockets and pipes are left out; a character device still refuses the preflight and the
    migrate, before the fence is written. Made with mknod, which needs root (the mirror runs as root)."""
    if os.geteuid() != 0:
        pytest.skip('a device node needs root; shown by reading entries() only')
    m = load()
    case = case_tree(tmp_path, files=20, big=1)
    storage = stand_in(case)
    device = case / 'targets/releases/pkg000/null-like'
    os.mknod(device, stat.S_IFCHR | 0o600, os.makedev(1, 3))
    try:
        assert stat.S_ISCHR(device.lstat().st_mode) and not m.holds_no_data(device.lstat().st_mode)
        quiet = m.Progress(out=lambda text: None)
        with pytest.raises(ValueError, match='Special file in runtime storage'):
            m.preflight(CONFIG, storage.TARGETS, budget=10 ** 12, storage=storage, state=case / 'state',
                        progress=quiet)
        with pytest.raises(ValueError, match='Special file in runtime storage'):
            m.migrate_runtime(CONFIG, 10 ** 12, storage=storage, targets=storage.TARGETS, root=case / 'volume',
                              state=case / 'state', progress=quiet)
        assert not (case / 'state/runtime-storage-migration.json').exists()
        assert not [path for path in (case / 'volume').rglob('*') if not path.is_dir()]
    finally:
        device.unlink()
