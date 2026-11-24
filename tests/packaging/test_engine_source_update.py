"""Real small source transactions preserve immutable libraries and recover engines."""
import base64
import csv
import hashlib
import io
import json
import shutil

import pytest

from agent_rocko.source_tree_identity import _tree_digest
from tests.packaging.test_application_source_update import installed, update, write, snapshot, startup_fixture  # noqa: F401 -- fixture


@pytest.fixture
def engine_install(request):
    installation, candidate, bundle = request.getfixturevalue('installed')
    name = 'src/agent_rocko/mixed_rootfs_runtime.py'
    code = b'BUNDLED_SOURCE_RECEIPT_SCHEMA = 1\n'
    write(installation.source / name, code)
    write(candidate / name, code)
    target = installation.site / name[4:]
    write(target, code)
    owned = installation.records()
    owned[target] = ['agent_rocko/mixed_rootfs_runtime.py', 'sha256=' +
        base64.urlsafe_b64encode(hashlib.sha256(code).digest()).decode().rstrip('='), str(len(code))]
    output = io.StringIO(newline='')
    csv.writer(output, lineterminator='\n').writerows(owned[path] for path in sorted(owned))
    installation.record.write_text(output.getvalue(), encoding='utf-8', newline='')
    relative = 'engines/tts_server/server/worker.py'
    write(installation.source / relative, b'answer = 1\n')
    write(candidate / relative, b'answer = 1\n')
    identity = {'entry_id': 'tts.core', 'kind': 'bundled_source', 'source': 'engines/tts_server',
        'sha256': _tree_digest(installation.source / 'engines/tts_server')}
    metadata = installation.prefix / 'share/agent-rocko/rootfs-component-build-request.json'
    write(metadata, json.dumps({'component_request': {'dependency_identities': [identity]}}).encode())
    return installation, candidate, bundle, relative, metadata


def apply_engine(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    write(candidate / relative, b'answer = 2\n')
    revision = installation.prepare(candidate, bundle)
    result = installation.apply(bundle, revision)
    return result, revision


def test_engine_update_changes_only_source_and_receipt_not_package_record_or_image(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    record, immutable = installation.record.read_bytes(), metadata.read_bytes()
    result, _ = apply_engine(engine_install)
    assert (installation.source / relative).read_bytes() == b'answer = 2\n'
    assert installation.record.read_bytes() == record
    assert metadata.read_bytes() == immutable
    assert result['dependency_install_performed'] is False and result['rootfs_export_performed'] is False
    assert result['bundled_source_overrides'][0]['current_sha256'] == _tree_digest(installation.source / 'engines/tts_server')
    assert installation.engine_metadata()['digests']['tts.core'] == result['bundled_source_overrides'][0]['current_sha256']


def test_src_only_followup_carries_engine_receipt_and_can_roll_back(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    previous, _ = apply_engine(engine_install)
    shutil.rmtree(candidate / 'engines')
    write(candidate / 'src/agent_rocko/__init__.py', b'answer = 3\n')
    followup = bundle.parent / 'src-followup'
    revision = installation.prepare(candidate, followup)
    current = installation.apply(followup, revision)
    assert current['bundled_source_overrides'] == previous['bundled_source_overrides']
    installation.engine_metadata()
    installation.rollback(followup, revision)
    assert update.read_json(installation.control / 'active.json') == previous
    installation.engine_metadata()


def test_engine_rollback_restores_original_files_and_receipt(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    before = snapshot(installation)
    _, revision = apply_engine(engine_install)
    installation.rollback(bundle, revision)
    assert snapshot(installation) == before
    assert installation.engine_metadata()['digests']['tts.core'] == _tree_digest(installation.source / 'engines/tts_server')
    assert not (installation.control / 'active.json').exists()


def test_interrupted_engine_write_recovers_the_exact_original_state(engine_install, monkeypatch):
    installation, candidate, bundle, relative, metadata = engine_install
    before = snapshot(installation)
    write(candidate / relative, b'answer = 2\n')
    revision = installation.prepare(candidate, bundle)
    atomic = update.atomic

    def interrupted(path, payload, *args, **kwargs):
        result = atomic(path, payload, *args, **kwargs)
        if path == installation.source / relative:
            raise KeyboardInterrupt('Simulated process interruption after an engine write')
        return result

    with monkeypatch.context() as patch:
        patch.setattr(update, 'atomic', interrupted)
        with pytest.raises(KeyboardInterrupt):
            installation.apply(bundle, revision)
    assert installation.pending.exists()
    installation.recover()
    assert snapshot(installation) == before
    assert not installation.pending.exists()
    installation.engine_metadata()


def test_engine_tamper_after_preparation_is_refused_before_update(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    write(candidate / relative, b'answer = 2\n')
    revision = installation.prepare(candidate, bundle)
    write(installation.source / relative, b'unapproved = True\n')
    before = snapshot(installation)
    with pytest.raises(ValueError, match='Update base changed'):
        installation.apply(bundle, revision)
    assert snapshot(installation) == before
    assert not installation.pending.exists()


def test_new_engine_update_requires_receipt_aware_after_state(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    write(candidate / relative, b'answer = 2\n')
    write(candidate / 'src/agent_rocko/mixed_rootfs_runtime.py', b'old_verifier = True\n')
    before = snapshot(installation)
    with pytest.raises(ValueError, match='receipt-aware'):
        installation.prepare(candidate, bundle)
    assert snapshot(installation) == before


@pytest.mark.parametrize('name', ['requirements.txt', 'server/library.so', 'server/__pycache__/unsafe.py'])
def test_engine_dependency_native_and_generated_changes_are_refused(engine_install, name):
    installation, candidate, bundle, relative, metadata = engine_install
    with pytest.raises(ValueError, match='Engine source update'):
        installation.targets('engines/tts_server/' + name)


def test_operator_restart_applies_engine_and_app_as_one_small_transaction(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    installation, candidate, control = startup_fixture((installation, candidate, bundle))
    assert installation.prepare_startup(candidate, control)['status'] == 'unchanged'
    write(candidate / relative, b'answer = 2\n')
    write(candidate / 'src/agent_rocko/__init__.py', b'answer = 2\n')
    before = snapshot(installation)
    result = installation.prepare_startup(candidate, control)
    assert result['status'] == 'prepared' and snapshot(installation) == before
    staged = update.read_json(control / 'startup.json')
    prepared = installation.control / 'bundles' / staged['request_id']
    plan = update.read_json(prepared / 'manifest.json')
    assert {row['path'] for row in plan['changes']} == {relative, 'src/agent_rocko/__init__.py'}
    installation.apply(prepared, result['manifest_sha256'])
    assert (installation.source / relative).read_bytes() == b'answer = 2\n'
    assert (installation.site / 'agent_rocko/__init__.py').read_bytes() == b'answer = 2\n'
    installation.engine_metadata()


def test_operator_app_edit_retains_separately_reviewed_engine_update(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    installation, candidate, control = startup_fixture((installation, candidate, bundle))
    assert installation.prepare_startup(candidate, control)['status'] == 'unchanged'
    reviewed = candidate.parent / 'reviewed-engine-source'
    shutil.copytree(candidate, reviewed)
    write(reviewed / relative, b'answer = 2\n')
    revision = installation.prepare(reviewed, bundle)
    receipt = installation.apply(bundle, revision)
    write(candidate / 'src/agent_rocko/__init__.py', b'answer = 3\n')
    result = installation.prepare_startup(candidate, control)
    assert result['status'] == 'prepared'
    staged = update.read_json(control / 'startup.json')
    prepared = installation.control / 'bundles' / staged['request_id']
    plan = update.read_json(prepared / 'manifest.json')
    assert {row['path'] for row in plan['changes']} == {'src/agent_rocko/__init__.py'}
    installation.apply(prepared, result['manifest_sha256'])
    assert update.read_json(installation.control / 'active.json')['bundled_source_overrides'] == receipt['bundled_source_overrides']
    assert (installation.source / relative).read_bytes() == b'answer = 2\n'
    installation.engine_metadata()


def test_independent_operator_and_reviewed_engine_edits_refuse_the_entire_sync(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    installation, candidate, control = startup_fixture((installation, candidate, bundle))
    assert installation.prepare_startup(candidate, control)['status'] == 'unchanged'
    reviewed = candidate.parent / 'independent-engine-source'
    shutil.copytree(candidate, reviewed)
    write(reviewed / relative, b'answer = 2\n')
    revision = installation.prepare(reviewed, bundle)
    installation.apply(bundle, revision)
    write(candidate / relative, b'answer = 3\n')
    write(candidate / 'src/agent_rocko/__init__.py', b'answer = 3\n')
    before = snapshot(installation)
    with pytest.raises(update.CheckoutConflict, match='worker.py'):
        installation.prepare_startup(candidate, control)
    assert snapshot(installation) == before
    assert not (control / 'pending.guard').exists()


def test_stray_engine_output_defers_mixed_operator_changes_before_any_write(engine_install):
    installation, candidate, bundle, relative, metadata = engine_install
    installation, candidate, control = startup_fixture((installation, candidate, bundle))
    assert installation.prepare_startup(candidate, control)['status'] == 'unchanged'
    write(candidate / 'engines/tts_server/server/generated.log', b'temporary output\n')
    write(candidate / 'src/agent_rocko/__init__.py', b'answer = 3\n')
    before = snapshot(installation)
    with pytest.raises(ValueError, match='generated.log'):
        installation.prepare_startup(candidate, control)
    assert snapshot(installation) == before
    assert not (control / 'pending.guard').exists()
