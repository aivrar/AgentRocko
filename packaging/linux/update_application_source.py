"""Stopped-app, dependency-free source updates; never build/export a Linux image.

The installed package keeps its ordinary RECORD integrity inventory. A durable
pending transaction prevents startup after interruption; recovery restores the
exact old files. This helper uses only Python's standard library.
"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import csv
import hashlib
import io
from itertools import islice
import json
import os
from pathlib import Path, PurePosixPath
import re
import signal
import stat
import sys
import tempfile
import time
import tokenize
import tomllib
import warnings
import zipfile

MAX_FILE = 16 * 1024 * 1024
MAX_TOTAL = 256 * 1024 * 1024
MAX_FILES = 20000
CATALOG_CONFIG = {'optional-components.json', 'inference-fleet-presets.json'}
COMPONENT_STATE_PATHS = {'components/installed-state.json', 'components/catalog-overlay.json'}
if 'catalog_overlay_base' not in globals():
    from agent_rocko.catalog_overlay import (catalog_overlay_base as catalog_overlay_base, additive_overlay_receipt,
        overlay_fingerprint, incorporated_overlay)
if 'engine_source_roots' not in globals():
    from agent_rocko.engine_source_updates import (engine_source_roots, engine_source_path_owner,
        engine_source_overrides, verified_engine_source_base_identities)
if 'source_tree_records_digest' not in globals():
    from agent_rocko.source_tree_identity import (_tree_digest, source_tree_records_digest,
        MAX_TREE_ENTRIES)
EDITABLE_CONFIG = {"api-examples-v1.json", "application-services.json"}
_TRACE_STARTUP = False


def startup_trace(stage, started, **details):
    if _TRACE_STARTUP:
        print(json.dumps({'stage': stage, 'elapsed_ms': round((time.monotonic() - started) * 1000),
                          **details}, sort_keys=True), file=sys.stderr, flush=True)


class CheckoutRefusal(ValueError):
    """A folder edit cannot be admitted. Installed integrity is checked separately.

    `immutable_config` marks a refusal decided only by the four immutable checkout files (pyproject.toml,
    optional-components.json, shared-python-graph.json, inference-fleet-presets.json) and image-sealed runtime
    metadata. The guardian may then keep the refusal cached across src/ edits."""

    def __init__(self, message, *, immutable_config=False):
        super().__init__(message)
        self.immutable_config = bool(immutable_config)


class CheckoutConflict(CheckoutRefusal):
    def __init__(self, differences):
        self.differences = differences
        names = ", ".join(row["path"] for row in differences[:8])
        super().__init__("Checkout conflicts with separately installed source: " + names
                         + "; installed files were retained. Merge or adopt them before restarting.")


def checkout_file_map(value):
    require(isinstance(value, dict) and len(value) <= MAX_FILES, "Invalid checkout baseline")
    result = {}
    for name, sha in value.items():
        relative(name)
        require((name.startswith(("src/", "contracts/", "engines/"))
                 or name in {"config/product/" + item for item in EDITABLE_CONFIG})
                and isinstance(sha, str) and re.fullmatch("[0-9a-f]{64}", sha),
                "Invalid checkout baseline member")
        result[name] = sha
    return result


def require(condition, message):
    if not condition:
        raise ValueError(message)


def plain(path, _verified=None):
    """Refuse a link or reparse point on the path or any ancestor.

    `_verified` (one caller's set or frozenset) holds directories this same call chain has already checked: the
    walk stops at the first of them and checks the rest top-down. Only directories are remembered, and only in a
    mutable set; a leaf file is lstat()-checked on every call."""
    path = Path(os.path.abspath(path))
    if _verified is None:
        for part in (path, *path.parents):
            if part.exists() or part.is_symlink():
                mode = part.lstat()
                require(not stat.S_ISLNK(mode.st_mode) and not getattr(mode, 'st_file_attributes', 0) & 0x400,
                        f"Link/reparse path refused: {part}")
        return path
    unchecked = []
    for part in (path, *path.parents):
        if part in _verified:
            break
        unchecked.append(part)
    remember = isinstance(_verified, set)
    for part in reversed(unchecked):
        try:
            mode = part.lstat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        require(not stat.S_ISLNK(mode.st_mode) and not getattr(mode, 'st_file_attributes', 0) & 0x400,
                f"Link/reparse path refused: {part}")
        if remember and stat.S_ISDIR(mode.st_mode):
            _verified.add(part)
    return path


def relative(name):
    require(isinstance(name, str) and name and '\\' not in name and ':' not in name
            and not PurePosixPath(name).is_absolute()
            and all(p not in ('', '.', '..') for p in name.split('/')),
            'Invalid source-relative path')
    return name


def pyproject_build_inputs(path):
    """What building and installing the wheel reads from pyproject.toml: [build-system], [project] and
    [tool.setuptools] without package-data (source assets are installed directly), and [tool.distutils], which
    setuptools also reads. Other tool tables (stored test commands, pytest, ruff) are not build inputs. A file that
    cannot be read or parsed refuses."""
    path = plain(path)
    try:
        require(path.is_file() and path.stat().st_size <= MAX_FILE, f'Invalid source file: {path}')
        value = tomllib.loads(path.read_text('utf-8'))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ValueError(f'Cannot read the build inputs of {path}: {error}') from error
    tool = value.get('tool', {})
    require(isinstance(tool, dict) and isinstance(tool.get('setuptools', {}), dict),
            f'Invalid tool settings in {path}')
    settings = {key: item for key, item in tool.get('setuptools', {}).items() if key != 'package-data'}
    return {'build-system': value.get('build-system'), 'project': value.get('project'), 'tool.setuptools': settings,
            'tool.distutils': tool.get('distutils')}


@contextmanager
def folder_input(name, *, immutable_config=False):
    try:
        yield
    except (ValueError, OSError) as error:
        raise CheckoutRefusal(f'Correct the folder copy of {name}. {error}',
                              immutable_config=immutable_config) from error


def _digest_file(path, verified=None):
    path = plain(path, _verified=verified)
    require(path.is_file() and path.stat().st_size <= MAX_FILE, f'Invalid source file: {path}')
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def digest(path):
    return _digest_file(path)


_DEFAULT_DIGEST = digest


def require_compilable_python(root, changes):
    """Refuse an update whose added or changed server modules (src/agent_rocko/**.py) hold a NUL byte, do not decode
    in their declared encoding (UTF-8 unless a BOM or coding line says otherwise) or do not compile, so a half-saved
    file never installs and leaves the server unable to import (F16). Engine trees run on their own interpreters and
    are not checked. Each file is bound to its planned hash; nothing is executed and no bytecode is written."""
    problems = []
    for row in changes:
        name = row['path']
        if row['after'] is None or not (name.startswith('src/agent_rocko/') and name.endswith('.py')):
            continue
        path = plain(root / relative(name))
        require(path.is_file() and path.stat().st_size <= MAX_FILE, f'Invalid source file: {name}')
        data = path.read_bytes()
        require(hashlib.sha256(data).hexdigest() == row['after'], f'Source changed during preparation: {name}')
        line = message = None
        encoding = 'utf-8'
        try:
            if b'\0' in data:
                line, message = data.count(b'\n', 0, data.index(b'\0')) + 1, 'contains a NUL byte'
            else:
                # The importer's own reading: BOM and coding line, UTF-8 otherwise.
                try:
                    encoding = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
                except SyntaxError as error:
                    # Undecodable first lines with no coding line: the UTF-8 decode below names the line.
                    if not str(error).startswith('invalid or missing encoding declaration'):
                        raise
                data.decode(encoding)
                with warnings.catch_warnings():
                    # Warnings are not refusals, and a warnings-as-errors setting must not make them one.
                    warnings.simplefilter('ignore')
                    # Bytes, as the importer compiles them: the BOM and a coding line are honoured.
                    compile(data, name, 'exec', dont_inherit=True)
        except UnicodeDecodeError as error:
            line = data.count(b'\n', 0, error.start) + 1
            message = 'not valid UTF-8' if encoding.startswith('utf-8') else f'not valid {encoding}'
        except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
            line = getattr(error, 'lineno', None)
            message = getattr(error, 'msg', None) or str(error) or type(error).__name__
        if message is not None:
            problems.append(f'{name} line {line or "?"}: {" ".join(str(message).split())[:120]}')
    if problems:
        raise CheckoutRefusal('Python source does not compile: ' + '; '.join(problems[:5])
            + (f'; and {len(problems) - 5} more' if len(problems) > 5 else '') + '. Installed files are unchanged.')


def atomic(path, data):
    started = time.monotonic()
    path = plain(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = (stat.S_IMODE(path.stat().st_mode) & ~0o022) if path.exists() else 0o644
    fd, temporary = tempfile.mkstemp(prefix='.source-update-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        if os.name == 'posix':
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        Path(temporary).unlink(missing_ok=True)
        startup_trace('durable_write', started, member=path.name, bytes=len(data))


def remove(path):
    path = plain(path)
    if not path.exists():
        return
    path.unlink(missing_ok=True)
    if os.name == 'posix':
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode() + b'\n'


def read_json(path):
    plain(path)
    require(path.is_file() and path.stat().st_size <= 8 * 1024 * 1024, 'Invalid update metadata')
    return json.loads(path.read_bytes())


def inventory(root, directory, *, workers=None, engine_tree=False):
    started = time.monotonic()
    if workers is None:
        workers = min(8, max(2, getattr(os, 'process_cpu_count', os.cpu_count)() or 1))
    require(type(workers) is int and 1 <= workers <= 8, 'Invalid inventory worker count')
    root = plain(root)
    result = {}
    start = plain(root / directory)
    require(start.is_dir(), f'Missing source directory: {directory}')

    def paths():
        count = 0
        for folder, directories, files in os.walk(start, followlinks=False):
            directories.sort()
            for name in directories[:]:
                plain(Path(folder) / name)
                if name == '__pycache__' or (not engine_tree and (
                        name in ('target', 'build', '.git', '.pytest_cache') or name.endswith('.egg-info'))):
                    directories.remove(name)
            for name in sorted(files):
                if name.endswith(('.pyc', '.pyo')):
                    continue
                count += 1
                require(count <= MAX_FILES, 'Too many application files')
                yield Path(folder) / name

    def checked_digest(path):
        # digest checks every ancestor for links/reparse points immediately before
        # the bounded full-file hash; do not replace this with stat-only caching.
        return path.relative_to(root).as_posix(), digest(path)

    candidates = paths()
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while batch := tuple(islice(candidates, workers * 4)):
                for key, sha in pool.map(checked_digest, batch):
                    result[key] = sha
        return dict(sorted(result.items()))
    finally:
        startup_trace('inventory', started, directory=directory, files=len(result), workers=workers)


class Installation:
    def __init__(self, prefix=Path('/usr/local'), state=Path('/var/lib/agent-rocko'),
                 run=Path('/run/agent-rocko'), marker=Path('/etc/agent-rocko-build-id')):
        self.prefix, self.state, self.run, self.marker = map(plain, (prefix, state, run, marker))
        self.source = self.prefix / 'share/agent-rocko/source'
        records = list((self.prefix / 'lib').glob('python*/site-packages/agent_rocko-*.dist-info/RECORD'))
        require(len(records) == 1, 'Installed application RECORD is ambiguous or missing')
        self.record = plain(records[0])
        self.site = self.record.parent.parent
        self.control = self.state / 'application-updates'
        self.pending = self.control / 'pending.json'

    def build_id(self):
        plain(self.marker)
        require(self.marker.stat().st_size <= 257, 'Invalid installed build marker')
        value = self.marker.read_text('ascii').strip()
        require(re.fullmatch(r'build-[0-9a-f]{64}', value), 'Invalid installed build identity')
        return value

    def engine_metadata(self):
        path = plain(self.prefix / 'share/agent-rocko/rootfs-component-build-request.json')
        if not path.exists():
            return None
        document = read_json(path)
        component = document.get('component_request', {})
        roots = engine_source_roots(component)
        if not roots:
            return None
        digests = {owner: _tree_digest(self.source / row['source']) for owner, row in roots.items()}
        observed = [{**row, 'sha256': digests[row['entry_id']]} if row['entry_id'] in roots else row
                    for row in component['dependency_identities']]
        active = self.control / 'active.json'
        receipt = read_json(active) if active.exists() else None
        verified_engine_source_base_identities(component, observed, receipt,
            installed_build_id=self.build_id(), immutable_request_file_sha256=digest(path),
            record_sha256=digest(self.record))
        return {'component': component, 'roots': roots, 'digests': digests,
                'immutable_request_file_sha256': digest(path)}

    def engine_roots(self):
        path = plain(self.prefix / 'share/agent-rocko/rootfs-component-build-request.json')
        require(path.is_file(), 'Engine source updates need an image-owned source identity')
        return engine_source_roots(read_json(path)['component_request'])

    def projected_engine_digests(self, metadata, changes, payload):
        result = {}
        for owner, root in metadata['roots'].items():
            source = root['source']
            rows = {name[len(source) + 1:]: {'path': name[len(source) + 1:],
                'size_bytes': plain(self.source / name).stat().st_size, 'sha256': sha}
                for name, sha in inventory(self.source, source, engine_tree=True).items()}
            for row in changes:
                if not row['path'].startswith(source + '/'):
                    continue
                engine_source_path_owner(row['path'], metadata['roots'])
                name = row['path'][len(source) + 1:]
                if row['after'] is None:
                    rows.pop(name)
                else:
                    path = plain(payload / row['path'])
                    require(digest(path) == row['after'], 'Engine payload changed')
                    rows[name] = {'path': name, 'size_bytes': path.stat().st_size, 'sha256': row['after']}
            # Include retained empty directories in the traversal entry limit.
            directories = set()
            for folder, children, _files in os.walk(self.source / source, followlinks=False):
                children[:] = [name for name in children if name != '__pycache__']
                for name in children:
                    directories.add(plain(Path(folder) / name).relative_to(self.source / source).as_posix())
            for name in rows:
                parts = name.split('/')
                directories.update('/'.join(parts[:index]) for index in range(1, len(parts)))
            require(len(rows) + len(directories) <= MAX_TREE_ENTRIES, 'Engine tree exceeds entry bound')
            result[owner] = source_tree_records_digest(list(rows.values()))
        return result

    def engine_startup_verifier(self, changes, payload):
        name = 'src/agent_rocko/mixed_rootfs_runtime.py'
        changed = next((row for row in changes if row['path'] == name), None)
        require(changed is None or changed['after'] is not None, 'Engine startup verifier cannot be removed')
        path = plain((payload if changed else self.source) / name)
        require(path.is_file() and re.search(rb'(?m)^BUNDLED_SOURCE_RECEIPT_SCHEMA = 1\r?$', path.read_bytes()),
                'Engine changes require receipt-aware startup code in the same source bundle')
        return digest(path)

    def source_receipt(self, plan, expected, record_sha256):
        value = {'schema': 1, 'source_revision': expected, 'base_build_id': plan['base_build_id'],
            'record_sha256': record_sha256, 'changed_files': len(plan['changes']),
            'dependency_install_performed': False, 'rootfs_export_performed': False,
            'catalog_additions': (plan.get('catalog_overlay') or {}).get('receipt', {}).get('added_component_ids', [])[:32],
            'retained_difference_count': len(plan.get('retained_differences', []))}
        value['runtime_replacement_requires_live_backup'] = True
        if plan.get('engine_source_context'):
            value['immutable_request_file_sha256'] = plan['engine_source_context']['immutable_request_file_sha256']
            value['bundled_source_overrides'] = plan['bundled_source_overrides']
        require(len(encoded(value)) <= 8192, 'Active source receipt exceeds startup bound')
        return value

    def stop(self):
        """Ask only this installed supervisor to finish its normal cleanup."""
        path = plain(self.run / 'supervisor.pid')
        if not path.exists():
            return {'stopped': True}
        require(path.stat().st_size <= 32, 'Invalid supervisor identity')
        text = path.read_text('ascii').strip()
        require(text.isdecimal() and int(text) > 1, 'Invalid supervisor process')
        process = Path('/proc') / text
        if process.exists():
            command = (process / 'cmdline').read_bytes().split(b'\0')
            expected = str(self.source / 'packaging/linux/run_service.py').encode()
            require(expected in command and b'serve' in command, 'Supervisor process identity changed')
            os.kill(int(text), signal.SIGTERM)
            deadline = time.monotonic() + 30
            while process.exists() and time.monotonic() < deadline:
                time.sleep(.1)
            require(not process.exists(), 'Supervisor cleanup did not finish; update not started')
        # The old process is gone. This does not authorize a running supervisor;
        # stopped() still acquires the exclusive process lock before mutation.
        remove(path)
        with self.stopped():
            return {'stopped': True}

    @contextmanager
    def stopped(self):
        import fcntl
        self.run.mkdir(parents=True, exist_ok=True)
        with plain(self.run / 'supervisor.lock').open('a+b') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise ValueError('Stop AR before updating application source') from error
            require(not (self.run / 'supervisor.pid').exists(),
                    'AR supervisor state remains; complete normal shutdown first')
            yield

    def targets(self, name):
        relative(name)
        if name.startswith('engines/'):
            try:
                engine_source_path_owner(name, self.engine_roots())
            except ValueError as error:
                raise ValueError(f'{error}: {name}') from error
            return (plain(self.source / name),)
        if name.startswith('src/'):
            tail = name[4:]
            if '/' not in tail or not (self.source / 'src' / tail.split('/')[0] / '__init__.py').is_file():
                raise CheckoutRefusal(f'{name} adds a top-level package and needs a new image')
            target = self.site / tail
        elif name.startswith('contracts/'):
            target = self.prefix / 'agent_rocko_contracts' / name[len('contracts/'):]
        elif name.startswith('config/product/') and name in {"config/product/" + n for n in EDITABLE_CONFIG | CATALOG_CONFIG}:
            target = self.prefix / 'agent_rocko_config' / name[len('config/'):]
        else:
            raise ValueError(f'Not an application source path: {name}')
        return plain(self.source / name), plain(target)

    def records(self):
        started = time.monotonic()
        require(self.record.stat().st_size <= 4 * 1024 * 1024, 'Package RECORD exceeds bound')
        rows = list(csv.reader(io.StringIO(self.record.read_text('utf-8')), strict=True))
        require(len(rows) <= MAX_FILES and all(len(row) == 3 for row in rows), 'Invalid package RECORD')
        owned = {}
        # One call's ancestor checks: each directory once, every listed path itself on every row.
        verified = set()
        for row in rows:
            name = row[0]
            require(name and not PurePosixPath(name).is_absolute() and '\\' not in name,
                    'Invalid package RECORD path')
            path = plain(self.site / name, _verified=verified)
            require(path.is_relative_to(self.prefix) and path not in owned, 'Invalid package ownership')
            owned[path] = row
        require(self.record in owned, 'Package RECORD lacks self-entry')
        startup_trace('package_record', started, files=len(owned))
        return owned

    @contextmanager
    def component_lock(self):
        path = plain(self.state / 'components/installed-state.lock')
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a+b') as stream:
            if os.name == 'posix':
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX)
            else:
                import msvcrt
                if not path.stat().st_size:
                    stream.write(b'\0')
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == 'posix':
                    fcntl.flock(stream, fcntl.LOCK_UN)
                else:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)

    def protected_runtime_entries(self, state, runtime_root):
        installed_trees = plain(runtime_root / 'components')
        protected = {p.name for p in installed_trees.iterdir()} if installed_trees.exists() else set()
        for folder, pattern in ((state / 'components/transactions', 'tx-*.json'),
                                (state / 'components/release-journals', 'release-*.json'),
                                (runtime_root / '.component-releases', '*.json')):
            paths = list(islice(plain(folder).glob(pattern), 257))
            require(len(paths) <= 256, 'Component journal count exceeds its safety limit')
            for path in paths:
                journal = read_json(path)
                if journal['phase'] in {'completed', 'rolled_back'}:
                    continue
                if pattern == 'tx-*.json':
                    protected.update(step['id'] for step in journal['steps'] if step['category'] == 'component')
                else:
                    protected.add(journal['component_id'])
        return protected

    def protected_release_scopes(self):
        # The embedded root helper reads OptionalReleaseScopes' durable inputs
        # without importing installed code or opening its store for writing.
        root = plain(self.state / 'component-updates/releases')
        if not root.exists():
            return set()
        import sqlite3
        selected = set()
        database = plain(root / 'selections.sqlite3')
        if database.exists():
            from contextlib import closing
            with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
                for key, schema, version, raw, sha in db.execute(
                        "SELECT document_id, document_schema, document_schema_version, current_json, current_sha256 "
                        "FROM job_documents WHERE deleted=0 AND document_id LIKE 'selected-%'"):
                    require(schema == 'components.selected-release' and version == 1
                            and len(raw) <= 8192 and hashlib.sha256(raw).hexdigest() == sha, 'Invalid selected release document')
                    row = json.loads(raw)
                    require(set(row) == {'scope_id','component_id','selected_at_ns'}
                            and type(row['selected_at_ns']) is int and key == 'selected-' + row['component_id'], 'Selected component identity differs')
                    if row['scope_id'] is not None:
                        require(re.fullmatch('[0-9a-f]{64}', row['scope_id']), 'Invalid selected scope')
                        prepared = read_json(plain(root / row['scope_id'] / 'prepared.json'))
                        require(overlay_fingerprint(prepared) == row['scope_id']
                                and prepared['component_id'] == row['component_id'], 'Selected release differs')
                        selected.add(row['component_id'])
        for scope in root.iterdir():
            if not re.fullmatch('[0-9a-f]{64}', scope.name):
                continue
            state = plain(scope / 'state')
            path = plain(state / 'components/installed-state.json')
            if path.exists():
                selected.update(self.protected_state_entries(read_json(path)))
            selected.update(self.protected_runtime_entries(state, scope / 'runtime'))
        return selected

    @staticmethod
    def protected_state_entries(state):
        return {key for key, entry in state['components'].items() if entry['status'] != 'absent'
                and not (entry['status'] == 'failed' and entry['installed_version'] is None
                         and entry['installed_ref'] is None)}

    @staticmethod
    def validate_catalog_documents(catalog, presets, packs):
        # Validate data with the installed product, never import candidate code
        # into the privileged updater. The child needs no access to state.
        import subprocess
        program = """
import json, sys
from agent_rocko.optional_components import validate_optional_component_catalog
from agent_rocko.inference_fleet_presets import validate_inference_fleet_preset_catalog
from agent_rocko.component_packs import validate_component_pack_lock
catalog, presets, packs = json.load(sys.stdin)
try:
    validate_optional_component_catalog(catalog)
    validate_inference_fleet_preset_catalog(presets, optional_component_catalog=catalog)
    entries = {r['id']: r for key in ('components','shared_dependency_groups') for r in catalog[key]}
    seen = {}
    for pack in packs:
        lock = validate_component_pack_lock(pack)
        key = lock['entry_id']
        if key not in entries or seen.setdefault(key, lock) != lock:
            raise ValueError('Conflicting or unknown pack entry ' + key)
        if any(lock[field] != entries[key]['target'][field] for field in ('version', 'ref')):
            raise ValueError('Pack target differs from catalog entry ' + key)
except (ValueError, TypeError, KeyError, RuntimeError) as error:
    print(str(error)[:512])
    sys.exit(2)
print('catalog validated')
"""
        isolated = os.name == 'posix'
        credentials = dict(user=65534, group=65534, extra_groups=[]) if isolated and os.geteuid() == 0 else {}
        result = subprocess.run([sys.executable, *(['-I'] if isolated else []), '-B', '-c', program],
            input=encoded([catalog, presets, packs]), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd='/' if isolated else None, timeout=60, check=False, **credentials)
        require(result.returncode == 2 or (result.returncode == 0 and result.stdout.strip() == b'catalog validated'),
                'Installed catalog validators could not run')
        if result.returncode == 2:
            reason = result.stdout.decode('utf-8', 'replace').strip()[:512]
            raise CheckoutRefusal('Correct the optional catalog, fleet presets or pack definitions. ' + reason)

    def catalog_adoption(self, candidate, *, source_revision, partial=False, removed=()):
        def proposed(name):
            path = candidate / name
            if partial and not path.exists():
                return read_json(self.source / name)
            with folder_input(name, immutable_config=True):
                return read_json(path)
        catalog_name = 'config/product/optional-components.json'
        before = read_json(self.source / catalog_name)
        after = proposed(catalog_name)
        request_path = plain(self.source.parent / 'rootfs-component-build-request.json')
        if not request_path.exists():
            raise CheckoutRefusal('Changing optional-components.json needs a new image with an immutable catalog identity.',
                                  immutable_config=True)
        request = read_json(request_path)['component_request']
        overlay_path = self.state / 'components/catalog-overlay.json'
        previous = read_json(overlay_path) if overlay_path.exists() else None
        preset_name = 'config/product/inference-fleet-presets.json'
        presets_before, presets_after = read_json(self.source / preset_name), proposed(preset_name)
        packs = [read_json(path) for path in (self.source / 'config/product/component-packs').glob('*.json')]
        assets = Path('src/agent_rocko/creator_data/component-packs')
        paths = {path.name: path for path in (self.source / assets).glob('*.json')
                 if (assets / path.name).as_posix() not in removed} if partial else {}
        paths.update({path.name: path for path in (candidate / assets).glob('*.json')})
        with folder_input('component-packs'):
            packs.extend(read_json(path) for path in paths.values())
        self.validate_catalog_documents(after, presets_after, packs)
        old = {r['preset_id']: r for r in presets_before['presets']}
        new = {r['preset_id']: r for r in presets_after['presets']}
        if not (len(new) == len(presets_after['presets']) and all(new.get(k) == v for k,v in old.items())
            and [r for r in presets_after['presets'] if r['preset_id'] in old] == presets_before['presets']
            and {k:v for k,v in presets_before.items() if k != 'presets'} ==
                {k:v for k,v in presets_after.items() if k != 'presets'}):
            raise CheckoutRefusal('Changes to existing catalog presets need a new image.', immutable_config=True)
        state_path = self.state / 'components/installed-state.json'
        state = read_json(state_path) if plain(state_path).exists() else {
            'schema_version': '1.0.0', 'product_id': 'agent-rocko', 'revision': 0,
            'components': {}, 'shared_dependency_groups': {}, 'catalog_fingerprint': overlay_fingerprint(before)}
        if previous is not None and incorporated_overlay(before, request, previous):
            previous = None  # Already the immutable base. Do not inherit the old base's overlay.
        if previous is not None:
            catalog_overlay_base(before, request, previous)
        else:
            require(overlay_fingerprint(before) == request['catalog_fingerprint'], 'Installed catalog fingerprint differs')
        require(state['catalog_fingerprint'] == overlay_fingerprint(before), 'Component state catalog changed')
        for collection in ('components', 'shared_dependency_groups'):
            ids = {r['id'] for r in before[collection]}
            require(set(state[collection]) <= ids, 'Unknown installed catalog entry')
        rows = {row['id']: row for row in before['components']}
        protected = self.protected_state_entries(state)
        protected.update(key for key, row in rows.items() if row['install_method'] == 'built_in' or row['default_installed'])
        for key in ('selected_component_ids', 'resolved_component_ids', 'rootfs_component_ids'):
            protected.update(request.get(key, []))
        for folder in ('cli.codex-sdk', 'cli.codex', 'cli.grok', 'cli.claude'):
            component = folder.removesuffix('-sdk')
            if component not in rows:
                continue
            runtime = self.state / 'component-updates/runtimes' / folder
            active = plain(runtime / 'active.json')
            status = plain(runtime / 'status.json')
            if active.exists():
                require(isinstance(read_json(active)['current'], dict), 'Invalid CLI runtime receipt')
                protected.add(component)
            if status.exists() and read_json(status)['phase'] in {'checking','downloading','verifying','activating'}:
                protected.add(component)
        runtime_root = plain(Path(os.environ.get('AR_COMPONENT_ROOT') or self.state / 'components/runtime'))
        protected.update(self.protected_runtime_entries(self.state, runtime_root) & rows.keys())
        protected.update(self.protected_release_scopes() & rows.keys())
        pending = list(protected)
        while pending:
            for dependency in rows[pending.pop()].get('depends_on', []):
                if dependency not in protected:
                    protected.add(dependency)
                    pending.append(dependency)
        changed = {row['id'] for row in after['components'] if row['id'] in rows and row != rows[row['id']]}
        if changed & protected:
            raise CheckoutRefusal('Catalog change to ' + ', '.join(sorted(changed & protected))
                + ' affects an installed component or an operation in progress and needs a new image.')
        try:
            receipt = additive_overlay_receipt(before, after, request, previous=previous,
                added_preset_ids=set(new)-set(old), editable_ids=changed, source_revision=source_revision)
        except ValueError as error:
            raise CheckoutRefusal(f'optional-components.json needs a new image. {error}') from error
        from datetime import datetime, timezone
        updated = {**state, 'catalog_fingerprint': overlay_fingerprint(after),
            'revision': state['revision'] + 1, 'updated_at': datetime.now(timezone.utc).isoformat()}
        return {'receipt': receipt, 'state_after': updated,
            'before': [self.backup_description(state_path, state=True), self.backup_description(overlay_path, state=True)]}

    def retained_differences(self, candidate, delivered):
        started = time.monotonic()
        rows = []
        def paths():
            count = 0
            for folder, directories, files in os.walk(candidate / 'config/product', followlinks=False):
                directories.sort()
                for name in directories:
                    plain(Path(folder) / name)
                for name in sorted(files):
                    count += 1
                    require(count <= MAX_FILES, 'Too many configuration files')
                    yield Path(folder) / name

        def compare(path):
            path = plain(path)
            key = path.relative_to(candidate).as_posix()
            if key in delivered:
                return None
            old = plain(self.source / key)
            if not old.exists() or path.stat().st_size != old.stat().st_size:
                return {'path': key, 'reason': 'retained installed configuration; requires its own qualified delivery'}
            if path.stat().st_size > MAX_FILE:
                return {'path': key, 'reason': 'not compared: optional payload larger than 16 MiB; installed copy retained'}
            if digest(path) != digest(old):
                return {'path': key, 'reason': 'retained installed configuration; requires its own qualified delivery'}
            return None

        workers = min(8, max(2, getattr(os, 'process_cpu_count', os.cpu_count)() or 1))
        candidates = paths()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while batch := tuple(islice(candidates, workers * 4)):
                rows.extend(row for row in pool.map(compare, batch) if row is not None)
        rows.sort(key=lambda row: row['path'])
        startup_trace('retained_configuration', started, differences=len(rows))
        return rows

    def _checkout_baseline(self, observation, installed, current, identity):
        require(isinstance(observation, dict), "Invalid startup checkout observation")
        previous = observation.get("checkout_files")
        if previous is not None:
            previous = checkout_file_map(previous)
            build = observation.get("checkout_build_id")
            require(isinstance(build, str) and re.fullmatch("build-[0-9a-f]{64}", build),
                    "Invalid checkout baseline runtime")
            if build == self.build_id():
                return previous
            conflicts = [{"path": name, "installed_sha256": installed.get(name), "checkout_sha256": current.get(name),
                          "reason": "runtime changed while checkout and installed source differ"}
                         for name in sorted(installed.keys() | current.keys())
                         if installed.get(name) != current.get(name)]
            if conflicts:
                raise CheckoutConflict(conflicts)
            return current
        # An unchanged observed checkout is a sound first baseline, even when
        # a separately approved source update has changed the serving package.
        if observation.get("source_sha256") == identity:
            return current
        active_path = self.control / "active.json"
        active = read_json(active_path) if active_path.exists() else None
        if (active is not None and installed != current
                and (active.get("base_build_id") != self.build_id()
                     or active.get("source_revision") != observation.get("manifest_sha256"))):
            raise CheckoutConflict([{"path": name, "installed_sha256": installed.get(name), "checkout_sha256": current.get(name),
                "reason": "legacy checkout baseline is ambiguous; installed source retained"}
                for name in sorted(installed.keys() | current.keys())
                if installed.get(name) != current.get(name)])
        return None  # Fresh/known startup baseline: preserve legacy forward sync.

    def plan(self, candidate, *, local_checkout=False, allow_empty=False, checkout_observation=None):
        candidate = plain(candidate)
        require(not self.pending.exists(), 'Interrupted source update requires recovery')
        immutable = {}

        def seal_build_inputs():
            # These inputs retain the existing dependency/bootstrap contract.
            for name in ('pyproject.toml', 'config/product/optional-components.json',
                         'config/product/shared-python-graph.json'):
                observed = digest(self.source / name)
                compatible = local_checkout
                if local_checkout and name == 'pyproject.toml':
                    # Source assets are installed directly, without rebuilding the
                    # wheel. All dependency, Python and other build settings must
                    # still match; a source restart never installs libraries.
                    installed_inputs = pyproject_build_inputs(self.source / name)
                    with folder_input(name, immutable_config=True):
                        compatible = installed_inputs == pyproject_build_inputs(candidate / name)
                elif local_checkout and name == 'config/product/shared-python-graph.json':
                    with folder_input(name, immutable_config=True):
                        compatible = digest(candidate / name) == observed
                if not compatible and digest(candidate / name) != observed:
                    raise CheckoutRefusal(f'Dependency/build input changed: {name}; use a runtime build (new image)',
                                          immutable_config=True)
                immutable[name] = observed

        catalog_update = None
        def catalog_differs(name):
            path = 'config/product/' + name
            if not (self.source / path).exists() and not (candidate / path).exists():
                return False
            installed = digest(self.source / path)
            with folder_input(path, immutable_config=True):
                return digest(candidate / path) != installed

        if local_checkout:
            # Policy refusals are decided from a few small files before any
            # tree is hashed, so a refused restart costs milliseconds.
            seal_build_inputs()
            if any(catalog_differs(name) for name in CATALOG_CONFIG):
                with self.component_lock():
                    catalog_update = self.catalog_adoption(candidate, source_revision='0'*64)

        def seal_host_inputs():
            # Native, bootstrap and packaging inputs: hashed once, sealed in the
            # plan and re-checked by preflight. A startup sync never applies them,
            # so it seals them only when it has changes to apply.
            omitted = set()
            for directory in ('packaging/linux', 'packaging/windows', 'native'):
                old = inventory(self.source, directory)
                # Normal developer startup syncs application files only. Compiled
                # host/bootstrap and optional-engine inputs remain installed, sealed
                # and unchanged. Reviewed candidate preparation remains strict.
                new = old if local_checkout else inventory(candidate, directory)
                # Production self-build seals the guardian sources but deliberately
                # does not copy the Windows host. An absent whole host subtree means
                # "retain installed", never "delete/update native". If provided,
                # every host source must still match. Seal retained hashes too so a
                # host change between prepare and apply continues to be refused.
                if directory == 'native':
                    for skipped_native in ('native/windows_host', 'native/bootstrap'):
                        if not plain(candidate / skipped_native).exists():
                            omitted.update(name for name in old if name.startswith(skipped_native + '/'))
                require({k: v for k, v in old.items() if k not in omitted} == new,
                        f'{directory} changed; use its runtime/component build path')
                # The inventory digests are the sealed values; preflight re-checks
                # them before apply. Hashing these trees a second time adds nothing.
                immutable.update(old)
        if not local_checkout:
            seal_host_inputs()
            seal_build_inputs()
        before, after = {}, {}
        for directory in ('src', 'contracts'):
            before.update(inventory(self.source, directory))
            with folder_input(directory):
                after.update(inventory(candidate, directory))
        engines = self.engine_metadata()
        if engines:
            for row in engines['roots'].values():
                root = row['source']
                old = inventory(self.source, root, engine_tree=True)
                if (candidate / root).is_dir():
                    with folder_input(root):
                        _tree_digest(candidate / root)
                        new = inventory(candidate, root, engine_tree=True)
                else:
                    new = old
                before.update(old)
                after.update(new)
        for name in EDITABLE_CONFIG | (CATALOG_CONFIG if catalog_update else set()):
            key = 'config/product/' + name
            if (self.source / key).exists() or (candidate / key).exists():
                before[key] = digest(self.source / key)
                with folder_input(key):
                    after[key] = digest(candidate / key)
        owned = self.records()
        identity = hashlib.sha256(encoded({'build': self.build_id(), 'files': after})).hexdigest()
        current_checkout = checkout_file_map({name: sha for name, sha in after.items()
            if name.startswith(("src/", "contracts/", "engines/"))
            or name in {"config/product/" + item for item in EDITABLE_CONFIG}})
        installed_checkout = {name: sha for name, sha in before.items()
            if name.startswith(("src/", "contracts/", "engines/"))
            or name in {"config/product/" + item for item in EDITABLE_CONFIG}}
        baseline = (self._checkout_baseline(checkout_observation, installed_checkout, current_checkout, identity)
                    if local_checkout and checkout_observation is not None else None)
        changes, retained_source, conflicts, size = [], [], [], 0
        for name in sorted(before.keys() | after.keys()):
            if before.get(name) == after.get(name):
                continue
            if baseline is not None and (name.startswith(("src/", "contracts/", "engines/"))
                    or name in {"config/product/" + item for item in EDITABLE_CONFIG}):
                row = {'path': name, 'installed_sha256': before.get(name),
                       'checkout_sha256': after.get(name)}
                if after.get(name) == baseline.get(name):
                    # No operator delta: keep the verified installed side,
                    # including separately applied additions and deletions.
                    for path in self.targets(name):
                        require(not path.exists() if before.get(name) is None else digest(path) == before[name],
                                'Retained source/package disagree: ' + name)
                    row['reason'] = 'retained installed source; checkout unchanged since its last accepted baseline'
                    retained_source.append(row)
                    continue
                if before.get(name) != baseline.get(name):
                    row['reason'] = 'operator and installed source both changed since the accepted checkout baseline'
                    conflicts.append(row)
                    continue
            target = self.targets(name)[-1]
            if name.startswith('engines/'):
                require(target not in owned, 'Package-owned engines need their component updater')
                require(digest(target) == before[name] if name in before else not target.exists(),
                        'Installed engine source changed')
            elif name in before:
                recorded = 'sha256=' + base64.urlsafe_b64encode(bytes.fromhex(before[name])).decode().rstrip('=')
                require(target in owned and owned[target][1] == recorded and digest(target) == before[name],
                        f'Installed source/package disagree: {name}')
            else:
                require(not target.exists() and target not in owned, f'Unowned target already exists: {name}')
            if name in after:
                size += (candidate / name).stat().st_size
                require(size <= MAX_TOTAL, 'Source update exceeds byte bound')
            changes.append({'path': name, 'before': before.get(name), 'after': after.get(name)})
        if conflicts:
            raise CheckoutConflict(conflicts)
        require_compilable_python(candidate, changes)
        require(changes or allow_empty, 'No application source changes')
        if local_checkout and changes:
            seal_host_inputs()
        rollback_before = []
        for row in changes:
            rollback_before.extend(self.backup_description(path) for path in self.targets(row['path']))
        if catalog_update:
            rollback_before.extend(catalog_update['before'])
        rollback_before.extend((self.backup_description(self.record),
                                self.backup_description(self.control / 'active.json', state=True)))
        result = {'schema': 1, 'base_build_id': self.build_id(), 'record_before': digest(self.record),
                  'dependencies': immutable, 'changes': changes, 'payload_bytes': size,
                  'rollback_before': rollback_before}
        if engines:
            engine_changes = [row for row in changes if row['path'].startswith('engines/')]
            projected = self.projected_engine_digests(engines, changes, candidate)
            result['engine_source_context'] = {
                'immutable_request_file_sha256': engines['immutable_request_file_sha256'],
                'before_digests': engines['digests'], 'after_digests': projected}
            result['bundled_source_overrides'] = engine_source_overrides(engines['component'], projected)
            if engine_changes or result['bundled_source_overrides']:
                result['engine_source_context']['startup_verifier_sha256'] = self.engine_startup_verifier(changes, candidate)
        if local_checkout:
            result['local_source_sha256'] = identity
            result['checkout_files'] = current_checkout
            result['checkout_build_id'] = self.build_id()
            result['retained_differences'] = self.retained_differences(candidate, set(after)) + retained_source
        if catalog_update:
            catalog_update['receipt']['source_revision'] = result['local_source_sha256']
            result['catalog_overlay'] = catalog_update
        return result

    def prepare(self, candidate, destination, *, plan=None):
        candidate, destination = plain(candidate), plain(destination)
        plan = self.plan(candidate) if plan is None else plan
        manifest = encoded(plan)
        require(len(manifest) <= 8 * 1024 * 1024, 'Source update manifest exceeds the bounded JSON metadata size')
        require(not destination.exists(), 'Source update destination must be new')
        destination.mkdir(parents=True)
        for row in plan['changes']:
            if row['after'] is not None:
                data = (candidate / row['path']).read_bytes()
                require(hashlib.sha256(data).hexdigest() == row['after'], 'Source changed during preparation')
                atomic(destination / 'files' / row['path'], data)
        atomic(destination / 'manifest.json', manifest)
        return hashlib.sha256(manifest).hexdigest()

    @staticmethod
    def _startup_outcome(prior, request_root):
        request = prior.get('request')
        if request is None:
            return None
        request_id = prior.get('request_id', '')
        require(re.fullmatch(r'startup-[0-9a-f]{64}-[0-9]+', request_id), 'Invalid startup request')
        require(isinstance(request, str) and len(request.encode()) <= 4096, 'Invalid startup request body')
        result = plain(request_root / 'results' / (request_id + '.guard'))
        if not result.exists():
            return None
        require(result.stat().st_size <= 4096, 'Startup outcome exceeds bound')
        data = result.read_bytes()
        require(data in (request.encode() + b'status\tcompleted\n',
                         request.encode() + b'status\trolled_back\n'),
                'Startup update outcome does not match its request')
        return 'completed' if data.endswith(b'status\tcompleted\n') else 'rolled_back'

    @staticmethod
    def _save_checkout(path, value):
        data = encoded(value)
        require(len(data) <= 8 * 1024 * 1024, 'Checkout observation exceeds the bounded JSON state size')
        atomic(path, data)

    def _export_retained_source(self, request_root, rows):
        # One fixed diagnostic export, never an update input or source authority.
        # Stored ZIP avoids compression CPU and permits exact Windows-side merges.
        target = request_root / 'retained-installed-source.zip'
        files, deleted, omitted, cost = {}, [], 0, 1024
        body = io.BytesIO()
        with zipfile.ZipFile(body, 'w', compression=zipfile.ZIP_STORED) as archive:
            for row in rows:
                if 'installed_sha256' not in row:
                    continue  # Separately delivered configuration is not copied.
                name = relative(row['path'])
                require(name.startswith(('src/', 'contracts/', 'engines/')) or name in
                        {'config/product/' + item for item in EDITABLE_CONFIG},
                        'Invalid diagnostic source path')
                sha = row['installed_sha256']
                raw = b''
                if sha is not None:
                    require(isinstance(sha, str) and re.fullmatch('[0-9a-f]{64}', sha),
                            'Invalid diagnostic source digest')
                    source = plain(self.source / name)
                    require(source.is_file() and source.stat().st_size <= MAX_FILE, 'Invalid diagnostic source file')
                    if source.stat().st_size + cost > 8 * 1024 * 1024:
                        omitted += 1
                        continue
                    with source.open('rb') as stream:
                        raw = stream.read(MAX_FILE + 1)
                    require(len(raw) <= MAX_FILE and hashlib.sha256(raw).hexdigest() == sha,
                            'Diagnostic source changed while reading')
                # Account conservatively for ZIP headers, names and JSON manifest.
                size = len(raw) + 3 * len(name.encode('utf-8')) + 256
                if cost + size > 8 * 1024 * 1024:
                    omitted += 1
                    continue
                cost += size
                if sha is None:
                    deleted.append(name)
                else:
                    info = zipfile.ZipInfo(name, date_time=(2020,1,1,0,0,0))
                    info.external_attr = 0o100444 << 16
                    archive.writestr(info, raw)
                    files[name] = sha
            manifest = {'schema': 1, 'files': files, 'deleted_paths': deleted, 'omitted_source_files': omitted}
            archive.writestr(zipfile.ZipInfo('RETAINED-SOURCE.json',date_time=(2020,1,1,0,0,0)), encoded(manifest))
        if not files and not deleted:
            remove(target)  # Exact owned diagnostic filename; no recursive cleanup.
            return {'copied_source_files': 0, 'deleted_source_paths': 0, 'omitted_source_files': omitted}
        data = body.getvalue()
        require(len(data) <= 8 * 1024 * 1024, 'Diagnostic archive exceeds its byte bound')
        atomic(target, data)
        return {'installed_copy_archive': target.name, 'copied_source_files': len(files),
                'deleted_source_paths': len(deleted), 'omitted_source_files': omitted}

    def _save_retained_checkout(self, request_root, rows, *, conflict=False):
        # The guardian and UI both read this summary with a 64 KiB ceiling.
        # Keep the complete host-observed details separately for exact merging.
        exported = self._export_retained_source(request_root, rows)
        self._save_checkout(request_root / 'retained-details.json', {'retained_differences': rows, **exported})
        compared = [row for row in rows if not row.get('reason', '').startswith('not compared:')]
        if not compared:
            # Legacy guardian sentinel: details still retain all unverified
            # payloads, but uncertainty alone must not become a drift warning.
            self._save_checkout(request_root / 'retained-differences.json', {'retained_differences': []})
            return
        summary = {'retained_differences': [], 'retained_total': len(compared), 'uncompared_total': len(rows)-len(compared), 'truncated': False,
                   'checkout_conflict': conflict, **exported}
        for row in compared[:128]:
            summary['retained_differences'].append(row)
            if len(encoded(summary)) > 60 * 1024:
                summary['retained_differences'].pop()
                break
        summary['truncated'] = len(summary['retained_differences']) != len(compared)
        self._save_checkout(request_root / 'retained-differences.json', summary)

    def verify_installed_checkout(self):
        require(not self.pending.exists(), 'Interrupted source update requires recovery')
        owned = self.records()
        # A policy refusal may precede the planner's ordinary destination
        # checks. Verify mirrors before letting launch verify the serving RECORD.
        contracts = self.prefix / 'agent_rocko_contracts'
        product = self.prefix / 'agent_rocko_config/product'
        mirrored = []
        for target, (_, recorded, _) in owned.items():
            if target.is_relative_to(contracts):
                name = Path('contracts') / target.relative_to(contracts)
            elif target.parent == product and target.name in EDITABLE_CONFIG | CATALOG_CONFIG:
                name = Path('config/product') / target.name
            elif target.is_relative_to(self.site):
                tail = target.relative_to(self.site)
                if '__pycache__' in tail.parts or not (self.source / 'src' / tail.parts[0]).is_dir():
                    continue
                name = Path('src') / tail
            else:
                continue
            mirrored.append((target, recorded, name))

        # Ancestor directories are checked once here, on this thread; the workers share
        # only the frozen result. Each hashed file is still lstat()-checked before opening.
        verified = set()
        for target, _, name in mirrored:
            for path in (self.source / name, target):
                parent = Path(os.path.abspath(path)).parent
                if parent not in verified:
                    plain(parent, _verified=verified)
        verified_dirs = frozenset(verified)
        fast = digest is _DEFAULT_DIGEST

        def hashed(path):
            return _digest_file(path, verified_dirs) if fast else digest(path)

        def check(row):
            target, recorded, name = row
            sha = hashed(self.source / name)
            expected = 'sha256=' + base64.urlsafe_b64encode(bytes.fromhex(sha)).decode().rstrip('=')
            require(recorded == expected and hashed(target) == sha, f'Installed source/package disagree: {name}')

        # Every mirror is still fully hashed on both sides, over a worker pool.
        workers = min(8, max(2, getattr(os, 'process_cpu_count', os.cpu_count)() or 1))
        rows = iter(mirrored)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            while batch := tuple(islice(rows, workers * 4)):
                for _ in pool.map(check, batch):
                    pass

    def _verify_active_receipt_for_refusal(self):
        """True only when the serving RECORD is exactly the one the active source receipt names.

        setup.sh -> installed_runtime then verifies every serving file against that RECORD before launch. Anything
        missing, unreadable or different answers False and the caller verifies the mirrors in full. A link or
        reparse point on either path is refused, never answered."""
        active_path = plain(self.control / 'active.json')
        record_path = plain(self.record)
        try:
            if not (active_path.is_file() and 1 <= active_path.stat().st_size <= 8192
                    and record_path.is_file() and 1 <= record_path.stat().st_size <= 4 * 1024 * 1024):
                return None
            active = read_json(active_path)
            if not (isinstance(active, dict) and active.get('schema') == 1
                    and active.get('base_build_id') == self.build_id()
                    and isinstance(active.get('source_revision'), str)
                    and re.fullmatch('[0-9a-f]{64}', active['source_revision'])
                    and isinstance(active.get('record_sha256'), str)
                    and re.fullmatch('[0-9a-f]{64}', active['record_sha256'])):
                return None
            observed = digest(record_path)
        except (ValueError, OSError, KeyError, TypeError):
            return None
        return observed if observed == active['record_sha256'] else None

    def record_refusal(self, control, error, *, switch_id=None):
        started = time.monotonic()
        require(not self.pending.exists(), 'Interrupted source update requires recovery')
        control_root = plain(control)
        early = (isinstance(error, CheckoutRefusal) and not isinstance(error, CheckoutConflict)
                 and switch_id is None
                 and not (control_root / 'pending.guard').exists() and not (control_root / 'active.guard').exists())
        # An early policy refusal installs nothing. When the serving RECORD is the
        # one the active receipt names, the guardian's ordinary setup.sh ->
        # installed_runtime verifier checks every serving file before launch, so
        # the mirrors are not hashed twice. Anything else compares them in full.
        verified_record = self._verify_active_receipt_for_refusal() if early else None
        if verified_record is not None:
            startup_trace('refusal_fast_verify', started, record_sha256=verified_record)
        else:
            self.verify_installed_checkout()
        # Preserve merge details exported by prepare_startup. Replace stale
        # diagnostics for other refusal kinds. The notice is an HTTP header.
        summary = (read_json(control / 'retained-differences.json')
                   if isinstance(error, CheckoutConflict) else {})
        summary.pop('startup_refusal_scope', None)
        if (getattr(error, 'immutable_config', False) and not isinstance(error, CheckoutConflict)
                and switch_id is None):
            # Decided by immutable build/catalog inputs alone: the guardian may keep
            # this refusal across src/ edits, keyed to those files.
            summary['startup_refusal_scope'] = 'immutable_config'
        reason = ('Merge the folder changes with installed source: ' +
                  ', '.join(row['path'] for row in error.differences[:8])
                  if isinstance(error, CheckoutConflict) else str(error))
        reason = reason.encode('ascii', 'backslashreplace').decode()
        reason = ''.join(c if ' ' <= c <= '~' else ' ' for c in reason)
        summary['startup_refusal'] = 'Running the installed version. ' + reason[:900]
        while len(encoded(summary)) > 65536 and summary.get('retained_differences'):
            summary['retained_differences'].pop()
            summary['truncated'] = True
        self._save_checkout(control / 'retained-differences.json', summary)
        return summary['startup_refusal']

    def prepare_startup(self, candidate, request_root, *, switch_id=None):
        """Trusted colocated operator checkout -> existing exact transaction.

        Persist the preparation before publishing pending.guard. After a power
        loss the same preparation is republished; a terminal rollback is never
        retried until the operator changes the source. No model-selected path.
        """
        candidate, request_root = plain(candidate), plain(request_root)
        require(not any((request_root / n).exists() for n in ('pending.guard', 'active.guard')),
                'Finish the pending application update first')
        observed_path = plain(request_root / 'startup.json')
        prior = read_json(observed_path) if observed_path.exists() else None
        require(not observed_path.exists() or isinstance(prior, dict), 'Invalid startup checkout state')
        # A previously completed startup may precede a newer checkout edit or a
        # later agent update. Commit that exact accepted baseline before diffing.
        if prior and 'checkout_files' in prior:
            checkout_file_map(prior['checkout_files'])
            require(re.fullmatch('build-[0-9a-f]{64}', prior['checkout_build_id']), 'Invalid checkout baseline runtime')
        if prior is not None and 'next_checkout_files' in prior and self._startup_outcome(prior, request_root) == 'completed':
            prior['checkout_files'] = checkout_file_map(prior.pop('next_checkout_files'))
            prior['checkout_build_id'] = prior.pop('next_checkout_build_id')
            if not switch_id:
                self._save_checkout(observed_path, prior)
        if switch_id:
            require(re.fullmatch('[0-9a-f]{64}', switch_id), 'Invalid switch identity')
            staged = plain(request_root / ('baseline-' + switch_id + '.json'))
            if staged.exists():
                baseline = read_json(staged)
                require(baseline['checkout_build_id'] == self.build_id() and baseline['request'] is None,
                        'Staged baseline belongs to another runtime')
                checkout_file_map(baseline['checkout_files'])
                return {'status': 'switch_baseline_prepared'}
        try:
            started = time.monotonic()
            plan = self.plan(candidate, local_checkout=True, allow_empty=True, checkout_observation=prior or {})
            startup_trace('startup_plan', started, files=len(plan['checkout_files']), changes=len(plan['changes']))
        except CheckoutConflict as error:
            self._save_retained_checkout(request_root, error.differences, conflict=True)
            raise
        identity = plan['local_source_sha256']
        retained = plan.get('retained_differences', [])
        self._save_retained_checkout(request_root, retained)
        if switch_id:
            if plan['changes'] or any('installed_sha256' in row for row in retained):
                names = ', '.join(row['path'] for row in (plan['changes'] or retained)[:5])
                raise CheckoutRefusal(f'Merge the folder with the new image before applying changes to {names}.')
            self.verify_installed_checkout()
            self._save_checkout(staged, {'source_sha256': identity, 'request': None,
                'checkout_files': plan['checkout_files'], 'checkout_build_id': plan['checkout_build_id']})
            return {'status': 'switch_baseline_prepared'}
        if prior and prior.get('source_sha256') == identity:
            request = prior.get('request')
            if request is None:
                if prior.get('checkout_build_id') != plan['checkout_build_id']:
                    prior.update(checkout_files=plan['checkout_files'], checkout_build_id=plan['checkout_build_id'])
                    self._save_checkout(observed_path, prior)
                return {'status': 'unchanged'}
            request_id = prior['request_id']
            require(re.fullmatch(r'startup-[0-9a-f]{64}-[0-9]+', request_id), 'Invalid startup request')
            outcome = self._startup_outcome(prior, request_root)
            if outcome is not None:
                # A failed/pending checkout was never accepted. Do not seed a
                # baseline from it merely because its identity is unchanged.
                if outcome == 'completed' and prior.get('checkout_build_id') != plan['checkout_build_id']:
                    prior.update(checkout_files=plan['checkout_files'], checkout_build_id=plan['checkout_build_id'])
                    self._save_checkout(observed_path, prior)
                return {'status': 'previously_' + outcome}
            bundle = self.control / 'bundles' / request_id
            self.preflight(bundle, prior['manifest_sha256'])
            atomic(request_root / 'pending.guard', request.encode())
            return {'status': 'prepared', 'recovered_preparation': True}
        if not plan['changes']:
            self._save_checkout(observed_path, {'source_sha256': identity, 'request': None, 'retained_differences': retained,
                'checkout_files': plan['checkout_files'], 'checkout_build_id': plan['checkout_build_id']})
            return {'status': 'unchanged'}
        request_id = 'startup-' + identity + '-' + str(time.time_ns())
        bundle = self.control / 'bundles' / request_id
        revision = self.prepare(candidate, bundle, plan=plan)
        request = ('AGENT_ROCKO_APPLICATION_SOURCE_UPDATE\t1\n'
                   f'request_id\t{request_id}\nbase_build_id\t{self.build_id()}\n'
                   f'manifest_sha256\t{revision}\ncheckpoint_id\t{request_id}\n')
        committed = {key: prior[key] for key in ('checkout_files', 'checkout_build_id')
                     if prior is not None and key in prior}
        self._save_checkout(observed_path, {**committed, 'source_sha256': identity, 'request_id': request_id,
            'manifest_sha256': revision, 'request': request, 'retained_differences': retained,
            'next_checkout_files': plan['checkout_files'], 'next_checkout_build_id': plan['checkout_build_id']})
        atomic(request_root / 'pending.guard', request.encode())
        return {'status': 'prepared', 'changed_files': len(plan['changes']),
                'manifest_sha256': revision}

    def preflight(self, bundle, expected):
        require(re.fullmatch('[0-9a-f]{64}', expected or ''), 'An exact update manifest hash is required')
        require(digest(bundle / 'manifest.json') == expected, 'Update manifest differs from requested hash')
        plan = read_json(bundle / 'manifest.json')
        require(plan['schema'] == 1 and plan['base_build_id'] == self.build_id(), 'Update targets another runtime')
        require(digest(self.record) == plan['record_before'], 'Installed package changed since preparation')
        for name, expected_hash in plan['dependencies'].items():
            relative(name)
            require(digest(self.source / name) == expected_hash, 'Installed dependencies changed')
        owned = self.records()
        require(0 < len(plan['changes']) <= MAX_FILES, 'Invalid change count')
        seen, total = set(), 0
        for row in plan['changes']:
            name = row['path']
            require(row['before'] != row['after'] and all(
                value is None or (isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value))
                for value in (row['before'], row['after'])), 'Invalid change identities')
            require(name not in seen, 'Duplicate update member')
            seen.add(name)
            for path in self.targets(name):
                if row['before'] is None:
                    require(not path.exists(), f'New target already exists: {name}')
                else:
                    require(digest(path) == row['before'], f'Update base changed: {name}')
            target = self.targets(name)[-1]
            if name.startswith('engines/'):
                require(target not in owned and plan.get('engine_source_context'), 'Engine ownership proof missing')
            else:
                require((row['before'] is None and target not in owned) or target in owned,
                        'Update destination is not package-owned')
            if row['after'] is not None:
                source = bundle / 'files' / relative(name)
                require(digest(source) == row['after'], f'Payload checksum differs: {name}')
                total += source.stat().st_size
                require(total <= MAX_TOTAL, 'Source update exceeds byte bound')
        if plan.get('engine_source_context'):
            current = self.engine_metadata()
            context = plan['engine_source_context']
            require(current and context['immutable_request_file_sha256'] == current['immutable_request_file_sha256']
                and context['before_digests'] == current['digests'], 'Engine update base changed')
            projected = self.projected_engine_digests(current, plan['changes'], bundle / 'files')
            require(projected == context['after_digests'] and engine_source_overrides(current['component'], projected)
                == plan['bundled_source_overrides'], 'Engine after-state differs from reviewed source')
            if 'startup_verifier_sha256' in context:
                require(self.engine_startup_verifier(plan['changes'], bundle / 'files')
                    == context['startup_verifier_sha256'], 'Engine startup verifier changed')
        self.source_receipt(plan, expected, '0' * 64)
        if plan.get('catalog_overlay'):
            reviewed = plan['catalog_overlay']
            with self.component_lock():
                current = self.catalog_adoption(bundle / 'files', source_revision=plan['local_source_sha256'],
                    partial=True, removed={r['path'] for r in plan['changes'] if r['after'] is None})
                # The original metadata timestamp is sealed at preparation.
                current['state_after']['updated_at'] = reviewed['state_after']['updated_at']
                require(current == reviewed, 'Catalog metadata changed since preparation')
        return plan, owned

    def apply(self, bundle, expected):
        require(not self.pending.exists(), 'Interrupted source update requires recovery')
        bundle = plain(bundle)
        plan, owned = self.preflight(bundle, expected)
        # Also here, not in preflight (rollback reuses it): covers a reused or older-helper bundle before any write.
        require_compilable_python(bundle / 'files', plan['changes'])
        transaction = self.control / expected
        restored_receipt = None
        archived = None
        if transaction.exists():
            # A restored base runtime (or a recovered interrupted update) can
            # legitimately need the same exact patch again. Preflight above has
            # already proved every base byte and dependency matches. Preserve
            # the earlier transaction instead of overwriting its originals.
            plain(transaction)
            complete, recovered = transaction / 'complete.json', transaction / 'recovered.json'
            if complete.exists():
                prior = read_json(complete)
                require(prior.get('source_revision') == expected and
                        prior.get('base_build_id') == plan['base_build_id'], 'Prior update identity differs')
                # Restoring a base image restores prefix files, not retained
                # state. Only the exact receipt from this completed transaction
                # may stand in for its sealed, pre-update state receipt.
                active = self.control / 'active.json'
                journal = read_json(transaction / 'journal.json')
                if (active.exists() and active.read_bytes() == complete.read_bytes()
                        and journal.get('backups') == plan.get('rollback_before')):
                    restored_receipt = journal['backups'][-1]
            elif recovered.exists():
                prior = read_json(recovered)
                require(prior.get('restored') is True and prior.get('update') == expected,
                        'Prior update has not completed or recovered')
            else:
                # Exact preflight proved every base byte, dependency and RECORD.
                # Preserve an interrupted pre-pending backup, then retry safely.
                require(transaction.is_dir(), 'Prior transaction is not a directory')
            history = plain(self.control / 'history')
            history.mkdir(exist_ok=True)
            archived = history / (expected + '-' + str(time.time_ns()))
            transaction.rename(archived)
        transaction.mkdir(parents=True)
        backups = []
        for row in plan['changes']:
            for path in self.targets(row['path']):
                backups.append(self.backup(path, transaction))
        if plan.get('catalog_overlay'):
            for name in ('components/installed-state.json', 'components/catalog-overlay.json'):
                backups.append(self.backup(self.state / name, transaction, state=True))
        backups.append(self.backup(self.record, transaction))
        active = self.control / 'active.json'
        backups.append(self.backup(active, transaction, state=True))
        if restored_receipt is not None:
            backups[-1] = restored_receipt
            if restored_receipt['sha256'] is not None:
                original = archived / 'originals/state' / restored_receipt['path']
                require(digest(original) == restored_receipt['sha256'], 'Restored receipt original changed')
                atomic(transaction / 'originals/state' / restored_receipt['path'], original.read_bytes())
        if 'rollback_before' in plan:
            require(backups == plan['rollback_before'], 'Rollback baseline changed since preparation')
        journal = {'schema': 1, 'update': expected, 'base_build_id': plan['base_build_id'], 'backups': backups}
        if plan.get('catalog_overlay'):
            metadata = plan['catalog_overlay']
            journal['component_after'] = {
                'components/installed-state.json': json.dumps(metadata['state_after'], sort_keys=True,
                    separators=(',', ':'), ensure_ascii=False, allow_nan=False),
                'components/catalog-overlay.json': encoded(metadata['receipt']).decode()}
        atomic(transaction / 'journal.json', encoded(journal))
        atomic(self.pending, encoded({'update': expected, 'journal_sha256': digest(transaction / 'journal.json')}))
        # All checks and durable originals precede the first application mutation.
        try:
            for row in plan['changes']:
                for path in self.targets(row['path']):
                    if row['after'] is None:
                        remove(path)
                    else:
                        data = (bundle / 'files' / row['path']).read_bytes()
                        require(hashlib.sha256(data).hexdigest() == row['after'], 'Payload changed during update')
                        atomic(path, data)
                target = self.targets(row['path'])[-1]
                if not row['path'].startswith('engines/'):
                    if row['after'] is None:
                        del owned[target]
                    else:
                        sha = base64.urlsafe_b64encode(bytes.fromhex(row['after'])).decode().rstrip('=')
                        owned[target] = [os.path.relpath(target, self.site).replace(os.sep, '/'),
                                         'sha256=' + sha, str(target.stat().st_size)]
                for path in self.targets(row['path']):
                    self.discard_bytecode(path, owned)
            if any(not row['path'].startswith('engines/') for row in plan['changes']):
                output = io.StringIO(newline='')
                csv.writer(output, lineterminator='\n').writerows(owned[p] for p in sorted(owned))
                atomic(self.record, output.getvalue().encode())
            for row in plan['changes']:
                for path in self.targets(row['path']):
                    require((not path.exists()) if row['after'] is None else digest(path) == row['after'],
                            'Application verification failed')
            if plan.get('engine_source_context'):
                roots = self.engine_roots()
                actual = {owner: _tree_digest(self.source / row['source']) for owner, row in roots.items()}
                require(actual == plan['engine_source_context']['after_digests'], 'Installed engine source differs from reviewed update')
            if 'component_after' in journal:
                with self.component_lock():
                    for row in plan['catalog_overlay']['before']:
                        require(self.backup_description(self.state / row['path'], state=True) == row,
                            'Later component work prevents catalog adoption')
                    for name, data in journal['component_after'].items():
                        atomic(self.state / name, data.encode())
            atomic(active, encoded(self.source_receipt(plan, expected, digest(self.record))))
            atomic(transaction / 'complete.json', active.read_bytes())
            remove(self.pending)
            return read_json(active)
        except Exception:
            self.recover()
            raise

    def discard_bytecode(self, path, owned=None):
        # A restored source can share the failed source's size and timestamp.
        # Never let that failed bytecode survive either side of the transaction.
        if path.suffix != '.py':
            return
        cache = plain(path.parent / '__pycache__')
        if cache.is_dir():
            for cached in cache.iterdir():
                if cached.name.startswith(path.stem + '.') and cached.name.endswith('.pyc'):
                    remove(cached)
                    if owned is not None:
                        owned.pop(cached, None)

    def backup_description(self, path, state=False):
        path = plain(path)
        category = 'state' if state else 'prefix'
        root = self.state if state else self.prefix
        name = path.relative_to(root).as_posix()
        value = {'root': category, 'path': name, 'sha256': None, 'mode': None}
        if path.exists():
            value['sha256'] = digest(path)
            value['mode'] = stat.S_IMODE(path.stat().st_mode)
        return value

    def backup(self, path, transaction, state=False):
        value = self.backup_description(path, state=state)
        if value['sha256'] is not None:
            category, name = value['root'], value['path']
            atomic(transaction / 'originals' / category / name, path.read_bytes())
        return value

    def rollback(self, bundle, expected):
        """Restore one exact completed/unaccepted update, never a later revision."""
        require(re.fullmatch('[0-9a-f]{64}', expected or ''), 'Exact rollback update hash required')
        bundle = plain(bundle)
        require(digest(bundle / 'manifest.json') == expected, 'Rollback manifest differs')
        plan = read_json(bundle / 'manifest.json')
        require(plan['schema'] == 1 and plan['base_build_id'] == self.build_id(),
                'Rollback targets another runtime')
        require(isinstance(plan.get('rollback_before'), list),
                'This older source bundle has no sealed rollback baseline')
        transaction = plain(self.control / expected)
        if self.pending.exists():
            require(read_json(self.pending).get('update') == expected, 'Another update needs recovery')
        else:
            # A failed admission, interrupted backup, or repeated recovery may
            # already be at the exact original state. Do not rewrite it.
            try:
                self.preflight(bundle, expected)
            except ValueError:
                active = read_json(self.control / 'active.json')
                require(active.get('source_revision') == expected and
                        active.get('record_sha256') == digest(self.record),
                        'A later or changed application cannot be rolled back by this request')
                for row in plan['changes']:
                    for path in self.targets(row['path']):
                        require(not path.exists() if row['after'] is None else digest(path) == row['after'],
                                'Installed update changed before rollback')
            else:
                active_path = self.control / 'active.json'
                if self.backup_description(active_path, state=True) == plan['rollback_before'][-1]:
                    return {'restored': True, 'update': expected, 'already_at_original': True}
                # A base-image restoration can retain this completed update's
                # now-stale receipt. Restore its sealed predecessor as well.
                complete = transaction / 'complete.json'
                require(complete.is_file() and active_path.is_file()
                        and active_path.read_bytes() == complete.read_bytes(),
                        'Source receipt changed before rollback')
        journal = read_json(transaction / 'journal.json')
        require(journal.get('update') == expected and journal.get('backups') == plan['rollback_before'],
                'Rollback originals differ from the sealed source baseline')
        # Reuse the existing durable interruption-recovery implementation.
        # Every destination and original is bound to the prepared manifest.
        if 'component_after' in journal:
            with self.component_lock():
                self.check_component_restore(transaction, journal)
                atomic(self.pending, encoded({'update': expected,
                    'journal_sha256': digest(transaction / 'journal.json')}))
                return self.recover(component_lock_held=True)
        atomic(self.pending, encoded({'update': expected,
                                      'journal_sha256': digest(transaction / 'journal.json')}))
        return self.recover()

    def check_component_restore(self, transaction, journal):
        component_rows = [r for r in journal['backups'] if r['root'] == 'state' and r['path'] in COMPONENT_STATE_PATHS]
        after = journal.get('component_after', {})
        require(set(after) == {r['path'] for r in component_rows}, 'Invalid component recovery members')
        for row in component_rows:
            current = plain(self.state / row['path'])
            if current.exists():
                digest(current)  # Bounded regular file, before reading bytes.
            data = current.read_bytes() if current.exists() else None
            original = (transaction / 'originals/state' / row['path']).read_bytes() if row['sha256'] else None
            require(data in (original, after[row['path']].encode()),
                'Later component work prevents automatic source rollback')

    def recover(self, *, component_lock_held=False):
        require(self.pending.exists(), 'No pending source update; retry the exact saved bundle to reconcile interrupted preparation')
        pending = read_json(self.pending)
        identity = pending['update']
        require(re.fullmatch('[0-9a-f]{64}', identity), 'Invalid pending identity')
        transaction = self.control / identity
        require(digest(transaction / 'journal.json') == pending['journal_sha256'], 'Recovery journal checksum differs')
        journal = read_json(transaction / 'journal.json')
        require(journal['update'] == identity and journal['base_build_id'] == self.build_id(), 'Recovery runtime differs')
        rows = journal['backups']
        require(0 < len(rows) <= MAX_FILES * 2 + 4, 'Invalid recovery inventory')
        for row in rows:
            relative(row['path'])
            require(row['root'] in ('prefix', 'state'), 'Invalid recovery root')
            if row['root'] == 'state':
                require(row['path'] in COMPONENT_STATE_PATHS | {'application-updates/active.json'}, 'Invalid state recovery target')
            if row['sha256'] is not None:
                require(isinstance(row['mode'], int) and 0 <= row['mode'] <= 0o7777,
                        'Invalid recovery file mode')
                require(digest(transaction / 'originals' / row['root'] / row['path']) == row['sha256'],
                        'Recovery original checksum differs')
        component_rows = [row for row in rows if row['root'] == 'state' and row['path'] in COMPONENT_STATE_PATHS]
        with self.component_lock() if component_rows and not component_lock_held else __import__('contextlib').nullcontext():
            # Check every CAS before restoring any prefix file or metadata.
            self.check_component_restore(transaction, journal)
            return self.restore_rows(transaction, rows, identity)

    def restore_rows(self, transaction, rows, identity):
        for row in rows:
            root = self.prefix if row['root'] == 'prefix' else self.state
            path = plain(root / row['path'])
            if row['sha256'] is None:
                remove(path)
            else:
                atomic(path, (transaction / 'originals' / row['root'] / row['path']).read_bytes())
                os.chmod(path, row['mode'])
            if row['root'] == 'prefix':
                self.discard_bytecode(path)
        atomic(transaction / 'recovered.json', encoded({'restored': True, 'update': identity}))
        remove(self.pending)
        return {'restored': True, 'update': identity}


def main():
    global _TRACE_STARTUP
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'prepare-startup', 'apply', 'recover', 'rollback', 'stop'))
    parser.add_argument('--switch-id')
    parser.add_argument('--source', type=Path)
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--manifest-sha256')
    args = parser.parse_args()
    _TRACE_STARTUP = args.action in ('prepare-startup', 'apply', 'rollback')
    entered = time.monotonic()
    startup_trace('helper_entered', entered, wall_time_ns=time.time_ns())
    require(sys.platform == 'linux' and os.geteuid() == 0 and sys.flags.isolated,
            'Use the installed isolated Linux Python as root')
    installation = Installation()
    if args.action == 'stop':
        print(json.dumps(installation.stop()), flush=True)
        return
    with installation.stopped():
        if args.action == 'prepare-startup':
            control = Path(os.environ['AGENT_ROCKO_STARTUP_CONTROL'])
            try:
                value = installation.prepare_startup(Path(os.environ['AGENT_ROCKO_STARTUP_SOURCE']),
                                                     control, switch_id=args.switch_id)
            except CheckoutRefusal as error:
                notice = installation.record_refusal(control, error, switch_id=args.switch_id)
                print('AR_STARTUP_CHECKOUT_DEFERRED ' + notice, flush=True)
                raise SystemExit(3) from error
        elif args.action == 'prepare':
            require(args.source is not None and args.bundle is not None, 'Source and new bundle are required')
            value = {'manifest_sha256': installation.prepare(args.source, args.bundle)}
        elif args.action in ('apply', 'rollback'):
            require(args.bundle is not None, 'Bundle is required')
            value = getattr(installation, args.action)(args.bundle, args.manifest_sha256)
        else:
            value = installation.recover()
    startup_trace('helper_complete', entered)
    print(json.dumps(value), flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f'Application source update refused: {error}', file=sys.stderr)
        raise SystemExit(2) from error
