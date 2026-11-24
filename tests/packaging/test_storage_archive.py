"""A model root subset must never omit other root-disk content from backup."""
import json
from pathlib import Path

import pytest

from agent_rocko import runtime_storage, storage_archive


def configuration(roots):
    return {'schema': 1, 'volume_id': 'a' * 32,
        'filesystem_uuid': '01234567-89ab-cdef-0123-456789abcdef', 'roots': roots}


def test_model_subset_excludes_only_configured_roots_and_their_retained_originals():
    excluded = storage_archive.archive_exclusions(model=configuration(['models']))
    assert excluded == ['--exclude=var/lib/agent-rocko/models',
        '--exclude=var/lib/agent-rocko/models.pre-model-volume-*']
    assert not any('content' in value for value in excluded)


def test_runtime_exclusions_use_only_the_declared_roots():
    config = {**configuration(['releases']), 'kind': 'runtimes'}
    assert storage_archive.archive_exclusions(runtime=config) == [
        '--exclude=var/lib/agent-rocko/component-updates/releases',
        '--exclude=var/lib/agent-rocko/component-updates/releases.pre-runtime-volume-*']


def test_absent_storage_has_no_external_exclusions_and_keeps_all_state_operands(tmp_path):
    args = storage_archive.persistent_archive_arguments(tmp_path)
    assert not any(value.startswith('--exclude') for value in args)
    assert args[-3:] == ['var/lib/agent-rocko', 'var/cache/agent-rocko', 'var/log/agent-rocko']


@pytest.mark.parametrize('kind', ['model', 'runtime'])
def test_present_bad_configuration_or_migration_fence_refuses_archive(tmp_path, kind):
    config = tmp_path / (kind + '-storage.json')
    config.write_text('{}')
    with pytest.raises(ValueError):
        storage_archive.persistent_archive_arguments(tmp_path)
    config.unlink()
    (tmp_path / (kind + '-storage-migration.json')).write_text('{}')
    with pytest.raises(ValueError, match='complete .* storage migration'):
        storage_archive.persistent_archive_arguments(tmp_path)


def test_archive_model_target_policy_matches_existing_model_volume_helper():
    import importlib.util
    path = Path(__file__).resolve().parents[2] / 'packaging/linux/model_volume.py'
    spec = importlib.util.spec_from_file_location('model_volume_for_archive_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.TARGETS == runtime_storage.MODEL_STORAGE_TARGETS
    config = configuration(['models', 'content'])
    assert storage_archive.archive_exclusions(model=config) == module.archive_arguments(config)


def test_model_config_is_read_and_not_inferred_from_its_presence(tmp_path):
    (tmp_path / 'model-storage.json').write_text(json.dumps(configuration(['models'])))
    args = storage_archive.persistent_archive_arguments(tmp_path)
    assert '--exclude=var/lib/agent-rocko/models' in args
    assert '--exclude=var/lib/agent-rocko/content' not in args


def test_guardian_embedded_archive_policy_executes_without_installed_app_imports(tmp_path):
    root = Path(__file__).resolve().parents[2]
    names = ['source_tree_identity.py', 'runtime_storage.py', 'storage_archive.py']
    code = '\n'.join((root / 'src/agent_rocko' / name).read_text() for name in names)
    scope = {'__name__': '_guardian_archive_policy'}
    exec(compile(code, '<guardian archive helper>', 'exec'), scope)
    (tmp_path / 'model-storage.json').write_text(json.dumps(configuration(['models'])))
    args = scope['persistent_archive_arguments'](tmp_path)
    assert '--exclude=var/lib/agent-rocko/models' in args
    assert '--exclude=var/lib/agent-rocko/content' not in args
    guardian = (root / 'native/windows_guardian/src/main.rs').read_text()
    archive = guardian.split('fn persistent_archive_code', 1)[1].split('fn ', 1)[0]
    assert all(name in archive for name in names)
    operation = guardian.split('fn archive_wsl_persistent_state', 1)[1].split('fn ', 1)[0]
    assert 'let script = persistent_archive_code();' in operation
    assert 'if test -f' not in archive and '--exclude=' not in archive


def test_runtime_archive_requires_matching_windows_and_linux_owner(tmp_path):
    config = {**configuration(['releases']), 'kind': 'runtimes'}
    expected = config['volume_id'] + ':' + config['filesystem_uuid']
    with pytest.raises(ValueError, match='metadata is missing'):
        storage_archive.validate_archive_runtime_owner(expected, tmp_path)
    storage_archive.validate_archive_runtime_owner('unconfigured', tmp_path)
    (tmp_path / 'runtime-storage.json').write_text(json.dumps(config))
    for wrong in ('', None, 'b' * 32 + ':' + config['filesystem_uuid']):
        with pytest.raises(ValueError, match='ownership differ'):
            storage_archive.validate_archive_runtime_owner(wrong, tmp_path)
    storage_archive.validate_archive_runtime_owner(expected, tmp_path)
