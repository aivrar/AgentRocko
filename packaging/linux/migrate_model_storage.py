"""Copy and verify managed model stores onto their ext4 volume, resumably.

Copy never removes originals or activates mounts. Commit requires every copied
entry to match its receipt and source metadata while the application is stopped.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

spec = importlib.util.spec_from_file_location('model_volume', Path(__file__).with_name('model_volume.py'))
volume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(volume)


def sync_directory(path):
    if os.name == 'posix':
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


# Source351a (C5): the peak a real copy() holds per entry (receipts loaded once, the inode map, the size map, the
# batch), measured by test_migration_351.py::test_one_entry_costs_less_memory_than_the_bound_assumes on a fresh
# copy and on a resume, with long runtime paths: 4,265 B fresh and 3,502 B resumed (Python 3.14, tracemalloc).
# This is that peak with about 44% headroom.
ENTRY_MEMORY_BYTES = 6144
# Source351a (C4): the fixed bound before Source351. The memory-derived limit never goes below it.
FORMER_ENTRY_BOUND = 200000
# Source350 renames an engine release to this before deleting it; a leftover one is finished by AR, never copied.
REMOVING_PREFIX = '.superseded-removing-'
# A batch is made durable at whichever comes first. Each batch costs one syncfs and one journal fsync.
BATCH_ENTRIES, BATCH_BYTES, BATCH_SECONDS = 2048, 256 * 1024 ** 2, 10.0


def entry_limit(meminfo=Path('/proc/meminfo')):
    """Source351: the entries one run can hold, from the memory available now (a quarter of it, at
    ENTRY_MEMORY_BYTES each), instead of a fixed number. Source351a (C4): never below the former fixed bound, so an
    inventory the old code took is never refused for memory."""
    try:
        for line in meminfo.read_text(encoding='ascii').splitlines():
            if line.startswith('MemAvailable:'):
                return max(FORMER_ENTRY_BOUND, int(line.split()[1]) * 1024 // 4 // ENTRY_MEMORY_BYTES)
    except (OSError, ValueError, IndexError):
        pass
    available = os.sysconf('SC_AVPHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')  # Free memory only: the smaller figure.
    return max(FORMER_ENTRY_BOUND, available // 4 // ENTRY_MEMORY_BYTES)


_RUN_LIMIT = None


def run_entry_limit():
    """Source351a (C4): the limit is decided once per run (this process) and every count and receipt load in the
    run uses that one value, so memory pressure after the fence cannot refuse a resume or the validation."""
    global _RUN_LIMIT
    if _RUN_LIMIT is None:
        _RUN_LIMIT = entry_limit()
    return _RUN_LIMIT


def word(kind):
    """Source351a (M5): the refusals a user reads name the kind being migrated."""
    return 'Runtime' if kind == 'runtime' else 'Model'


_STDOUT_OK = True


def say(text):
    """Source351a (C2): stdout is best effort. After the first failed write (a closed window: BrokenPipe), nothing
    more goes there and the run carries on; stdout is pointed at /dev/null so the exit-time flush cannot fail."""
    global _STDOUT_OK
    if not _STDOUT_OK:
        return
    try:
        print(text, flush=True)
    except (OSError, ValueError):
        _STDOUT_OK = False
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            os.close(devnull)
        except (OSError, ValueError, AttributeError):
            pass


# Source351a (M3): a path in a log row (a model may read the log); the window and stdout keep the full text.
_PATHS = re.compile(r'(?:[A-Za-z]:)?[\\/][^\s\'",;]*')


def no_paths(text):
    return _PATHS.sub('<path>', str(text))


def _raise(error):
    """Source351a (C6): a folder that cannot be read stops the walk; it is never left out of a copy or a check."""
    raise error


def sync_volume(root):
    """Source351: make every file and folder written on this volume so far durable at once (Linux syncfs)."""
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if not hasattr(libc, 'syncfs'):
            os.sync()
        elif libc.syncfs(descriptor) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    finally:
        os.close(descriptor)


class Progress:
    """Source351: where a long migration is. Each row goes to stdout (the Windows window prints a plain line) and,
    when given, to AR's own operation log, so a closed window or a long silence still leaves the last stage and
    amount on record. Copy rows come every `every_bytes` copied or `every_seconds`, whichever is first."""

    def __init__(self, log=None, *, every_bytes=1024 ** 3, every_seconds=30.0, out=None):
        self.log, self.every_bytes, self.every_seconds = log, every_bytes, every_seconds
        self.out = out if out is not None else say
        self.started = time.monotonic()
        self._last = (self.started, 0)
        self._walked = self.started

    def stage(self, stage, **details):
        self._write({'phase': 'stage', 'stage': stage, **details, 'elapsed_s': self._elapsed()})

    def copied(self, entries_done, copied_bytes, *, entries_total=None, bytes_total=None, force=False):
        now = time.monotonic()
        if not force and now - self._last[0] < self.every_seconds and copied_bytes - self._last[1] < self.every_bytes:
            return
        self._last = (now, copied_bytes)
        self._write({'phase': 'copy', 'entries': entries_done, 'entries_total': entries_total,
                     'copied_bytes': copied_bytes, 'bytes_total': bytes_total, 'elapsed_s': self._elapsed()})

    def walking(self, step, entries_done):
        """Source351a (M4): a long walk (counting, verifying) leaves a row every `every_seconds`."""
        now = time.monotonic()
        if now - self._walked < self.every_seconds:
            return
        self._walked = now
        self._write({'phase': 'walk', 'step': step, 'entries': entries_done, 'elapsed_s': self._elapsed()})

    def _elapsed(self):
        return round(time.monotonic() - self.started, 1)

    def _write(self, row):
        # Source351a (C2): neither the window nor the log can fail, block or change the migration.
        try:
            self.out(json.dumps(row, sort_keys=True))
        except Exception:
            pass
        if self.log is None:
            return
        stage = row.get('stage')
        logged = {key: no_paths(value)[:500] if key in {'reason', 'detail'} else value for key, value in row.items()}
        try:
            self.log.emit(level='WARNING' if stage in {'failed', 'refused'} else 'INFO',
                          event_type='storage.migration.' + ('stage' if row['phase'] == 'stage' else 'progress'),
                          component='runtime-storage-migration',
                          message=(f'Runtime disk migration: {stage}.' if stage else
                                   f"Runtime disk migration: {row.get('step') or 'copying'}."),
                          details=logged, outcome=stage if stage in {'failed', 'refused', 'done'} else None,
                          durable=True)
        except Exception as error:  # A row that can't be logged never stops the migration; the window still shows it.
            try:
                print(f'Progress row not logged: {type(error).__name__}', file=sys.stderr, flush=True)
            except Exception:
                pass


def write_result(path, result, *, storage=volume, kind='model'):
    storage.plain(path)
    fd, temporary = tempfile.mkstemp(prefix='.migration-result-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(result, stream)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def fingerprint(path):
    item = path.lstat()
    return [item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns, stat.S_IMODE(item.st_mode)]


def copied_fingerprint(path):
    # Adding a second hardlink changes ctime, but not the verified contents.
    value = fingerprint(path)
    return value[:4] + value[5:]


# Source356: the kernel gives a filesystem its device number (st_dev) when it is mounted, so the same disk can come back
# with another one after a VM restart or a reboot (seen: 2080 -> 2096) while nothing on it changed. One rule: no
# identity that is written to the disk and compared in a later run holds a device number. Receipts write the device
# field (always the first of a fingerprint) as null, and every comparison with a saved row leaves it out on both sides,
# so rows written before Source356 (a number there) still count on a resume. Checks made within one run (the in-run
# hardlink map, "source changed during copy", "crosses a mounted filesystem") keep st_dev.
def saved(value):
    """A fingerprint as a receipt stores it: the device field as null."""
    return [None, *value[1:]]


def same_saved(observed, recorded):
    """An observed fingerprint against a saved one, the device field left out on both sides."""
    return isinstance(recorded, list) and len(recorded) == len(observed) and list(observed[1:]) == recorded[1:]


def roots_identity(body):
    """The runtime roots receipt as compared across runs: each source_inode without its device field."""
    roots = body.get('roots') if isinstance(body, dict) else None
    if not isinstance(roots, dict):
        return body
    return {**body, 'roots': {key: {**row, 'source_inode': list(row.get('source_inode') or [])[1:]}
                              if isinstance(row, dict) else row for key, row in roots.items()}}


def ownership(path):
    value = path.lstat()
    return [value.st_uid, value.st_gid, stat.S_IMODE(value.st_mode)]


def preserve_ownership(path, owner):
    if os.name == 'posix':
        os.chown(path, owner[0], owner[1], follow_symlinks=False)
    if not path.is_symlink():
        os.chmod(path, owner[2])


def runtime_root_metadata(config, targets, root, storage):
    result = {}
    for key in config['roots']:
        source = storage.plain(targets[key])
        if not source.exists():
            result[key] = None
            continue
        storage.require(source.is_dir() and not os.path.ismount(source), 'Runtime source is already externally mounted')
        observed = source.stat()
        result[key] = {'source_inode': [None, observed.st_ino], 'owner': ownership(source)}
    body = {'volume_id': config['volume_id'], 'roots': result}
    receipt = root / '.migration-roots.json'
    if receipt.exists():
        storage.require(roots_identity(storage.read(receipt)) == roots_identity(body),
                        'Runtime source root ownership changed since copying began')
    for key, row in result.items():
        if row is not None:
            preserve_ownership(root / key, row['owner'])
    write_result(receipt, body, storage=storage)


def validate_runtime_roots(config, root, storage, targets=None, *, copies=True):
    receipt = root / '.migration-roots.json'
    body = storage.read(receipt)
    storage.require(body.get('volume_id') == config['volume_id'] and set(body.get('roots', {})) == set(config['roots']),
        'Runtime root metadata differs from its copied volume')
    for key, row in body['roots'].items():
        if row is not None:
            if copies:  # Source361: after activation the copied roots are AR's live data; cleanup passes False.
                storage.require(ownership(root / key) == row['owner'], 'Copied runtime root ownership changed')
            if targets is not None:
                source = storage.plain(targets[key])
                observed = source.stat()
                storage.require([observed.st_ino] == list(row['source_inode'])[1:]
                    and ownership(source) == row['owner'], 'Runtime source root changed after copying')


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while block := stream.read(8 * 1024 * 1024):
            digest.update(block)
            release_read_cache(stream, len(block))
    return digest.hexdigest()


def release_read_cache(stream, length):
    """Sequential migration reads do not benefit from retaining model-sized RAM."""
    if hasattr(os, 'posix_fadvise'):
        os.posix_fadvise(stream.fileno(), stream.tell() - length, length, os.POSIX_FADV_DONTNEED)


def holds_no_data(mode):
    """Source351b: a socket or a named pipe (FIFO) holds no data, and a migration runs with AR stopped under the
    quiesce guard, so none is in use. entries() leaves them out of every walk (count, copy, validation, cleanup check,
    preflight) through this one test, so all walks agree. Devices and anything else unknown are still refused."""
    return stat.S_ISSOCK(mode) or stat.S_ISFIFO(mode)


def entries(config, targets, *, storage=volume, kind='model', progress=None, step='counting', left=None):
    """Every entry of the roots, sorted per folder. Sockets and pipes are skipped (holds_no_data) and, when `left`
    (a dict) is given, counted in left['sockets_or_pipes']."""
    w = word(kind)
    count = 0
    for key in config['roots']:
        root = storage.plain(targets[key])
        if not root.exists():
            continue
        storage.require(root.is_dir() and not os.path.ismount(root), f'{w} source must be an unmounted directory: {root}')
        for directory, dirs, files in os.walk(root, followlinks=False, onerror=_raise):
            storage.require(Path(directory).stat().st_dev == root.stat().st_dev,
                           f'{w} source crosses a mounted filesystem')
            for name in sorted(dirs + files):
                source = Path(directory) / name
                storage.require(not name.startswith(REMOVING_PREFIX),
                    'An old engine copy is still being removed. Start AR and let its cleanup finish (it runs once '
                    'after each start), then migrate. Nothing was copied.')
                mode = source.lstat().st_mode
                if holds_no_data(mode):
                    if left is not None:
                        left['sockets_or_pipes'] = left.get('sockets_or_pipes', 0) + 1
                    continue
                storage.require(stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode),
                               f'Special file in {w.lower()} storage: {source}')
                count += 1
                if progress is not None:
                    progress.walking(step, count)
                yield key + '/' + source.relative_to(root).as_posix(), source


def load_receipts(path, *, storage=volume, kind='model', limit=None):
    limit = run_entry_limit() if limit is None else limit
    result = {}
    storage.plain(path)
    if path.exists():
        with path.open('rb') as stream:
            for line in stream:
                # Only a final incomplete append is recoverable; earlier corruption fails.
                if not line.endswith(b'\n'):
                    storage.require(not stream.read(1), 'Corrupt migration receipt')
                    break
                row = json.loads(line)
                name = row['path']
                storage.require(isinstance(name, str) and not name.startswith('/') and
                               all(p not in ('', '.', '..') for p in name.split('/')),
                               'Unsafe migration receipt path')
                result[row['path']] = row
                storage.require(len(result) <= limit, 'Migration receipts exceed the memory free now')
    return result


def drop_partial_tail(path):
    """Source351a (C5): drop only an uncommitted trailing partial record before another append, reading back from the
    end in small blocks; the journal is never read whole into memory."""
    if not path.exists():
        return
    with path.open('r+b') as stream:
        end = stream.seek(0, os.SEEK_END)
        if end == 0:
            return
        stream.seek(end - 1)
        if stream.read(1) == b'\n':
            return
        position = end
        while position > 0:
            step = min(64 * 1024, position)
            position -= step
            stream.seek(position)
            index = stream.read(step).rfind(b'\n')
            if index >= 0:
                stream.truncate(position + index + 1)
                break
        else:
            stream.truncate(0)
        os.fsync(stream.fileno())


def copy_requirements(config, targets, root, *, storage=volume, kind='model', prior=None, progress=None):
    """Estimate new allocations from verified receipts, including hardlinks."""
    validate_profile(config, storage, kind)
    limit = run_entry_limit()
    if prior is None:
        prior = load_receipts(root / '.migration.jsonl', storage=storage, limit=limit)
    sizes, verified, count, left = {}, {}, 0, {}
    for name, source in entries(config, targets, storage=storage, kind=kind, progress=progress, step='counting',
                                left=left):
        count += 1
        storage.require(count <= limit, f'More than {limit:,} entries: more than this run can hold in the memory '
                        'free now; nothing was copied')
        before = fingerprint(source)
        if not stat.S_ISREG(source.lstat().st_mode):
            continue
        identity = tuple(before[:2])
        sizes[identity] = before[2]
        row = prior.get(name)
        if row is None or row.get('kind') != 'file' or not same_saved(before, row.get('source')):
            continue
        destination = root / name
        storage.plain(destination.parent)
        if (not destination.is_symlink() and destination.is_file()
                and same_saved(copied_fingerprint(destination), row.get('destination'))
                and (kind != 'runtime' or ownership(destination) == row.get('owner'))):
            verified[identity] = (destination, row['sha256'])
    return {'unique_file_bytes': sum(sizes.values()),
        'remaining_file_bytes': sum(size for identity, size in sizes.items() if identity not in verified),
        'verified_inodes': verified, 'entries': count, 'sockets_or_pipes_left': left.get('sockets_or_pipes', 0)}


def copy(config, targets=None, root=None, budget=None, *, storage=volume, kind='model', progress=None,
         prior=None, inventory=None):
    """Source351a (C5): `prior` (the receipts, loaded once after drop_partial_tail) and `inventory` (its
    copy_requirements) may be passed by a caller that already holds them; then neither is loaded again."""
    validate_profile(config, storage, kind)
    w = word(kind)
    targets = storage.TARGETS if targets is None else targets
    root = storage.verify_volume(config, root)
    if kind == 'runtime':
        storage.require(not (root / '.migration-activated.json').exists(), 'Runtime disk is already activated; do not copy over it')
        runtime_root_metadata(config, targets, root, storage)
    receipt_path = root / '.migration.jsonl'
    if prior is None:
        drop_partial_tail(receipt_path)
        prior = load_receipts(receipt_path, storage=storage)
    progress = Progress() if progress is None else progress
    # A receipted hardlink may sort after an unreceipted alias on resume.
    # Seed all proven inodes so the allocation estimate and actual copy agree.
    if inventory is None:
        inventory = copy_requirements(config, targets, root, storage=storage, kind=kind, prior=prior,
                                      progress=progress)
    inode_targets, expected = inventory['verified_inodes'], inventory['entries']
    count, copied = 0, 0
    started = time.monotonic()
    with receipt_path.open('ab', buffering=0) as journal:
        # Source351: receipts wait in `batch` until one syncfs has made their entries durable; then they are written
        # with one journal fsync. A kill loses only unwritten receipts, and those entries are copied again on resume.
        batch, batch_bytes, batch_started = [], 0, time.monotonic()

        def flush():
            nonlocal batch, batch_bytes, batch_started
            if batch:
                sync_volume(root)
                # Source351a (C1): the whole batch or an error. A short write (disk full) is retried for the rest;
                # an error ends the run before any further append, so a torn row can only be the last one, which
                # the next run drops (drop_partial_tail) and load_receipts tolerates.
                view = memoryview(b''.join(batch))
                while view:
                    written = os.write(journal.fileno(), view)
                    if written <= 0:
                        raise OSError(errno.EIO, 'The migration journal write made no progress')
                    view = view[written:]
                os.fsync(journal.fileno())
            batch, batch_bytes, batch_started = [], 0, time.monotonic()

        for name, source in entries(config, targets, storage=storage, kind=kind):
            count += 1
            progress.copied(count, copied, entries_total=expected, bytes_total=inventory['remaining_file_bytes'])
            storage.require(count <= expected, 'The inventory grew during the copy; nothing past it was copied. '
                            'Run it again to resume.')
            destination = root / name
            storage.plain(destination.parent)
            before = fingerprint(source)
            source_owner = ownership(source) if kind == 'runtime' else None
            mode = source.lstat().st_mode
            previous = prior.get(name)
            if previous and same_saved(before, previous.get('source')):
                if stat.S_ISREG(mode) and destination.is_file() and not destination.is_symlink():
                    if (same_saved(copied_fingerprint(destination), previous.get('destination'))
                            and (source_owner is None or ownership(destination) == source_owner)):
                        inode_targets[tuple(before[:2])] = (destination, previous['sha256'])
                        continue
                elif stat.S_ISLNK(mode) and destination.is_symlink() and os.readlink(destination) == previous.get('link'):
                    continue
                elif stat.S_ISDIR(mode) and destination.is_dir() and not destination.is_symlink():
                    continue
            if stat.S_ISDIR(mode):
                storage.require(not destination.is_symlink(), 'Destination directory is a link')
                destination.mkdir(parents=True, exist_ok=True)
                os.chmod(destination, before[-1])
                if source_owner is not None:
                    preserve_ownership(destination, source_owner)
                row = {'path': name, 'source': saved(before), 'kind': 'directory'}
            elif stat.S_ISLNK(mode):
                target = os.readlink(source)
                if destination.exists() or destination.is_symlink():
                    storage.require(destination.is_symlink() and os.readlink(destination) == target,
                                   f'Conflicting {w.lower()} link at destination')
                else:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.symlink_to(target)
                if source_owner is not None:
                    preserve_ownership(destination, source_owner)
                row = {'path': name, 'source': saved(before), 'kind': 'link', 'link': target}
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                storage.plain(destination.parent)
                storage.require(not destination.is_symlink(), f'{w} destination is a symlink')
                # Source360: one staging rule for both kinds, so a copy killed mid-file resumes without a hand.
                partial_root = storage.plain(root / '.migration-partials')
                partial_root.mkdir(exist_ok=True, mode=0o700)
                storage.require(partial_root.is_dir() and not os.path.ismount(partial_root)
                    and partial_root.stat().st_dev == root.stat().st_dev,
                    f'{w} partial staging is not on its owned volume')
                partial = partial_root / (hashlib.sha256(name.encode()).hexdigest() + '.part')
                storage.require(not partial.is_symlink() and (not partial.exists() or partial.is_file()),
                    f'{w} partial copy must be a regular owned staging file')
                # An unreceipted staging file never authorizes activation.
                # Recopy only that path on this exact verified volume.
                partial.unlink(missing_ok=True)
                # Before Source360 the model kind staged beside the destination; a killed run left that file. Only
                # this tool writes into its own new volume, so a plain file of that name that no receipt names is
                # such a leftover. A receipted one is a real copied entry and stays; anything else is refused.
                legacy = destination.with_name(destination.name + '.ar-copy-partial')
                if legacy.exists() or legacy.is_symlink():
                    storage.require(legacy.is_file() and not legacy.is_symlink()
                                    and name + '.ar-copy-partial' not in prior,
                                    f'Interrupted file copy needs inspection: {legacy} is not a plain leftover of an '
                                    'earlier copy (a receipt names it or it is not a regular file). Nothing was '
                                    'removed; move it off the disk and run Migrate again.')
                    legacy.unlink()
                existing_inode = inode_targets.get(tuple(before[:2]))
                if existing_inode is not None:
                    os.link(existing_inode[0], partial)
                    observed = existing_inode[1]
                else:
                    storage.require(budget is None or copied + before[2] <= budget,
                                   f'{w} migration exceeds available backing-drive space')
                    storage.require(shutil.disk_usage(root).free >= before[2] + 1024 ** 3,
                                   f'{w} volume needs additional free space')
                    digest = hashlib.sha256()
                    try:
                        with source.open('rb') as src, partial.open('xb') as dst:
                            while block := src.read(8 * 1024 * 1024):
                                dst.write(block)
                                digest.update(block)
                                release_read_cache(src, len(block))
                                copied += len(block)
                                batch_bytes += len(block)
                                progress.copied(count, copied, entries_total=expected,
                                                bytes_total=inventory['remaining_file_bytes'])
                            dst.flush()  # Made durable with its batch (sync_volume) before its receipt is written.
                        observed = digest.hexdigest()
                        storage.require(sha(partial) == observed, f'Copied {w.lower()} content verification failed')
                    except Exception:
                        partial.unlink(missing_ok=True)
                        raise
                storage.require(fingerprint(source) == before, f'{w} source changed during copy')
                if existing_inode is None:
                    if source_owner is not None:
                        preserve_ownership(partial, source_owner)
                    os.chmod(partial, before[-1])
                    os.utime(partial, ns=(source.stat().st_atime_ns, before[3]))
                os.replace(partial, destination)
                inode_targets[tuple(before[:2])] = (destination, observed)
                row = {'path': name, 'source': saved(before), 'kind': 'file', 'sha256': observed,
                       'destination': saved(copied_fingerprint(destination))}
            storage.require(fingerprint(source) == before, f'{w} source changed during migration')
            if source_owner is not None:
                row['owner'] = source_owner
            batch.append(json.dumps(row, sort_keys=True).encode() + b'\n')
            if (len(batch) >= BATCH_ENTRIES or batch_bytes >= BATCH_BYTES
                    or time.monotonic() - batch_started >= BATCH_SECONDS):
                flush()
        flush()
    progress.copied(count, copied, entries_total=expected, bytes_total=inventory['remaining_file_bytes'], force=True)
    result = {'phase': 'copied_and_verified', 'entries': count, 'copied_bytes': copied,
              'originals_removed': False, 'elapsed_s': round(time.monotonic()-started,1)}
    write_result(root / '.migration-copy-complete.json', result, storage=storage)
    return result


def validate_destinations(config, root, *, storage=volume, kind='model', progress=None):
    validate_profile(config, storage, kind)
    w = word(kind)
    root = storage.verify_volume(config, root)
    if kind == 'runtime':
        validate_runtime_roots(config, root, storage)
    storage.require((root / '.migration-copy-complete.json').is_file(), f'{w} copy has not completed')
    records = load_receipts(root / '.migration.jsonl', storage=storage)
    for index, (name, row) in enumerate(records.items(), 1):
        if progress is not None:
            progress.walking('checking copies', index)
        storage.require(name.split('/')[0] in config['roots'], f'Unknown copied {w.lower()} root')
        target = root / name
        storage.plain(target.parent)
        if row['kind'] == 'file':
            storage.require(not target.is_symlink() and same_saved(copied_fingerprint(target), row['destination']),
                           f'Copied {w.lower()} changed after verification')
        elif row['kind'] == 'link':
            storage.require(target.is_symlink() and os.readlink(target) == row['link'], f'Copied {w.lower()} link changed')
        else:
            storage.require(target.is_dir() and not target.is_symlink(), 'Copied directory changed')
        if 'owner' in row:
            storage.require(ownership(target) == row['owner'], 'Copied runtime ownership changed')
    return records


def validate_copy(config, targets=None, root=None, *, storage=volume, kind='model', progress=None):
    validate_profile(config, storage, kind)
    targets = storage.TARGETS if targets is None else targets
    root = storage.verify_volume(config, root)
    records = validate_destinations(config, root, storage=storage, kind=kind, progress=progress)
    if kind == 'runtime':
        validate_runtime_roots(config, root, storage, targets)
    count = 0
    for name, source in entries(config, targets, storage=storage, kind=kind, progress=progress, step='verifying'):
        count += 1
        row = records.get(name)
        storage.require(row is not None and same_saved(fingerprint(source), row['source']),
                        'Migration source changed after verification')
    storage.require(count == len(records), f'{word(kind)} inventory changed after copy: {count:,} entries in the '
                    f'source, {len(records):,} copied. Nothing was removed.' + (
                        ' Running Migrate again gives the same answer. Before activation: run Abort, remove the '
                        'partial runtimes disk once it is detached, then run PrepareRuntime and Migrate again.'
                        if kind == 'runtime' else ''))
    return {'entries_verified': count, 'originals_removed': False}


def load_copy_receipts(config, root, *, storage=volume, kind='model'):
    """Source361: the copy's receipts, with no comparison of the new disk's own entries."""
    w = word(kind)
    storage.require((root / '.migration-copy-complete.json').is_file(), f'{w} copy has not completed')
    records = load_receipts(root / '.migration.jsonl', storage=storage)
    storage.require(all(name.split('/')[0] in config['roots'] for name in records), f'Unknown copied {w.lower()} root')
    if kind == 'runtime':
        validate_runtime_roots(config, root, storage, copies=False)
    return records


def validate_retained(config, old, root, *, storage=volume, kind='model'):
    """Source361: after activation the new disk is live data (AR writes it), so it may differ from its receipts; the
    retained originals are frozen. Cleanup compares only them with their receipts' source side: every entry, the
    count, and (runtimes) each retained root's inode and owner. Before activation validate_copy stays the check."""
    w = word(kind).lower()
    records = load_copy_receipts(config, root, storage=storage, kind=kind)
    if kind == 'runtime':
        validate_runtime_roots(config, root, storage, old, copies=False)
    count, differing, first = 0, 0, None
    for name, source in entries(config, old, storage=storage, kind=kind, step='verifying'):
        count += 1
        row = records.get(name)
        if row is None or not same_saved(fingerprint(source), row['source']):
            differing += 1
            first = first or name
    storage.require(not differing, f'Retained {w} originals changed after activation: {differing:,} entries differ '
                    f'from their receipts (first: {first}). Nothing was removed.')
    storage.require(count == len(records), f'Retained {w} originals changed after activation: {count:,} entries now, '
                    f'{len(records):,} recorded. Nothing was removed.')
    return {'entries_verified': count, 'originals_removed': False}


def retained_roots(config, targets, *, storage=volume, kind='model'):
    validate_profile(config, storage, kind)
    return {key: Path(str(storage.plain(targets[key])) + f'.pre-{kind}-volume-' + config['volume_id'])
            for key in config['roots']}


def activate(config, targets=None, root=None, state=Path('/var/lib/agent-rocko'), *, storage=volume, kind='model',
             progress=None):
    """Swap only verified stores; originals stay available for explicit cleanup."""
    validate_profile(config, storage, kind)
    w = word(kind).lower()
    targets = storage.TARGETS if targets is None else targets
    root = storage.verify_volume(config, root)
    pending = state / f'{kind}-storage-migration.json'
    old = retained_roots(config, targets, storage=storage, kind=kind)
    activated = root / '.migration-activated.json'
    if activated.exists():
        storage.require(storage.read(activated) == config, f'Activated {w} volume identity differs')
        storage.require(storage.read(state / f'{kind}-storage.json') == config, f'Installed {w} storage differs')
        if pending.exists():
            storage.require(storage.read(pending) == config, f'Another {w} migration requires recovery')
        # A power loss can occur after Linux activation and before Windows saves
        # its guard. Rebind only this exact volume; never rename originals again.
        result = storage.bind(config, root, targets)
        if pending.exists():
            pending.unlink()
            sync_directory(pending.parent)
        return {**result, 'originals_retained': any(path.exists() for path in old.values()),
                'activation_replayed': True}
    if pending.exists():
        storage.require(storage.read(pending) == config, f'Another {w} migration requires recovery')
        # Complete an interrupted rename/mount transaction using the same files.
        sources = {key: old[key] if old[key].exists() else targets[key] for key in config['roots']}
        validate_copy(config, sources, root, storage=storage, kind=kind, progress=progress)
    else:
        storage.require(not any(path.exists() or path.is_symlink() for path in old.values()),
                       f'Retained {w} originals already exist; inspect before activation')
        validate_copy(config, targets, root, storage=storage, kind=kind, progress=progress)
        storage.write_config(config, pending)
    for key in config['roots']:
        target = storage.plain(targets[key])
        if not old[key].exists():
            if not target.exists():
                target.mkdir(parents=True)
            storage.require(not os.path.ismount(target), 'Original source unexpectedly mounted')
            target.rename(old[key])
            sync_directory(target.parent)
    result = storage.bind(config, root, targets)
    storage.write_config(config, state / f'{kind}-storage.json')
    storage.write_config(config, root / '.migration-activated.json')
    pending.unlink()
    sync_directory(pending.parent)
    return {**result, 'originals_retained': True}


def cleanup_originals(config, targets=None, root=None, state=Path('/var/lib/agent-rocko'), *, storage=volume, kind='model'):
    validate_profile(config, storage, kind)
    targets = storage.TARGETS if targets is None else targets
    root = storage.verify_volume(config, root)
    storage.require(not (state / f'{kind}-storage-migration.json').exists(), 'Complete migration before cleanup')
    storage.require(storage.read(root / '.migration-activated.json') == config,
                    f'{word(kind)} storage is not activated')
    storage.verify_bindings(config, root, targets)
    if (root / '.migration-originals-removed.json').exists():
        storage.require(storage.read(root / '.migration-originals-removed.json') == config, 'Cleanup identity differs')
        return {'originals_removed': True, 'volume_id': config['volume_id']}
    old = retained_roots(config, targets, storage=storage, kind=kind)
    intent = root / '.migration-cleanup-started.json'
    if intent.exists():
        storage.require(storage.read(intent) == config, 'Cleanup identity differs')
        records = load_copy_receipts(config, root, storage=storage, kind=kind)
        for name, source in entries(config, old, storage=storage, kind=kind):
            row = records.get(name)
            current = fingerprint(source)
            # Removing another link/directory child changes ctime and directory
            # size; compare remaining file content metadata, never trust a name.
            storage.require(row is not None and current[1] == row['source'][1], 'Retained original identity changed')
            if row['kind'] != 'directory':
                storage.require(current[1:4] + current[5:] == row['source'][1:4] + row['source'][5:],
                               'Retained original changed during cleanup')
    else:
        validate_retained(config, old, root, storage=storage, kind=kind)
        storage.write_config(config, intent)
    # Every retained original was checked against its receipt before deleting any; the new disk is live data.
    # Only the fixed, installation-owned renamed roots can be removed.
    for path in old.values():
        storage.plain(path)
        storage.require(not path.exists() or (path.is_dir() and not os.path.ismount(path)),
                        f'Unsafe retained {word(kind).lower()} root')
    for path in old.values():
        if path.exists():
            shutil.rmtree(path)
    storage.write_config(config, root / '.migration-originals-removed.json')
    return {'originals_removed': True, 'volume_id': config['volume_id']}


def validate_profile(config, storage, kind):
    storage.require(kind in {'model', 'runtime'} and ((storage is volume and kind == 'model')
        or (storage is not volume and kind == 'runtime' and config.get('kind') == 'runtimes')),
        'Storage kind and migration profile differ')


def inspect_sources(config, targets=None, *, storage=volume, kind='model', limit=None, progress=None):
    validate_profile(config, storage, kind)
    targets = storage.TARGETS if targets is None else targets
    limit = run_entry_limit() if limit is None else limit
    count, total, seen, left = 0, 0, set(), {}
    for _name, path in entries(config, targets, storage=storage, kind=kind, progress=progress, step='counting',
                               left=left):
        count += 1
        storage.require(count <= limit, f'More than {limit:,} entries: more than one run can hold in the memory '
                        'free now; nothing was stopped or copied')
        observed = path.lstat()
        if stat.S_ISREG(observed.st_mode) and (observed.st_dev, observed.st_ino) not in seen:
            total += observed.st_size
            seen.add((observed.st_dev, observed.st_ino))
    return {'entries': count, 'unique_file_bytes': total, 'sockets_or_pipes_left': left.get('sockets_or_pipes', 0),
            'copies_files': False, 'removes_originals': False}


def preflight(config, targets=None, budget=None, *, storage, state=Path('/var/lib/agent-rocko'), limit=None,
              progress=None):
    """Source351: count what a runtime migration would move while AR still runs: no lock, no quiesce, nothing of the
    engines is changed (Source351a, C7: the caller writes one row to AR's log). Refuses (ValueError, plain words)
    when the run cannot be done, before anything is stopped: a migration already in progress, more entries than the
    memory free now can hold, an unfinished engine-copy removal, or more bytes than the drive's copy budget. The
    result is an estimate (C6): engines can change until AR stops; Migrate's stopped, guarded count decides."""
    validate_profile(config, storage, 'runtime')
    pending = state / 'runtime-storage-migration.json'
    storage.require(not pending.exists() and not pending.is_symlink(),
        'A runtime migration is already in progress; resume Migrate or use Abort')
    limit = run_entry_limit() if limit is None else limit
    counted = inspect_sources(config, targets, storage=storage, kind='runtime', limit=limit, progress=progress)
    gib = 1024 ** 3
    storage.require(budget is None or counted['unique_file_bytes'] <= budget,
        f"{counted['unique_file_bytes'] / gib:.1f} GB to copy, but the drive can take {budget / gib:.1f} GB now; "
        'nothing was stopped or copied')
    return {'ready': True, 'estimate': True, 'entries': counted['entries'],
            'unique_file_bytes': counted['unique_file_bytes'], 'entry_limit': limit, 'budget_bytes': budget,
            'sockets_or_pipes_left': counted['sockets_or_pipes_left'],
            'stops_ar': False, 'copies_files': False}


def migrate_runtime(config, budget, *, storage, targets=None, root=None,
                    state=Path('/var/lib/agent-rocko'), guard=None, progress=None):
    """One stopped transaction: lock owners before inventory, through activation.

    The caller holds supervisor.lock throughout. Interrupted renames use the
    retained originals for the same owner leases, never fresh placeholder files.
    """
    validate_profile(config, storage, 'runtime')
    targets = storage.TARGETS if targets is None else targets
    root = storage.verify_volume(config, root)
    pending = state / 'runtime-storage-migration.json'
    if pending.exists():
        storage.require(storage.read(pending) == config, 'Another runtime migration requires recovery')
    old = retained_roots(config, targets, storage=storage, kind='runtime')
    activated = (root / '.migration-activated.json').exists()
    if activated:
        # Bind before the lease constructors can populate empty mountpoints.
        storage.require(storage.read(root / '.migration-activated.json') == config
            and storage.read(state / 'runtime-storage.json') == config,
            'Activated runtime identity differs')
        storage.bind(config, root, targets)
        sources = targets
    else:
        sources = {key: old[key] if old[key].exists() else targets[key] for key in config['roots']}
        storage.require(not any(path.exists() for path in old.values()) or pending.exists(),
            'Retained runtime originals require their migration fence')
    if guard is None:
        from agent_rocko.runtime_migration_guard import quiesce
        guard = quiesce
    progress = Progress() if progress is None else progress
    with guard(state, runtime_sources=sources):
        if activated or any(path.exists() for path in old.values()):
            progress.stage('activating', resumed=True)
            result = activate(config, targets, root, state, storage=storage, kind='runtime', progress=progress)
            progress.stage('done', resumed=True)
            return result
        storage.require(type(budget) is int and budget > 0, 'Supply the available backing-drive copy budget')
        progress.stage('counting')
        # Source351a (C5): the receipts are loaded once here and passed to the count and the copy.
        receipt_path = root / '.migration.jsonl'
        drop_partial_tail(receipt_path)
        prior = load_receipts(receipt_path, storage=storage, kind='runtime')
        preview = copy_requirements(config, targets, root, storage=storage, kind='runtime', prior=prior,
                                    progress=progress)
        storage.require(preview['remaining_file_bytes'] <= budget,
            'Migration exceeds the backing-drive budget; nothing was copied')
        left = preview['sockets_or_pipes_left']
        if left:  # Source351b: one row, no path; the retained originals keep them until CleanupOriginals.
            progress.stage('left_behind', sockets_or_pipes_left=left,
                           reason=f'{left} sockets or pipes left behind; they hold no data')
        storage.write_config(config, pending)
        progress.stage('copying', entries_total=preview['entries'], bytes_total=preview['remaining_file_bytes'])
        copied = copy(config, targets, root, budget, storage=storage, kind='runtime', progress=progress,
                      prior=prior, inventory=preview)
        del prior, preview  # Freed before the validation loads the receipts again.
        progress.stage('verifying_and_activating', entries=copied['entries'], copied_bytes=copied['copied_bytes'])
        result = activate(config, targets, root, state, storage=storage, kind='runtime', progress=progress)
        progress.stage('done', entries=copied['entries'], copied_bytes=copied['copied_bytes'])
        return {**result, 'copied_bytes': copied['copied_bytes'], 'entries': copied['entries'],
                'sockets_or_pipes_left': left}


def abort_runtime(config, *, storage, targets=None, root=None,
                  state=Path('/var/lib/agent-rocko'), guard=None):
    """Release the startup fence only before activation; keep every original."""
    validate_profile(config, storage, 'runtime')
    targets = storage.TARGETS if targets is None else targets
    old = retained_roots(config, targets, storage=storage, kind='runtime')
    installed = state / 'runtime-storage.json'
    storage.require(not installed.exists() and not installed.is_symlink()
        and not any(path.exists() or path.is_symlink() for path in old.values()),
        'Activation has begun; complete exact migration recovery instead of aborting')
    for path in targets.values():
        path = storage.plain(path)
        storage.require(not os.path.ismount(path) and (not path.exists() or path.is_dir()),
            'Runtime target is mounted or replaced; complete exact activation recovery')
    unverified = False
    try:
        root = storage.verify_volume(config, root)
    except (ValueError, OSError, subprocess.SubprocessError):
        # Before any root-disk activation effects, losing the *partial* disk
        # must not make the untouched original installation unusable.
        unverified = True
    if not unverified:
        storage.require(not (root / '.migration-activated.json').exists(),
            'Activation has begun; complete exact migration recovery instead of aborting')
    if guard is None:
        from agent_rocko.runtime_migration_guard import quiesce
        guard = quiesce
    with guard(state, runtime_sources=targets):
        pending = state / 'runtime-storage-migration.json'
        storage.require(not unverified or pending.exists() or pending.is_symlink(),
            'An unverified partial volume requires its exact root-disk migration fence')
        if pending.exists() or pending.is_symlink():
            storage.require(storage.read(pending) == config, 'Another runtime migration requires recovery')
            pending.unlink()
            sync_directory(pending.parent)
    return {'migration_aborted': True, 'originals_untouched': True,
        'partial_volume_retained': True, 'volume_unverified': unverified}


def preflight_refusal(error):
    """Source351a (C6): the plain line a refused preflight shows, never a traceback. A tree that changed under the
    count says so; the full error text goes to the window as `detail` (M3: the log row gets it without paths)."""
    if isinstance(error, ValueError):
        return {'failure_type': type(error).__name__, 'reason': str(error)[:500]}
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        reason = 'files changed while counting; run it again'
    else:
        reason = f'a folder or file could not be read ({type(error).__name__}); nothing was stopped or changed'
    return {'failure_type': type(error).__name__, 'reason': reason, 'detail': str(error)[:500]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('inspect', 'preflight', 'copy', 'verify', 'activate', 'migrate', 'abort',
                                           'cleanup-originals'))
    parser.add_argument('--kind', choices=('model', 'runtime'), default='model')
    parser.add_argument('--configuration', type=Path)
    parser.add_argument('--roots')
    parser.add_argument('--copy-budget-bytes', type=int)
    args = parser.parse_args()
    storage = volume
    if args.kind == 'runtime':
        from agent_rocko import runtime_storage
        storage = runtime_storage
    if args.action in {'inspect', 'preflight'} and args.kind == 'runtime' and args.configuration is None:
        # Preview needs source roots, not a fabricated disk identity or new VHD.
        roots = args.roots.split(',') if args.roots is not None else sorted(storage.TARGETS)
        storage.require(roots and len(set(roots)) == len(roots) and all(key in storage.TARGETS for key in roots),
            'Choose distinct supported runtime roots')
        config = {'kind': 'runtimes', 'roots': roots}
    else:
        storage.require(args.configuration is not None and args.roots is None,
            'Use the exact prepared configuration for migration')
        config = storage.validate(storage.read(args.configuration))
    validate_profile(config, storage, args.kind)
    storage.require((args.kind == 'runtime' and args.action not in {'copy', 'activate'})
        or (args.kind == 'model' and args.action not in {'migrate', 'abort', 'preflight'}),
        'Runtime migration requires the combined migrate action; model actions are unchanged')
    progress = Progress(_operation_log())
    if args.action == 'preflight':
        # Source351: lock-free, so it runs while AR still serves, before anyone stops it. Nothing of the engines is
        # changed; its one row goes to AR's log (Source351a, C7).
        quiet = Progress(None)  # The walk rows go to the window only; the log gets the one result row.
        try:
            result = preflight(config, budget=args.copy_budget_bytes, storage=storage, progress=quiet)
        except (ValueError, OSError) as error:
            progress.stage('refused', **preflight_refusal(error))
            raise SystemExit(2) from None
        progress.stage('preflight_ready', entries=result['entries'], unique_file_bytes=result['unique_file_bytes'],
                       entry_limit=result['entry_limit'], sockets_or_pipes_left=result['sockets_or_pipes_left'],
                       estimate=True)
        say(json.dumps(result))
        return
    try:
        _run(args, config, storage, progress)
    except BaseException as error:
        if args.action in {'migrate', 'abort'}:
            # Source351a (C2, M3): this handler cannot fail on a closed window; the log row's reason has no path.
            progress.stage('failed', action=args.action, failure_type=type(error).__name__, reason=str(error)[:500])
        raise


def _operation_log(root=Path('/var/log/agent-rocko')):
    """Source351: AR's own operation log, so its Logs page shows the migration's rows afterwards. None if absent."""
    try:
        from agent_rocko.operation_debug_log import OperationDebugLog
        return OperationDebugLog(root) if root.is_dir() and not root.is_symlink() else None
    except Exception:
        return None


def _run(args, config, storage, progress):
    # Share the exact supervisor lock, never infer a stopped app from a PID alone.
    import fcntl
    run = Path('/run/agent-rocko')
    run.mkdir(parents=True, exist_ok=True)
    with volume.plain(run / 'supervisor.lock').open('a+b') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        volume.require(not (run / 'supervisor.pid').exists(), 'Complete AR shutdown before migration')
        if args.action == 'migrate':
            result = migrate_runtime(config, args.copy_budget_bytes, storage=storage, progress=progress)
            say(json.dumps(result))
            return
        if args.action == 'abort':
            result = abort_runtime(config, storage=storage)
            progress.stage('aborted')
            say(json.dumps(result))
            return
        if args.kind == 'runtime':
            # Inspection/cleanup must not create fresh lease placeholders after
            # an interrupted rename. Only Migrate/Abort own fence recovery.
            pending = Path('/var/lib/agent-rocko/runtime-storage-migration.json')
            storage.require(not pending.exists() and not pending.is_symlink(),
                'Runtime migration is in progress; resume Migrate or use pre-activation Abort')
        from contextlib import ExitStack
        with ExitStack() as guards:
            if args.kind == 'runtime':
                from agent_rocko.runtime_migration_guard import quiesce
                guards.enter_context(quiesce(Path('/var/lib/agent-rocko')))
            if args.action == 'inspect':
                say(json.dumps(inspect_sources(config, storage=storage, kind=args.kind)))
                return
            if args.action == 'copy':
                storage.require(args.copy_budget_bytes is not None and args.copy_budget_bytes > 0,
                    'Supply the available backing-drive copy budget')
                root = storage.verify_volume(config)
                preview = copy_requirements(config, storage.TARGETS, root, storage=storage, kind=args.kind)
                storage.require(preview['remaining_file_bytes'] <= args.copy_budget_bytes,
                    'Migration exceeds the backing-drive budget; nothing was copied')
                if args.kind == 'runtime':
                    storage.write_config(config, Path('/var/lib/agent-rocko/runtime-storage-migration.json'))
                result = copy(config, budget=args.copy_budget_bytes, storage=storage, kind=args.kind)
            else:
                operation = {'verify': validate_copy, 'activate': activate,
                     'cleanup-originals': cleanup_originals}[args.action]
                result = operation(config, storage=storage, kind=args.kind)
    say(json.dumps(result))


if __name__ == '__main__':
    main()
