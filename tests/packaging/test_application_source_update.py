"""Source updates preserve dependencies and recover exact files after interruption."""
import base64
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil

import pytest

from agent_rocko.installed_runtime import verify_record, verify_source_update

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('source_update', ROOT / 'packaging/linux/update_application_source.py')
update = importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@pytest.fixture
def installed(tmp_path):
    prefix, state, run, marker = (tmp_path / n for n in ('prefix', 'state', 'run', 'build-id'))
    marker.write_text('build-' + 'a' * 64)
    source = prefix / 'share/agent-rocko/source'
    site = prefix / 'lib/python3.14/site-packages'
    record = site / 'agent_rocko-0.1.0.dist-info/RECORD'
    rows = []
    for name, data in {
        'src/agent_rocko/__init__.py': b'answer = 1\n',
        'src/agent_rocko/remove.py': b'old = True\n',
        'src/agent_rocko/ui/app.js': b'const answer = 1;\n',
        'contracts/foundation/example.json': b'{"v":1}\n',
    }.items():
        write(source / name, data)
        target = site / name[4:] if name.startswith('src/') else prefix / 'agent_rocko_contracts' / name[10:]
        write(target, data)
        sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
        rows.append([os.path.relpath(target, site).replace(os.sep, '/'), 'sha256=' + sha, str(len(data))])
    for name in ('pyproject.toml', 'config/product/optional-components.json', 'config/product/shared-python-graph.json',
                 'packaging/linux/requirements/core.lock', 'packaging/windows/start.ps1',
                 'native/windows_guardian/src/main.rs'):
        write(source / name, b'fixed dependency input\n')
    rows.append(['agent_rocko-0.1.0.dist-info/RECORD', '', ''])
    record.parent.mkdir()
    with record.open('w', newline='') as stream:
        csv.writer(stream).writerows(rows)
    candidate = tmp_path / 'candidate'
    shutil.copytree(source, candidate)
    installation = update.Installation(prefix, state, run, marker)
    return installation, candidate, tmp_path / 'bundle'


def change(candidate):
    write(candidate / 'src/agent_rocko/__init__.py', b'answer = 2\n')
    write(candidate / 'src/agent_rocko/new.py', b'new = True\n')
    write(candidate / 'src/agent_rocko/ui/app.js', b'const answer = 2;\n')
    (candidate / 'src/agent_rocko/remove.py').unlink()


def snapshot(installation):
    return {p.relative_to(installation.prefix).as_posix(): p.read_bytes()
            for p in installation.prefix.rglob('*') if p.is_file()}


def test_self_build_snapshot_omits_host_but_still_seals_its_installed_sources(installed):
    installation, candidate, bundle = installed
    host = installation.source / 'native/windows_host/src/main.c'
    write(host, b'unchanged installed host\n')
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    plan = update.read_json(bundle / 'manifest.json')
    assert plan['dependencies']['native/windows_host/src/main.c'] == update.digest(host)
    installation.apply(bundle, revision)
    assert host.read_bytes() == b'unchanged installed host\n'


def test_retained_config_parallel_scan_preserves_exact_differences_and_rejects_links(installed):
    installation, candidate, _bundle = installed
    for index in range(37):
        name = f'config/product/nested/{index}.json'
        write(installation.source / name, b'original')
        write(candidate / name, b'changed' if index in (3, 21) else b'original')
    rows = installation.retained_differences(candidate, {'config/product/nested/21.json'})
    assert [row['path'] for row in rows] == ['config/product/nested/3.json']
    linked = candidate / 'config/product/linked.json'
    try:
        linked.symlink_to(candidate / 'config/product/nested/0.json')
    except OSError:
        pytest.skip('Symbolic links require platform permission')
    with pytest.raises(ValueError, match='Link/reparse'):
        installation.retained_differences(candidate, set())


def test_large_retained_payloads_distinguish_uncompared_from_known_differences(installed):
    installation, candidate, _bundle = installed
    for name, size in [('same',17*1024**2),('different',17*1024**2+1),('absent',17*1024**2)]:
        path=candidate/f'config/product/{name}.bin'
        with path.open('wb') as stream:
            stream.truncate(size)
        if name!='absent':
            with (installation.source/f'config/product/{name}.bin').open('wb') as stream:
                stream.truncate(17*1024**2)
    rows={row['path']:row['reason'] for row in installation.retained_differences(candidate,set())}
    assert rows['config/product/same.bin'].startswith('not compared:')
    assert 'requires its own qualified delivery' not in rows['config/product/same.bin']
    assert 'requires its own qualified delivery' in rows['config/product/different.bin']
    assert 'requires its own qualified delivery' in rows['config/product/absent.bin']


def test_retained_notice_ignores_uncompared_but_details_preserve_it(installed):
    installation, _candidate, control = installed
    unknown = {'path':'config/product/large.bin','reason':'not compared: optional payload larger than 16 MiB; installed copy retained'}
    different = {'path':'config/product/changed.json','reason':'retained installed configuration; requires its own qualified delivery'}
    for rows in ([],[unknown]):
        installation._save_retained_checkout(control, rows)
        assert (control/'retained-differences.json').read_bytes() == b'{"retained_differences":[]}\n'
        assert update.read_json(control/'retained-details.json')['retained_differences'] == rows
    installation._save_retained_checkout(control, [unknown,different])
    summary = update.read_json(control/'retained-differences.json')
    assert summary['retained_total']==1 and summary['uncompared_total']==1
    assert summary['retained_differences']==[different] and summary['truncated'] is False


@pytest.mark.parametrize('provided', [False, True])
def test_host_sources_cannot_change_even_when_snapshot_omits_them(installed, provided):
    installation, candidate, bundle = installed
    host = installation.source / 'native/windows_host/src/main.c'
    write(host, b'original host\n')
    change(candidate)
    if provided:
        write(candidate / 'native/windows_host/src/main.c', b'changed host\n')
        with pytest.raises(ValueError, match='native changed'):
            installation.prepare(candidate, bundle)
    else:
        revision = installation.prepare(candidate, bundle)
        write(host, b'changed after preparation\n')
        before = snapshot(installation)
        with pytest.raises(ValueError, match='dependencies changed'):
            installation.apply(bundle, revision)
        assert snapshot(installation) == before


def test_omitted_guardian_source_still_requires_a_native_build(installed):
    installation, candidate, bundle = installed
    (candidate / 'native/windows_guardian/src/main.rs').unlink()
    change(candidate)
    with pytest.raises(ValueError, match='native changed'):
        installation.prepare(candidate, bundle)


def test_rollback_cannot_execute_same_size_failed_python_bytecode(installed, monkeypatch):
    import importlib.util
    import py_compile
    import subprocess
    import sys
    installation, candidate, bundle = installed
    target = installation.site / 'agent_rocko/__init__.py'
    atomic = update.atomic
    def fixed_source_timestamp(path, data):
        atomic(path, data)
        if path == target:
            os.utime(path, (1700000000, 1700000000))
    monkeypatch.setattr(update, 'atomic', fixed_source_timestamp)
    write(candidate / 'src/agent_rocko/__init__.py', b'answer = 2\n')
    revision = installation.prepare(candidate, bundle)
    installation.apply(bundle, revision)
    py_compile.compile(str(target), doraise=True)
    assert Path(importlib.util.cache_from_source(str(target))).is_file()
    installation.rollback(bundle, revision)
    result = subprocess.run([sys.executable, '-B', '-c',
        'import importlib.util,sys; s=importlib.util.spec_from_file_location("restored",sys.argv[1]); '
        'm=importlib.util.module_from_spec(s); s.loader.exec_module(m); assert m.answer==1,m.answer',
        str(target)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_source_ui_add_delete_update_keeps_record_valid_and_never_touches_models(installed):
    installation, candidate, bundle = installed
    model = installation.state / 'models/test.gguf'
    write(model, b'preserved weight data')
    dependency = installation.site / 'unrelated_library.py'
    write(dependency, b'preserved library')
    write(installation.source / 'src/agent_rocko.egg-info/PKG-INFO', b'generated old metadata')
    write(candidate / 'src/agent_rocko.egg-info/PKG-INFO', b'generated current metadata')
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    result = installation.apply(bundle, revision)
    assert result['dependency_install_performed'] is False
    assert result['rootfs_export_performed'] is False
    assert result['changed_files'] == 4
    assert model.read_bytes() == b'preserved weight data'
    assert dependency.read_bytes() == b'preserved library'
    assert not (installation.site / 'agent_rocko/remove.py').exists()
    assert (installation.site / 'agent_rocko/new.py').read_bytes() == b'new = True\n'
    assert (installation.site / 'agent_rocko/ui/app.js').read_bytes() == b'const answer = 2;\n'
    assert verify_record(installation.record, installation.prefix)['verified_files'] == 4
    assert verify_source_update(installation.record, installation.build_id(), installation.control) == revision
    assert not installation.pending.exists()


@pytest.mark.parametrize('corrupt', ['payload', 'manifest', 'base', 'dependency'])
def test_changed_input_refuses_before_any_package_write(installed, corrupt):
    installation, candidate, bundle = installed
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    if corrupt == 'payload':
        write(bundle / 'files/src/agent_rocko/new.py', b'changed')
    elif corrupt == 'manifest':
        write(bundle / 'manifest.json', b'{}')
    elif corrupt == 'base':
        write(installation.site / 'agent_rocko/__init__.py', b'changed')
    else:
        write(installation.source / 'pyproject.toml', b'changed')
    before = snapshot(installation)
    with pytest.raises(ValueError):
        installation.apply(bundle, revision)
    assert snapshot(installation) == before
    assert not installation.pending.exists()


def test_dependency_change_cannot_hide_in_source_update(installed):
    installation, candidate, bundle = installed
    change(candidate)
    write(candidate / 'packaging/linux/requirements/core.lock', b'new-library==2')
    with pytest.raises(ValueError, match='runtime/component build'):
        installation.prepare(candidate, bundle)
    assert not bundle.exists()


def test_interrupted_update_recovers_exact_originals(installed, monkeypatch):
    installation, candidate, bundle = installed
    change(candidate)
    original = snapshot(installation)
    revision = installation.prepare(candidate, bundle)
    atomic = update.atomic

    def interrupt(path, data):
        atomic(path, data)
        if path == installation.site / 'agent_rocko/__init__.py':
            raise KeyboardInterrupt()

    monkeypatch.setattr(update, 'atomic', interrupt)
    with pytest.raises(KeyboardInterrupt):
        installation.apply(bundle, revision)
    assert installation.pending.exists()
    with pytest.raises(ValueError, match='requires recovery'):
        verify_source_update(installation.record, installation.build_id(), installation.control)
    with pytest.raises(ValueError, match='requires recovery'):
        installation.prepare(candidate, bundle.parent / 'another')
    monkeypatch.setattr(update, 'atomic', atomic)
    assert installation.recover()['restored']
    assert snapshot(installation) == original
    assert not installation.pending.exists()
    verify_record(installation.record, installation.prefix)


def test_source_update_receipt_is_bound_to_record_and_runtime(installed):
    installation, candidate, bundle = installed
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    installation.apply(bundle, revision)
    write(installation.record, installation.record.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='differs from its source update receipt'):
        verify_source_update(installation.record, installation.build_id(), installation.control)
    assert verify_source_update(installation.record, 'build-' + 'b' * 64, installation.control) is None


def test_completed_update_failed_health_restores_exact_package_and_prior_receipt(installed):
    installation, candidate, bundle = installed
    before = snapshot(installation)
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    installation.apply(bundle, revision)
    assert installation.rollback(bundle, revision)['restored']
    assert snapshot(installation) == before
    assert not (installation.control / 'active.json').exists()
    assert not installation.pending.exists()
    assert installation.rollback(bundle, revision)['already_at_original']
    verify_record(installation.record, installation.prefix)


def test_old_rollback_cannot_replace_a_later_source_update(installed):
    installation, candidate, bundle = installed
    change(candidate)
    first = installation.prepare(candidate, bundle)
    installation.apply(bundle, first)
    next_candidate = candidate.parent / 'next-candidate'
    shutil.copytree(installation.source, next_candidate)
    write(next_candidate / 'src/agent_rocko/__init__.py', b'answer = 3\n')
    next_bundle = bundle.parent / 'next-bundle'
    second = installation.prepare(next_candidate, next_bundle)
    installation.apply(next_bundle, second)
    before = snapshot(installation)
    with pytest.raises(ValueError, match='later or changed'):
        installation.rollback(bundle, first)
    assert snapshot(installation) == before
    assert not installation.pending.exists()
    assert installation.rollback(next_bundle, second)['restored']
    assert verify_source_update(installation.record, installation.build_id(), installation.control) == first


def test_completed_rollback_rejects_changed_backup_inventory(installed):
    installation, candidate, bundle = installed
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    installation.apply(bundle, revision)
    journal_path = installation.control / revision / 'journal.json'
    journal = json.loads(journal_path.read_bytes())
    journal['backups'][0]['path'] = 'unrelated_library.py'
    write(journal_path, update.encoded(journal))
    before = snapshot(installation)
    with pytest.raises(ValueError, match='sealed source baseline'):
        installation.rollback(bundle, revision)
    assert snapshot(installation) == before
    assert not installation.pending.exists()


def test_restored_base_can_reapply_saved_update_without_losing_previous_receipt(installed):
    installation, candidate, bundle = installed
    base = snapshot(installation)
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    first = installation.apply(bundle, revision)
    completed = (installation.control / revision / 'complete.json').read_bytes()
    # The runtime was restored from its base image; user state and update bundles
    # survived. Its source receipt must not silently authorize the older code.
    shutil.rmtree(installation.prefix)
    for name, content in base.items():
        write(installation.prefix / name, content)
    with pytest.raises(ValueError, match='differs from its source update receipt'):
        verify_source_update(installation.record, installation.build_id(), installation.control)
    assert installation.apply(bundle, revision) == first
    histories = list((installation.control / 'history').iterdir())
    assert len(histories) == 1
    assert (histories[0] / 'complete.json').read_bytes() == completed
    assert verify_source_update(installation.record, installation.build_id(), installation.control) == revision


def test_rollback_of_restored_image_also_recovers_its_retained_source_receipt(installed):
    installation, candidate, bundle = installed
    base = snapshot(installation)
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    installation.apply(bundle, revision)
    shutil.rmtree(installation.prefix)
    for name, content in base.items():
        write(installation.prefix / name, content)
    assert installation.rollback(bundle, revision)['restored'] is True
    assert snapshot(installation) == base
    assert not (installation.control / 'active.json').exists()
    assert verify_source_update(installation.record, installation.build_id(), installation.control) is None


def test_path_escape_in_manifest_refuses_before_mutation(installed):
    installation, candidate, bundle = installed
    change(candidate)
    installation.prepare(candidate, bundle)
    plan = json.loads((bundle / 'manifest.json').read_bytes())
    plan['changes'][0]['path'] = 'src/../../escape.py'
    write(bundle / 'manifest.json', update.encoded(plan))
    before = snapshot(installation)
    with pytest.raises(ValueError, match='relative'):
        installation.apply(bundle, update.digest(bundle / 'manifest.json'))
    assert snapshot(installation) == before


@pytest.mark.skipif(os.name == 'nt', reason='Real Linux advisory lock and mode semantics')
def test_stopped_gate_rejects_running_supervisor_and_preserves_readable_modes(installed):
    import fcntl
    installation, candidate, bundle = installed
    installation.run.mkdir()
    with (installation.run / 'supervisor.lock').open('w') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match='Stop AR'):
            with installation.stopped():
                pytest.fail('running app allowed mutation')
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    with installation.stopped():
        installation.apply(bundle, revision)
    assert (installation.site / 'agent_rocko/new.py').stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize('stop_at', ['directory', 'first_backup', 'record_backup', 'journal'])
def test_pre_pending_interruption_allows_exact_retry_and_preserves_orphan(installed, monkeypatch, stop_at):
    installation, candidate, bundle = installed
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    before = snapshot(installation)
    transaction = installation.control / revision
    backup, atomic = installation.backup, update.atomic
    calls = []

    def fault_backup(path, directory, state=False):
        if stop_at == 'directory' and not calls:
            raise KeyboardInterrupt('pre-backup stop')
        result = backup(path, directory, state=state)
        calls.append(path)
        if (stop_at == 'first_backup' and len(calls) == 1) or (stop_at == 'record_backup' and path == installation.record):
            raise KeyboardInterrupt('backup stop')
        return result

    def fault_atomic(path, payload):
        atomic(path, payload)
        if stop_at == 'journal' and path == transaction / 'journal.json':
            raise KeyboardInterrupt('journal stop')

    monkeypatch.setattr(installation, 'backup', fault_backup)
    monkeypatch.setattr(update, 'atomic', fault_atomic)
    with pytest.raises(KeyboardInterrupt):
        installation.apply(bundle, revision)
    assert snapshot(installation) == before
    assert not installation.pending.exists()
    retained = {p.relative_to(transaction).as_posix(): p.read_bytes() for p in transaction.rglob('*') if p.is_file()}
    with pytest.raises(ValueError, match='retry the exact saved bundle'):
        installation.recover()
    monkeypatch.setattr(installation, 'backup', backup)
    monkeypatch.setattr(update, 'atomic', atomic)
    result = installation.apply(bundle, revision)
    assert result['source_revision'] == revision
    history, = (installation.control / 'history').iterdir()
    assert {p.relative_to(history).as_posix(): p.read_bytes() for p in history.rglob('*') if p.is_file()} == retained
    assert verify_source_update(installation.record, installation.build_id(), installation.control) == revision
    verify_record(installation.record, installation.prefix)


def test_orphan_retry_refuses_changed_base_without_quarantining(installed):
    installation, candidate, bundle = installed
    change(candidate)
    revision = installation.prepare(candidate, bundle)
    transaction = installation.control / revision
    transaction.mkdir(parents=True)
    write(transaction / 'diagnostic', b'keep me')
    write(installation.site / 'agent_rocko/__init__.py', b'foreign modification')
    with pytest.raises(ValueError, match='base changed'):
        installation.apply(bundle, revision)
    assert (transaction / 'diagnostic').read_bytes() == b'keep me'
    assert not (installation.control / 'history').exists()


def test_windows_bootstrap_change_cannot_hide_in_application_patch(installed):
    installation, candidate, bundle = installed
    change(candidate)
    write(candidate / 'packaging/windows/start.ps1', b'changed bootstrap')
    with pytest.raises(ValueError, match='packaging/windows changed'):
        installation.prepare(candidate, bundle)
    assert not bundle.exists()


def startup_fixture(installed):
    installation, candidate, _ = installed
    pyproject = b'[project]\nname="agent-rocko"\nversion="0.1.0"\ndependencies=[]\n'
    for base in (installation.source, candidate):
        write(base / 'pyproject.toml', pyproject)
    return installation, candidate, candidate.parent / 'portable guardian state'


def test_preset_only_startup_adoption_is_in_the_same_transaction_and_rolls_back(installed):
    installation,candidate,control=startup_fixture(installed)
    catalog = update.read_json(ROOT/'config/product/optional-components.json')
    before = update.read_json(ROOT/'config/product/inference-fleet-presets.json')
    extra = {**before['presets'][0], 'preset_id':'local.test-adoption'}
    assert all(row['preset_id'] != extra['preset_id'] for row in before['presets'])
    after = {**before,'presets':before['presets']+[extra]}
    for base in (installation.source,candidate):
        write(base/'config/product/optional-components.json',update.encoded(catalog))
        write(base/'config/product/inference-fleet-presets.json',update.encoded(before))
    installed_config=installation.prefix/'agent_rocko_config/product/inference-fleet-presets.json'
    write(installed_config,update.encoded(before))
    with installation.record.open('a',newline='') as stream:
        csv.writer(stream).writerow([os.path.relpath(installed_config,installation.site).replace(os.sep,'/'),
            'sha256='+base64.urlsafe_b64encode(hashlib.sha256(installed_config.read_bytes()).digest()).decode().rstrip('='),
            str(installed_config.stat().st_size)])
    write(installation.source.parent/'rootfs-component-build-request.json',
        update.encoded({'component_request':{'catalog_fingerprint':update.overlay_fingerprint(catalog),
                                             'dependency_identities':[]}}))
    state={'components':{},'shared_dependency_groups':{},'revision':0,'catalog_fingerprint':update.overlay_fingerprint(catalog)}
    state_path=installation.state/'components/installed-state.json'
    write(state_path,update.encoded(state))
    write(candidate/'config/product/inference-fleet-presets.json',update.encoded(after))
    result=installation.prepare_startup(candidate,control)
    assert result['status']=='prepared' and result['changed_files']==1
    request=update.read_json(control/'startup.json')
    bundle=installation.control/'bundles'/request['request_id']
    plan=update.read_json(bundle/'manifest.json')
    assert [row['path'] for row in plan['changes']]==['config/product/inference-fleet-presets.json']
    assert plan['catalog_overlay']['receipt']['added_component_ids']==[]
    assert plan['catalog_overlay']['receipt']['added_preset_ids']==['local.test-adoption']
    installation.apply(bundle,result['manifest_sha256'])
    assert update.read_json(installed_config)==after
    assert update.read_json(state_path)['catalog_fingerprint']==state['catalog_fingerprint']
    installation.rollback(bundle,result['manifest_sha256'])
    assert update.read_json(installed_config)==before and update.read_json(state_path)==state


def test_normal_restart_prepares_existing_transaction_and_reuses_after_interruption(installed):
    installation, candidate, control = startup_fixture(installed)
    # Old build inputs stay installed; ordinary UI assets need no native build.
    write(candidate / 'native/windows_guardian/src/main.rs', b'new native source\n')
    write(candidate / 'pyproject.toml', (candidate / 'pyproject.toml').read_bytes() +
          b'\n[tool.setuptools.package-data]\nagent_rocko=["ui/*.js"]\n')
    change(candidate)
    result = installation.prepare_startup(candidate, control)
    assert result['status'] == 'prepared'
    request = update.read_json(control / 'startup.json')
    bundle = installation.control / 'bundles' / request['request_id']
    pending = (control / 'pending.guard').read_bytes()
    (control / 'pending.guard').unlink()  # power loss before native consumes it
    assert installation.prepare_startup(candidate, control)['recovered_preparation']
    assert (control / 'pending.guard').read_bytes() == pending
    installation.apply(bundle, result['manifest_sha256'])
    assert verify_source_update(installation.record, installation.build_id(), installation.control) == result['manifest_sha256']
    assert (installation.site / 'agent_rocko/ui/app.js').read_bytes() == b'const answer = 2;\n'
    assert (installation.source / 'native/windows_guardian/src/main.rs').read_bytes() == b'fixed dependency input\n'
    (control / 'pending.guard').unlink()
    write(control / 'results' / (request['request_id'] + '.guard'), pending + b'status\tcompleted\n')
    assert installation.prepare_startup(candidate, control)['status'] == 'previously_completed'


def test_failed_restart_never_retries_unchanged_bad_source_but_next_edit_is_detected(installed):
    installation, candidate, control = startup_fixture(installed)
    original = snapshot(installation)
    change(candidate)
    result = installation.prepare_startup(candidate, control)
    request = update.read_json(control / 'startup.json')
    installation.apply(installation.control / 'bundles' / request['request_id'], result['manifest_sha256'])
    installation.rollback(installation.control / 'bundles' / request['request_id'], result['manifest_sha256'])
    pending = (control / 'pending.guard').read_bytes()
    (control / 'pending.guard').unlink()
    write(control / 'results' / (request['request_id'] + '.guard'), pending + b'status\trolled_back\n')
    assert snapshot(installation) == original
    assert installation.prepare_startup(candidate, control)['status'] == 'previously_rolled_back'
    assert not (control / 'pending.guard').exists()
    write(candidate / 'src/agent_rocko/ui/app.js', b'const answer = 3;\n')
    assert installation.prepare_startup(candidate, control)['status'] == 'prepared'


def test_unchanged_checkout_does_not_revert_a_separately_reviewed_candidate(installed):
    installation, candidate, control = startup_fixture(installed)
    assert installation.prepare_startup(candidate, control)['status'] == 'unchanged'
    reviewed = candidate.parent / 'reviewed'
    shutil.copytree(candidate, reviewed)
    write(reviewed / 'src/agent_rocko/ui/app.js', b'const reviewed = true;\n')
    bundle = candidate.parent / 'reviewed-bundle'
    revision = installation.prepare(reviewed, bundle)
    installation.apply(bundle, revision)
    assert installation.prepare_startup(candidate, control)['status'] == 'unchanged'
    assert (installation.site / 'agent_rocko/ui/app.js').read_bytes() == b'const reviewed = true;\n'
    # Moving the entire portable directory does not invalidate the observation.
    moved = candidate.parent / 'moved checkout'
    candidate.rename(moved)
    assert installation.prepare_startup(moved, control)['status'] == 'unchanged'


def test_startup_does_not_install_changed_dependencies(installed):
    installation, candidate, control = startup_fixture(installed)
    change(candidate)
    write(candidate / 'pyproject.toml', (candidate / 'pyproject.toml').read_bytes().replace(
        b'dependencies=[]', b'dependencies=["new-library==2"]'))
    before = snapshot(installation)
    with pytest.raises(ValueError, match='Dependency/build input changed'):
        installation.prepare_startup(candidate, control)
    assert snapshot(installation) == before
    assert not control.exists()


BUILD_PYPROJECT = b'''[build-system]
requires = ["setuptools==80.9.0"]
build-backend = "setuptools.build_meta"

[project]
name = "agent-rocko"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["PyYAML==6.0.3"]

[tool.setuptools.packages.find]
where = ["src"]

[tool.setuptools.package-data]
agent_rocko = ["ui/*.js"]

[tool.setuptools.data-files]
"agent_rocko_requirements" = ["packaging/linux/requirements/*.lock"]

[tool.agent-rocko.verification]
focused = "python -m pytest tests/foundation/test_a.py tests/foundation/test_b.py"

[tool.pytest.ini_options]
testpaths = ["tests"]

[tool.ruff.lint.per-file-ignores]
"tests/**/*.py" = ["E402"]
'''


def build_input_fixture(installed):
    installation, candidate, control = startup_fixture(installed)
    for base in (installation.source, candidate):
        write(base / 'pyproject.toml', BUILD_PYPROJECT)
    return installation, candidate, control


@pytest.mark.parametrize('old, new', [
    (b'tests/foundation/test_a.py tests/foundation/test_b.py', b'tests/foundation/test_a.py'),  # F14
    (b'testpaths = ["tests"]', b'testpaths = ["tests", "more"]'),
    (b'"tests/**/*.py" = ["E402"]', b'"tests/**/*.py" = ["E402", "E501"]'),
    (b'agent_rocko = ["ui/*.js"]', b'agent_rocko = ["ui/*.js", "ui/*.css"]'),
])
def test_startup_accepts_pyproject_edits_that_no_build_reads(installed, old, new):
    installation, candidate, control = build_input_fixture(installed)
    write(candidate / 'pyproject.toml', BUILD_PYPROJECT.replace(old, new))
    change(candidate)
    assert installation.prepare_startup(candidate, control)['status'] == 'prepared'


@pytest.mark.parametrize('old, new', [
    (b'dependencies = ["PyYAML==6.0.3"]', b'dependencies = ["PyYAML==6.0.4"]'),
    (b'requires-python = ">=3.11"', b'requires-python = ">=3.12"'),
    (b'version = "0.1.0"', b'version = "0.1.1"'),
    (b'requires = ["setuptools==80.9.0"]', b'requires = ["setuptools==81.0.0"]'),
    (b'where = ["src"]', b'where = ["src", "extra"]'),
    (b'"agent_rocko_requirements" = ["packaging/linux/requirements/*.lock"]', b'"agent_rocko_requirements" = []'),
    (b'[tool.agent-rocko.verification]', b'[tool.distutils.egg_info]\ntag_build = "x"\n\n[tool.agent-rocko.verification]'),
])
def test_startup_still_refuses_pyproject_build_input_changes(installed, old, new):
    installation, candidate, control = build_input_fixture(installed)
    write(candidate / 'pyproject.toml', BUILD_PYPROJECT.replace(old, new))
    change(candidate)
    before = snapshot(installation)
    with pytest.raises(ValueError, match='Dependency/build input changed: pyproject.toml'):
        installation.prepare_startup(candidate, control)
    assert snapshot(installation) == before
    assert not control.exists()


@pytest.mark.parametrize('broken', ['candidate', 'installed'])
def test_startup_refuses_a_pyproject_that_cannot_be_parsed(installed, broken):
    installation, candidate, control = build_input_fixture(installed)
    target = candidate if broken == 'candidate' else installation.source
    write(target / 'pyproject.toml', BUILD_PYPROJECT + b'\n[project\n')
    change(candidate)
    before = snapshot(installation)
    with pytest.raises(ValueError, match='Cannot read the build inputs'):
        installation.prepare_startup(candidate, control)
    assert snapshot(installation) == before


def test_reviewed_candidate_still_needs_the_exact_pyproject(installed):
    installation, candidate, _ = build_input_fixture(installed)
    write(candidate / 'pyproject.toml', BUILD_PYPROJECT.replace(
        b'tests/foundation/test_a.py tests/foundation/test_b.py', b'tests/foundation/test_a.py'))
    change(candidate)
    with pytest.raises(ValueError, match='Dependency/build input changed: pyproject.toml'):
        installation.prepare(candidate, candidate.parent / 'reviewed-bundle')


@pytest.mark.parametrize('data, line, words', [
    (b'x = 1\n\0y = 2\n', 2, 'contains a NUL byte'),
    (b'x = 1\ndef broken(:\n    pass\n', 2, 'invalid syntax'),
    (b'x = 1\ny = "\xff"\n', 2, 'not valid UTF-8'),
])
def test_startup_refuses_server_python_that_cannot_compile_and_installs_nothing(installed, data, line, words):
    installation, candidate, control = startup_fixture(installed)
    change(candidate)
    write(candidate / 'src/agent_rocko/half_saved.py', data)
    before = snapshot(installation)
    with pytest.raises(ValueError, match='Python source does not compile') as refused:
        installation.prepare_startup(candidate, control)
    assert f'src/agent_rocko/half_saved.py line {line}: {words}' in str(refused.value)
    assert 'src/agent_rocko/new.py' not in str(refused.value)
    assert snapshot(installation) == before
    assert not (control / 'pending.guard').exists() and not (installation.control / 'bundles').exists()
    bundle = candidate.parent / 'reviewed-bundle'
    with pytest.raises(ValueError, match='half_saved.py line'):
        installation.prepare(candidate, bundle)
    assert not bundle.exists()


def test_compile_refusal_names_a_bounded_number_of_files(installed):
    installation, candidate, control = startup_fixture(installed)
    for index in range(7):
        write(candidate / f'src/agent_rocko/bad{index}.py', b'def broken(:\n')
    with pytest.raises(ValueError) as refused:
        installation.prepare_startup(candidate, control)
    message = str(refused.value)
    assert message.count(' line 1: ') == 5 and '; and 2 more.' in message and len(message) < 1024


def test_compilable_update_is_accepted_and_only_server_python_is_checked(installed):
    import warnings
    installation, candidate, control = startup_fixture(installed)
    change(candidate)
    # A BOM and a SyntaxWarning (invalid escape) are importable; warnings-as-errors must not refuse them.
    write(candidate / 'src/agent_rocko/warned.py', b'\xef\xbb\xbfpattern = "\\d+"\n')
    # Not a server module: a template under contracts/ is installed but never imported by the server.
    write(candidate / 'contracts/foundation/template.py', b'def {{ name }}(:\n')
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        result = installation.prepare_startup(candidate, control)
    assert result['status'] == 'prepared'
    request = update.read_json(control / 'startup.json')
    installation.apply(installation.control / 'bundles' / request['request_id'], result['manifest_sha256'])
    assert (installation.site / 'agent_rocko/warned.py').read_bytes().endswith(b'pattern = "\\d+"\n')
    assert (installation.prefix / 'agent_rocko_contracts/foundation/template.py').is_file()


def test_apply_refuses_a_bundle_prepared_without_the_compile_check(installed, monkeypatch):
    installation, candidate, bundle = installed
    change(candidate)
    write(candidate / 'src/agent_rocko/new.py', b'new = True\n\0')
    with monkeypatch.context() as older_helper:
        older_helper.setattr(update, 'require_compilable_python', lambda root, changes: None)
        revision = installation.prepare(candidate, bundle)
    before = snapshot(installation)
    with pytest.raises(ValueError, match='src/agent_rocko/new.py line 2: contains a NUL byte'):
        installation.apply(bundle, revision)
    assert snapshot(installation) == before
    assert not installation.pending.exists() and not (installation.control / revision).exists()
    # The guardian's rollback after a refused apply finds nothing to undo.
    assert installation.rollback(bundle, revision)['already_at_original'] is True


def coded(declaration):
    newline, accent = bytes([10]), bytes([0xe9])
    return declaration + newline + b'x = "' + accent + b'"' + newline


def test_a_coding_line_is_honoured_as_the_importer_reads_it(installed):
    installation, candidate, control = startup_fixture(installed)
    write(candidate / 'src/agent_rocko/declared.py', coded(b'# coding: ascii'))
    with pytest.raises(ValueError, match='src/agent_rocko/declared.py line 2: not valid ascii'):
        installation.prepare_startup(candidate, control)
    write(candidate / 'src/agent_rocko/declared.py', coded(b'# coding: no-such-codec'))
    with pytest.raises(ValueError, match='unknown encoding') as refused:
        installation.prepare_startup(candidate, control)
    assert 'src/agent_rocko/declared.py line ' in str(refused.value)
    write(candidate / 'src/agent_rocko/declared.py', coded(b'# -*- coding: latin-1 -*-'))
    assert installation.prepare_startup(candidate, control)['status'] == 'prepared'

def test_two_switches_publish_matching_checkout_and_first_later_edit_syncs(installed):
    installation, candidate, control = startup_fixture(installed)
    installation.prepare_startup(candidate, control)
    old = (control / 'startup.json').read_bytes()
    prior_build = 'build-' + 'b' * 64
    installation.marker.write_text(prior_build)  # First switch left the original baseline.
    name = 'src/agent_rocko/remove.py'
    (candidate / name).unlink()
    with pytest.raises(update.CheckoutConflict):
        installation.prepare_startup(candidate, control)
    # The rebuilt image ships the checkout edit. Its mirror, package and RECORD agree.
    for path in installation.targets(name):
        path.unlink()
    with installation.record.open(newline='') as stream:
        rows = [row for row in csv.reader(stream) if row[0] != 'agent_rocko/remove.py']
    with installation.record.open('w', newline='') as stream:
        csv.writer(stream).writerows(rows)
    current = 'build-' + 'c' * 64
    installation.marker.write_text(current)
    write(control.parent / 'last-transaction.guard',
          f'AGENT_ROCKO_GUARDIAN_JOURNAL\t1\nprior_build_id\t{prior_build}\ncandidate_build_id\t{current}\nphase\tactivated\n'.encode())
    assert update.read_json(control / 'startup.json')['checkout_build_id'] not in (prior_build, current)
    result = installation.prepare_startup(candidate, control, switch_id='1'*64)
    assert result['status'] == 'switch_baseline_prepared'
    assert (control / 'startup.json').read_bytes() == old
    assert not (control / 'pending.guard').exists()
    staged = control / ('baseline-' + '1'*64 + '.json')
    saved = staged.read_bytes()
    write(candidate / 'src/agent_rocko/ui/app.js', b'const afterSwitch = true;\n')
    assert installation.prepare_startup(candidate, control, switch_id='1'*64)['status'] == 'switch_baseline_prepared'
    assert staged.read_bytes() == saved
    staged.replace(control / 'startup.json')  # guardian accepts at ready
    assert update.read_json(control / 'startup.json')['checkout_build_id'] == installation.build_id()
    assert installation.prepare_startup(candidate, control)['status'] == 'prepared'


@pytest.mark.parametrize('condition', ['fresh', 'absent', 'installed', 'dependent', 'installing', 'sdk', 'transaction'])
def test_catalog_edit_protects_installed_and_pending_dependency_closure(installed, condition):
    from agent_rocko.optional_components import OptionalComponentStateAuthority, load_optional_component_catalog
    installation, candidate, control = startup_fixture(installed)
    catalog = load_optional_component_catalog(ROOT / 'config/product/optional-components.json')
    dependent = next(row for row in catalog['components'] if row['id'] == 'cli.grok')
    dependent['depends_on'] = ['cli.codex']
    name = 'config/product/optional-components.json'
    for base in (installation.source, candidate):
        write(base / name, update.encoded(catalog))
        write(base / 'config/product/inference-fleet-presets.json', (ROOT/'config/product/inference-fleet-presets.json').read_bytes())
    target = installation.targets(name)[-1]
    write(target, update.encoded(catalog))
    with installation.record.open('a', newline='') as stream:
        csv.writer(stream).writerow([os.path.relpath(target,installation.site).replace(os.sep,'/'),
            'sha256='+base64.urlsafe_b64encode(hashlib.sha256(target.read_bytes()).digest()).decode().rstrip('='),
            str(target.stat().st_size)])
    request = {'catalog_fingerprint':update.overlay_fingerprint(catalog), 'dependency_identities':[]}
    write(installation.source.parent / 'rootfs-component-build-request.json', update.encoded({'component_request':request}))
    authority = OptionalComponentStateAuthority(installation.state, catalog=catalog)
    if condition in {'absent', 'installed', 'dependent', 'installing'}:
        authority.record_component_state('cli.grok' if condition == 'dependent' else 'cli.codex',
            status='installed' if condition == 'dependent' else condition, expected_revision=0,
            installed_version='1.0' if condition in ('dependent', 'installed') else None)
    if condition == 'sdk':
        write(installation.state / 'component-updates/runtimes/cli.codex-sdk/active.json', update.encoded({'current':{}}))
    if condition == 'transaction':
        write(installation.state / 'components/transactions/tx-one.json',
              update.encoded({'phase':'prepared','steps':[{'id':'cli.grok','category':'component'}]}))
    after = json.loads(json.dumps(catalog))
    next(row for row in after['components'] if row['id'] == 'cli.codex')['description'] += ' Updated.'
    write(candidate / name, update.encoded(after))
    if condition not in ('absent','fresh'):
        with pytest.raises(update.CheckoutRefusal, match='cli.codex.*new image'):
            installation.prepare_startup(candidate, control)
        assert update.read_json(target) == catalog
        return
    result = installation.prepare_startup(candidate, control)
    observed = update.read_json(control / 'startup.json')
    bundle = installation.control / 'bundles' / observed['request_id']
    installation.apply(bundle, result['manifest_sha256'])
    from agent_rocko.optional_components import OptionalComponentPlanner
    live = OptionalComponentStateAuthority(installation.state, catalog=update.read_json(target))
    state = live.observe()
    assert state['catalog_changed'] is False
    assert OptionalComponentPlanner(live.catalog).plan(['cli.codex'], state=state)['catalog_fingerprint'] == live.catalog_fingerprint
    receipt = update.read_json(installation.state / 'components/catalog-overlay.json')
    assert update.catalog_overlay_base(after, request, receipt) == catalog
    installation.rollback(bundle, result['manifest_sha256'])
    assert update.read_json(target) == catalog
    assert authority.path.exists() == (condition == 'absent')


def test_refusal_exit_allows_launch_only_for_healthy_installed_source(installed, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    installation, candidate, control = startup_fixture(installed)
    write(candidate / 'pyproject.toml', b'[project]\nname="new-build"\n')
    monkeypatch.setenv('AGENT_ROCKO_STARTUP_CONTROL', str(control))
    monkeypatch.setenv('AGENT_ROCKO_STARTUP_SOURCE', str(candidate))
    monkeypatch.setattr(__import__('sys'), 'argv', ['worker', 'prepare-startup'])
    monkeypatch.setattr(update, 'sys', SimpleNamespace(platform='linux',flags=SimpleNamespace(isolated=True),
        argv=['worker','prepare-startup'],stderr=__import__('sys').stderr))
    monkeypatch.setattr(update.os, 'geteuid', lambda:0, raising=False)
    monkeypatch.setattr(update, 'Installation', lambda:installation)
    monkeypatch.setattr(installation, 'stopped', nullcontext)
    monkeypatch.setattr(update, '_TRACE_STARTUP', False)
    with pytest.raises(SystemExit) as refused:
        update.main()
    assert refused.value.code == 3
    message = update.read_json(control / 'retained-differences.json')['startup_refusal']
    assert 'Running the installed version' in message and 'pyproject.toml' in message and 'new image' in message
    assert not (control / 'pending.guard').exists()
    write(installation.site / 'agent_rocko/ui/app.js', b'unexpected')
    with pytest.raises(ValueError, match='Installed source/package disagree'):
        update.main()
    write(installation.pending, b'{}')
    with pytest.raises(ValueError, match='requires recovery'):
        update.main()


def test_scoped_catalog_guard_agrees_with_release_selection_and_state(installed):
    from agent_rocko.optional_components import load_optional_component_catalog
    from agent_rocko.optional_release_scopes import OptionalReleaseScopes
    from tests.foundation.test_optional_release_scopes import release_fixture
    installation, _, _ = installed
    scopes = OptionalReleaseScopes(installation.state, installation.state/'base', catalog=load_optional_component_catalog())
    release, lock, *_ = release_fixture()
    key = release['component_id']
    scope = scopes.prepare(release, lock)
    assert scopes.selected(key) is None and installation.protected_release_scopes() == set()
    value = {'scope_id':scope, 'component_id':key, 'selected_at_ns':1}
    scopes.store.create('selected-'+key, value, document_schema='components.selected-release',
                        document_schema_version=1, command_id='select-scope')
    assert scopes.selected(key)['scope_id'] == scope and installation.protected_release_scopes() == {key}
    scopes.store.save('selected-'+key, {**value,'scope_id':None}, expected_revision=1, command_id='clear-scope')
    authority = scopes.authority(scope)
    state = authority.record_component_state(key, status='installed', installed_version='1.0', expected_revision=0)
    assert scopes.selected(key) is None and installation.protected_release_scopes() == {key}
    authority.record_component_state(key, status='absent', expected_revision=state['revision'])
    assert installation.protected_release_scopes() == set()
    write(authority.root/'transactions/tx-scope.json',
          update.encoded({'phase':'prepared','steps':[{'id':key,'category':'component'}]}))
    assert installation.protected_release_scopes() == {key}


@pytest.mark.parametrize('invalid', ['catalog','preset','pack'])
def test_product_validators_reject_invalid_checkout_documents(invalid):
    catalog = update.read_json(ROOT/'config/product/optional-components.json')
    presets = update.read_json(ROOT/'config/product/inference-fleet-presets.json')
    packs = []
    if invalid == 'catalog':
        catalog['components'][0]['default_installed'] = 'no'
    elif invalid == 'preset':
        component = presets['presets'][0]['component_ids'][0]
        next(r for r in catalog['components'] if r['id']==component)['capabilities'].append('test.unlisted')
    else:
        packs.append({'entry_id':catalog['components'][0]['id']})
    with pytest.raises(update.CheckoutRefusal, match='Correct the optional catalog'):
        update.Installation.validate_catalog_documents(catalog,presets,packs)


def test_deferred_policy_check_returns_to_normal_record_and_receipt_verification(installed):
    installation, candidate, control = startup_fixture(installed)
    write(candidate/'pyproject.toml', b'[project]\nname="requires-new-image"\n')
    with pytest.raises(update.CheckoutRefusal) as refused:
        installation.prepare_startup(candidate, control)
    installation.record_refusal(control, refused.value)
    assert verify_record(installation.record, installation.prefix, defer_component_payloads=True)['verified_files'] == 4
    write(installation.control/'active.json', update.encoded({'base_build_id':installation.build_id(),'record_sha256':'0'*64}))
    with pytest.raises(ValueError, match='source update receipt'):
        verify_source_update(installation.record, installation.build_id(), installation.control)


def _trace_hashing(monkeypatch):
    hashed, walked = [], []
    real_digest, real_inventory = update.digest, update.inventory

    def digest(path):
        hashed.append(Path(path).as_posix())
        return real_digest(path)

    def inventory(root, directory, **options):
        walked.append(directory)
        return real_inventory(root, directory, **options)

    monkeypatch.setattr(update, 'digest', digest)
    monkeypatch.setattr(update, 'inventory', inventory)
    return hashed, walked


@pytest.mark.parametrize('refused', ['pyproject', 'graph', 'catalog'])
def test_startup_policy_refusal_precedes_any_tree_hashing(installed, monkeypatch, refused):
    installation, candidate, control = startup_fixture(installed)
    change(candidate)
    if refused == 'pyproject':
        write(candidate / 'pyproject.toml', b'[project]\nname="requires-new-image"\n')
        match = 'Dependency/build input changed: pyproject.toml'
    elif refused == 'graph':
        write(candidate / 'config/product/shared-python-graph.json', b'changed graph\n')
        match = 'Dependency/build input changed: config/product/shared-python-graph.json'
    else:
        write(candidate / 'config/product/optional-components.json', b'changed catalog\n')
        match = 'needs a new image'

        def adoption(_candidate, *, source_revision):
            raise update.CheckoutRefusal('optional-components.json needs a new image.')
        monkeypatch.setattr(installation, 'catalog_adoption', adoption)
    hashed, walked = _trace_hashing(monkeypatch)
    with pytest.raises(update.CheckoutRefusal, match=match):
        installation.prepare_startup(candidate, control)
    assert walked == []
    trees = ('/packaging/', '/native/', '/src/', '/contracts/', '/engines/')
    assert not [path for path in hashed if any(tree in path for tree in trees)]


def test_plan_hashes_each_sealed_host_input_once(installed, monkeypatch):
    installation, candidate, bundle = installed
    change(candidate)
    hashed, walked = _trace_hashing(monkeypatch)
    plan = installation.plan(candidate)
    host = [path for path in hashed if '/packaging/' in path or '/native/' in path]
    installed_host = [path for path in host if path.startswith(installation.source.as_posix())]
    assert sorted(installed_host) == sorted(set(installed_host)) and len(installed_host) == 3
    for name in ('packaging/linux/requirements/core.lock', 'packaging/windows/start.ps1',
                 'native/windows_guardian/src/main.rs'):
        assert plan['dependencies'][name] == update.digest(installation.source / name)
    assert walked.count('native') == 2  # installed and candidate inventories, no second pass


def test_unchanged_startup_skips_host_inputs_and_changed_startup_seals_them(installed, monkeypatch):
    installation, candidate, _control = startup_fixture(installed)
    _hashed, walked = _trace_hashing(monkeypatch)
    plan = installation.plan(candidate, local_checkout=True, allow_empty=True, checkout_observation={})
    assert plan['changes'] == [] and not {'packaging/linux', 'packaging/windows', 'native'} & set(walked)
    change(candidate)
    walked.clear()
    plan = installation.plan(candidate, local_checkout=True, allow_empty=True, checkout_observation={})
    assert walked.count('native') == 1
    assert plan['dependencies']['native/windows_guardian/src/main.rs'] == update.digest(
        installation.source / 'native/windows_guardian/src/main.rs')


@pytest.mark.parametrize('tampered', [None, 'source', 'package', 'contract'])
def test_parallel_installed_checkout_verification_detects_each_tampered_side(installed, tampered):
    installation, _candidate, _control = installed
    for index in range(40):
        name = f'src/agent_rocko/many/m{index}.py'
        data = f'value = {index}\n'.encode()
        write(installation.source / name, data)
        target = installation.site / name[4:]
        write(target, data)
        sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')
        with installation.record.open('a', newline='') as stream:
            csv.writer(stream).writerow([os.path.relpath(target, installation.site).replace(os.sep, '/'),
                                         'sha256=' + sha, str(len(data))])
    if tampered is None:
        installation.verify_installed_checkout()
        return
    path, name = {
        'source': (installation.source / 'src/agent_rocko/many/m31.py', 'm31.py'),
        'package': (installation.site / 'agent_rocko/many/m7.py', 'm7.py'),
        'contract': (installation.prefix / 'agent_rocko_contracts/foundation/example.json', 'example.json'),
    }[tampered]
    path.write_bytes(path.read_bytes() + b'# tampered\n')
    # The message names the path with the platform's separator.
    with pytest.raises(ValueError, match=r'Installed source/package disagree: .*[\\/]' + name.replace('.', r'\.') + '$'):
        installation.verify_installed_checkout()
