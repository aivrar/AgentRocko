"""Wave 11 Lane D: a startup policy refusal verifies the installed side without hashing it twice.

Covers the memoized ancestor checks of `plain()` in `records()` and `verify_installed_checkout()`, the
receipt-bound fast path of `record_refusal()` with every fail-closed fallback, and the immutable-config scope
the guardian uses to keep a refusal cached across src/ edits.
"""
import ast
import base64
from collections import Counter
from contextlib import nullcontext
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / 'packaging/linux/update_application_source.py'
spec = importlib.util.spec_from_file_location('source_update_wave11', HELPER)
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)

PYPROJECT = b'[project]\nname="agent-rocko"\nversion="0.1.0"\ndependencies=[]\n'
DEEP = 'src/agent_rocko/deep/a/b/c'
FILES = 24


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def link_directory(link, target):
    """A directory link, or a junction where symbolic links need a privilege. Both are refused alike."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name != 'nt':
            raise
        import _winapi
        _winapi.CreateJunction(str(target), str(link))


def replace_with_link(path, target):
    """Replace a file or folder with a link (a junction on Windows) to `target`, a folder."""
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()
    link_directory(path, target)


@pytest.fixture
def installed(tmp_path):
    prefix, state, run, marker = (tmp_path / n for n in ('prefix', 'state', 'run', 'build-id'))
    marker.write_text('build-' + 'a' * 64)
    source = prefix / 'share/agent-rocko/source'
    site = prefix / 'lib/python3.14/site-packages'
    record = site / 'agent_rocko-0.1.0.dist-info/RECORD'
    members = {'src/agent_rocko/__init__.py': b'answer = 1\n', 'src/agent_rocko/ui/app.js': b'const answer = 1;\n',
               'contracts/foundation/example.json': b'{"v":1}\n'}
    members.update({f'{DEEP}/m{index}.py': f'value = {index}\n'.encode() for index in range(FILES)})
    rows = []
    for name, data in members.items():
        write(source / name, data)
        target = site / name[4:] if name.startswith('src/') else prefix / 'agent_rocko_contracts' / name[10:]
        write(target, data)
        sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
        rows.append([os.path.relpath(target, site).replace(os.sep, '/'), 'sha256=' + sha, str(len(data))])
    write(source / 'pyproject.toml', PYPROJECT)
    write(source / 'config/product/optional-components.json', b'{}\n')
    for name in ('config/product/shared-python-graph.json', 'packaging/linux/requirements/core.lock',
                 'packaging/windows/start.ps1', 'native/windows_guardian/src/main.rs'):
        write(source / name, b'fixed dependency input\n')
    rows.append(['agent_rocko-0.1.0.dist-info/RECORD', '', ''])
    record.parent.mkdir()
    with record.open('w', newline='') as stream:
        csv.writer(stream).writerows(rows)
    candidate = tmp_path / 'candidate'
    shutil.copytree(source, candidate)
    installation = update.Installation(prefix, state, run, marker)
    return installation, candidate, tmp_path / 'portable guardian state'


def activate(installation, **changes):
    """The receipt a completed source update leaves: it names the serving RECORD."""
    value = {'schema': 1, 'source_revision': 'b' * 64, 'base_build_id': installation.build_id(),
             'record_sha256': update.digest(installation.record), 'changed_files': 1, **changes}
    write(installation.control / 'active.json', update.encoded(value))


def refuse(installation, candidate, control, kind='pyproject'):
    """One real early policy refusal from `prepare_startup`."""
    if kind == 'pyproject':
        write(candidate / 'pyproject.toml', PYPROJECT.replace(b'agent-rocko', b'requires-new-image'))
    else:
        # No image-owned catalog identity: refused before any tree is read.
        write(candidate / 'config/product/optional-components.json', b'{"changed": true}\n')
    with pytest.raises(update.CheckoutRefusal) as refused:
        installation.prepare_startup(candidate, control)
    return refused.value


def full_checks(monkeypatch, installation):
    calls = []
    real = installation.verify_installed_checkout

    def verify():
        calls.append(True)
        return real()
    monkeypatch.setattr(installation, 'verify_installed_checkout', verify)
    return calls


def tamper_mirror(installation):
    write(installation.site / 'agent_rocko/ui/app.js', b'unexpected')


def lstat_spy(monkeypatch):
    calls = []
    real = Path.lstat

    def lstat(self, *args, **kwargs):
        calls.append(Path(self))
        return real(self, *args, **kwargs)
    monkeypatch.setattr(Path, 'lstat', lstat)
    return calls


def naive_lstats(paths):
    return sum(1 + len(Path(os.path.abspath(path)).parents) for path in paths)


# 1. Memoized ancestor checks.

def test_records_checks_each_ancestor_directory_once_and_every_listed_path(installed, monkeypatch):
    installation, _candidate, _control = installed
    calls = lstat_spy(monkeypatch)
    owned = installation.records()
    counts = Counter(calls)
    assert all(counts[path] == 1 for path in owned), 'every listed path is still checked itself'
    directories = {path for path in counts if path not in owned}
    assert directories and all(path.is_dir() for path in directories)
    assert all(counts[path] == 1 for path in directories), 'each ancestor directory once'
    assert len(calls) == len(owned) + len(directories)
    assert len(calls) * 3 < naive_lstats(owned), (len(calls), naive_lstats(owned))


def test_installed_checkout_verification_checks_directories_once_and_every_hashed_file(installed, monkeypatch):
    installation, _candidate, _control = installed
    calls = lstat_spy(monkeypatch)
    installation.verify_installed_checkout()
    counts = Counter(calls)
    sources = [installation.source / f'{DEEP}/m{index}.py' for index in range(FILES)]
    targets = [installation.site / f'{DEEP[4:]}/m{index}.py' for index in range(FILES)]
    # Each hashed file is lstat()-checked before it is opened (targets once more in records()).
    assert all(counts[Path(os.path.abspath(path))] == 1 for path in sources)
    assert all(counts[Path(os.path.abspath(path))] == 2 for path in targets)
    directories = [path for path in counts if path.is_dir()]
    # Once in records() and once in the main-thread pre-check, never per file.
    assert directories and max(counts[path] for path in directories) <= 2
    assert len(calls) * 3 < naive_lstats(sources + targets), (len(calls), naive_lstats(sources + targets))


def test_memoized_plain_still_refuses_links_and_caches_only_directories(installed, tmp_path):
    installation, _candidate, _control = installed
    folder = installation.site / DEEP[4:]
    leaf = folder / 'm1.py'
    verified = set()
    assert update.plain(leaf, _verified=verified) == Path(os.path.abspath(leaf))
    assert folder in verified and leaf not in verified and all(path.is_dir() for path in verified)
    missing = folder / 'absent' / 'file.py'
    update.plain(missing, _verified=verified)
    assert missing not in verified and missing.parent not in verified
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    # A link on the leaf itself is refused although its folder is already verified.
    replace_with_link(folder / 'm2.py', elsewhere)
    for cache in (verified, frozenset(verified)):
        with pytest.raises(ValueError, match='Link/reparse'):
            update.plain(folder / 'm2.py', _verified=cache)
    # A link on an ancestor that is not yet verified is refused before anything under it.
    replace_with_link(installation.site / 'agent_rocko/ui', elsewhere)
    fresh = set()
    with pytest.raises(ValueError, match='Link/reparse'):
        update.plain(installation.site / 'agent_rocko/ui/app.js', _verified=fresh)
    assert Path(os.path.abspath(installation.site / 'agent_rocko/ui')) not in fresh
    # Without a cache nothing changes.
    with pytest.raises(ValueError, match='Link/reparse'):
        update.plain(installation.site / 'agent_rocko/ui/app.js')


@pytest.mark.parametrize('where', ['ancestor', 'leaf'])
def test_records_refuses_a_link_on_an_ancestor_or_a_leaf(installed, tmp_path, where):
    installation, _candidate, _control = installed
    elsewhere = tmp_path / 'elsewhere'
    shutil.copytree(installation.site / DEEP[4:], elsewhere)
    path = installation.site / (DEEP[4:].rsplit('/', 1)[0] if where == 'ancestor' else DEEP[4:] + '/m5.py')
    replace_with_link(path, elsewhere)
    with pytest.raises(ValueError, match='Link/reparse'):
        installation.records()


@pytest.mark.parametrize('where', ['ancestor', 'leaf'])
def test_installed_checkout_verification_refuses_a_source_link_on_an_ancestor_or_a_leaf(installed, tmp_path, where):
    installation, _candidate, _control = installed
    elsewhere = tmp_path / 'elsewhere'
    shutil.copytree(installation.source / DEEP, elsewhere)
    path = installation.source / (DEEP.rsplit('/', 1)[0] if where == 'ancestor' else DEEP + '/m5.py')
    replace_with_link(path, elsewhere)
    installation.records()  # The package side is plain.
    with pytest.raises(ValueError, match='Link/reparse'):
        installation.verify_installed_checkout()


def test_a_one_argument_digest_replacement_is_still_used(installed, monkeypatch):
    installation, _candidate, _control = installed
    hashed = []
    real = update.digest

    def digest(path):
        hashed.append(Path(path))
        return real(path)
    monkeypatch.setattr(update, 'digest', digest)
    installation.verify_installed_checkout()
    assert len(hashed) == 2 * (FILES + 3)


# 2. The receipt-bound fast path.

@pytest.mark.parametrize('kind', ['pyproject', 'catalog'])
def test_early_immutable_refusal_with_a_matching_receipt_hashes_only_the_record(installed, monkeypatch, capsys, kind):
    installation, candidate, control = installed
    activate(installation)
    error = refuse(installation, candidate, control, kind)
    assert error.immutable_config is True and not isinstance(error, update.CheckoutConflict)
    full = full_checks(monkeypatch, installation)
    hashed = []
    real = update.digest

    def digest(path):
        hashed.append(Path(os.path.abspath(path)))
        return real(path)
    monkeypatch.setattr(update, 'digest', digest)
    monkeypatch.setattr(update, '_TRACE_STARTUP', True)
    notice = installation.record_refusal(control, error)
    assert full == [] and hashed == [Path(os.path.abspath(installation.record))]
    traces = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.startswith('{')]
    assert any(row['stage'] == 'refusal_fast_verify' and row['record_sha256'] == real(installation.record)
               for row in traces)
    summary = update.read_json(control / 'retained-differences.json')
    assert summary['startup_refusal'] == notice and notice.startswith('Running the installed version.')
    assert ('pyproject.toml' if kind == 'pyproject' else 'optional-components.json') in notice
    assert summary['startup_refusal_scope'] == 'immutable_config'
    # The guardian matches this compact text exactly.
    assert b'"startup_refusal_scope":"immutable_config"' in (control / 'retained-differences.json').read_bytes()


def test_a_graph_refusal_is_immutable_too(installed):
    installation, candidate, control = installed
    write(candidate / 'config/product/shared-python-graph.json', b'changed graph\n')
    with pytest.raises(update.CheckoutRefusal, match='shared-python-graph.json') as refused:
        installation.prepare_startup(candidate, control)
    assert refused.value.immutable_config is True


def test_refusals_that_read_more_than_the_immutable_files_are_not_scoped(installed, monkeypatch):
    installation, candidate, control = installed
    activate(installation)
    bad = b'def broken(:\n'
    write(candidate / 'src/agent_rocko/bad.py', bad)
    with pytest.raises(update.CheckoutRefusal, match='does not compile') as compiled:
        update.require_compilable_python(candidate, [{'path': 'src/agent_rocko/bad.py',
                                                      'after': hashlib.sha256(bad).hexdigest()}])
    with pytest.raises(update.CheckoutRefusal, match='top-level package') as package:
        installation.targets('src/newpackage/module.py')
    with pytest.raises(update.CheckoutRefusal, match='Correct the optional catalog') as catalog:
        update.Installation.validate_catalog_documents({'components': 'invalid'}, {}, [])
    for error in (compiled.value, package.value, catalog.value):
        assert error.immutable_config is False
        installation.record_refusal(control, error)
        summary = update.read_json(control / 'retained-differences.json')
        assert 'startup_refusal_scope' not in summary and str(error)[:40] in summary['startup_refusal']
    # A conflict keeps its merge details but never a scope, even a stale one.
    installation._save_checkout(control / 'retained-differences.json',
                                {'retained_differences': [], 'startup_refusal_scope': 'immutable_config'})
    conflict = update.CheckoutConflict([{'path': 'src/agent_rocko/__init__.py'}])
    full = full_checks(monkeypatch, installation)
    installation.record_refusal(control, conflict)
    assert full == [True]
    assert 'startup_refusal_scope' not in update.read_json(control / 'retained-differences.json')


def test_only_the_reviewed_refusal_sites_are_marked_immutable():
    """Protected-component, overlay, pack, compile and package refusals read src/ or component state."""
    marked, unmarked = [], []
    for node in ast.walk(ast.parse(HELPER.read_text('utf-8'))):
        if isinstance(node, ast.Call) and getattr(node.func, 'id', None) in ('CheckoutRefusal', 'folder_input'):
            flag = any(word.arg == 'immutable_config' and getattr(word.value, 'value', None) is True
                       for word in node.keywords)
            (marked if flag else unmarked).append((node.func.id, ast.unparse(node.args[0])))
    assert sorted(marked) == sorted([
        ('folder_input', 'name'), ('folder_input', 'name'),  # pyproject.toml, shared-python-graph.json
        ('CheckoutRefusal', "f'Dependency/build input changed: {name}; use a runtime build (new image)'"),
        ('folder_input', 'path'),  # catalog_differs
        ('folder_input', 'name'),  # catalog_adoption proposed()
        ('CheckoutRefusal', "'Changing optional-components.json needs a new image with an immutable catalog identity.'"),
        ('CheckoutRefusal', "'Changes to existing catalog presets need a new image.'"),
    ])
    texts = ' '.join(text for _, text in unmarked)
    for kept in ('component-packs', 'affects an installed component', 'optional-components.json needs a new image',
                 'Correct the optional catalog', 'top-level package', 'Python source does not compile',
                 'Merge the folder with the new image'):
        assert kept in texts, kept


# 3. Fail-closed fallbacks.

@pytest.mark.parametrize('receipt', ['missing', 'corrupt', 'empty', 'not_object', 'schema', 'build', 'revision',
                                     'record_digest', 'record_tampered'])
def test_any_doubt_about_the_receipt_verifies_the_mirrors_in_full(installed, monkeypatch, receipt):
    installation, candidate, control = installed
    if receipt != 'missing':
        activate(installation)
    active = installation.control / 'active.json'
    if receipt == 'corrupt':
        write(active, b'{"schema": 1,')
    elif receipt == 'empty':
        write(active, b'')
    elif receipt == 'not_object':
        write(active, b'[1]\n')
    elif receipt == 'schema':
        activate(installation, schema=2)
    elif receipt == 'build':
        activate(installation, base_build_id='build-' + 'c' * 64)
    elif receipt == 'revision':
        activate(installation, source_revision='not-a-revision')
    elif receipt == 'record_digest':
        activate(installation, record_sha256='0' * 64)
    error = refuse(installation, candidate, control)
    if receipt == 'record_tampered':
        # The receipt no longer names this RECORD; its altered row also disagrees with the mirror.
        text = installation.record.read_text('utf-8').replace('const', 'CONST')
        rows = list(csv.reader(text.splitlines()))
        rows = [[name, 'sha256=' + 'A' * 43 if name.endswith('app.js') else recorded, size]
                for name, recorded, size in rows]
        with installation.record.open('w', newline='') as stream:
            csv.writer(stream).writerows(rows)
    else:
        tamper_mirror(installation)
    full = full_checks(monkeypatch, installation)
    with pytest.raises(ValueError, match='Installed source/package disagree'):
        installation.record_refusal(control, error)
    assert full == [True]


def test_a_healthy_installation_without_a_receipt_is_still_refused_after_a_full_check(installed, monkeypatch):
    installation, candidate, control = installed
    error = refuse(installation, candidate, control)
    full = full_checks(monkeypatch, installation)
    installation.record_refusal(control, error)
    assert full == [True]
    assert update.read_json(control / 'retained-differences.json')['startup_refusal_scope'] == 'immutable_config'


def test_a_conflict_or_a_switch_always_verifies_in_full(installed, monkeypatch):
    installation, candidate, control = installed
    activate(installation)
    error = refuse(installation, candidate, control)
    tamper_mirror(installation)
    full = full_checks(monkeypatch, installation)
    with pytest.raises(ValueError, match='Installed source/package disagree'):
        installation.record_refusal(control, error, switch_id='c' * 64)
    write(control / 'retained-differences.json', update.encoded({'retained_differences': []}))
    with pytest.raises(ValueError, match='Installed source/package disagree'):
        installation.record_refusal(control, update.CheckoutConflict([{'path': 'src/agent_rocko/ui/app.js'}]))
    assert full == [True, True]


def test_a_switch_refusal_is_never_scoped(installed, monkeypatch):
    installation, candidate, control = installed
    activate(installation)
    error = refuse(installation, candidate, control)
    full = full_checks(monkeypatch, installation)
    installation.record_refusal(control, error, switch_id='c' * 64)
    assert full == [True]
    assert 'startup_refusal_scope' not in update.read_json(control / 'retained-differences.json')


@pytest.mark.parametrize('guard', ['pending.guard', 'active.guard'])
def test_an_unfinished_guardian_request_verifies_in_full(installed, monkeypatch, guard):
    installation, candidate, control = installed
    activate(installation)
    error = refuse(installation, candidate, control)
    write(control / guard, b'request\n')
    tamper_mirror(installation)
    full = full_checks(monkeypatch, installation)
    with pytest.raises(ValueError, match='Installed source/package disagree'):
        installation.record_refusal(control, error)
    assert full == [True]


def test_an_interrupted_update_is_refused_before_anything_else(installed, monkeypatch):
    installation, candidate, control = installed
    activate(installation)
    error = refuse(installation, candidate, control)
    write(installation.pending, b'{}')
    full = full_checks(monkeypatch, installation)
    with pytest.raises(ValueError, match='requires recovery'):
        installation.record_refusal(control, error)
    assert full == []
    assert not (control / 'retained-differences.json').exists()


def test_a_linked_receipt_is_refused_not_trusted(installed, tmp_path):
    installation, candidate, control = installed
    activate(installation)
    error = refuse(installation, candidate, control)
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    replace_with_link(installation.control / 'active.json', elsewhere)
    with pytest.raises(ValueError, match='Link/reparse'):
        installation.record_refusal(control, error)


def test_main_passes_the_switch_to_the_refusal(installed, monkeypatch):
    installation, candidate, control = installed
    activate(installation)
    seen = []
    real = installation.record_refusal

    def record_refusal(control, error, *, switch_id=None):
        seen.append(switch_id)
        return real(control, error, switch_id=switch_id)

    def prepare_startup(_candidate, _control, *, switch_id=None):
        raise update.CheckoutRefusal('Dependency/build input changed: pyproject.toml', immutable_config=True)
    argv = ['worker', 'prepare-startup', '--switch-id', 'c' * 64]
    monkeypatch.setenv('AGENT_ROCKO_STARTUP_CONTROL', str(control))
    monkeypatch.setenv('AGENT_ROCKO_STARTUP_SOURCE', str(candidate))
    monkeypatch.setattr(sys, 'argv', argv)
    monkeypatch.setattr(update, 'sys', SimpleNamespace(platform='linux', flags=SimpleNamespace(isolated=True),
                                                       argv=argv, stderr=sys.stderr))
    monkeypatch.setattr(update.os, 'geteuid', lambda: 0, raising=False)
    monkeypatch.setattr(update, 'Installation', lambda: installation)
    monkeypatch.setattr(installation, 'stopped', nullcontext)
    monkeypatch.setattr(installation, 'prepare_startup', prepare_startup)
    monkeypatch.setattr(installation, 'record_refusal', record_refusal)
    monkeypatch.setattr(update, '_TRACE_STARTUP', False)
    full = full_checks(monkeypatch, installation)
    with pytest.raises(SystemExit) as refused:
        update.main()
    assert refused.value.code == 3 and seen == ['c' * 64] and full == [True]
    assert 'startup_refusal_scope' not in update.read_json(control / 'retained-differences.json')
