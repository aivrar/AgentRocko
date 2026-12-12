import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f'packaging/linux/{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


volume = load('model_volume')
image = load('assert_model_free_image')


@pytest.fixture
def configuration():
    return {'schema': 1, 'volume_id': 'a' * 32,
            'filesystem_uuid': '01234567-89ab-cdef-0123-456789abcdef', 'roots': list(volume.TARGETS)}


@pytest.mark.parametrize('field,value', [('volume_id', '../../escape'), ('roots', ['credentials']),
                                       ('roots', ['models', 'models']), ('filesystem_uuid', 'bad')])
def test_unsafe_or_unknown_volume_roots_refused(configuration, field, value):
    configuration[field] = value
    with pytest.raises(ValueError):
        volume.validate(configuration)


def test_external_data_stays_outside_runtime_archive_even_when_unmounted(configuration):
    exclusions = volume.archive_arguments(configuration)
    assert '--exclude=var/lib/agent-rocko/models' in exclusions
    assert '--exclude=var/cache/agent-rocko/inference/vllm/huggingface' in exclusions
    assert all('credentials' not in item and 'projects' not in item for item in exclusions)


def test_absent_volume_refuses_without_creating_new_model_directories(tmp_path, configuration):
    missing = tmp_path / 'missing'
    with pytest.raises(ValueError, match='not mounted'):
        volume.verify_volume(configuration, missing)
    assert not missing.exists()


def test_wrong_filesystem_uuid_refuses_before_binding(tmp_path, monkeypatch, configuration):
    monkeypatch.setattr(volume.os.path, 'ismount', lambda path: True)
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout=json.dumps({'filesystems': [
            {'target': str(tmp_path), 'fstype': 'ext4', 'uuid': 'wrong'}]}))

    with pytest.raises(ValueError, match='identity differs'):
        volume.bind(configuration, tmp_path, run=run)
    assert len(calls) == 1 and calls[0][0] == 'findmnt'


def test_binding_preflights_every_root_before_first_mount(tmp_path, monkeypatch, configuration):
    root = tmp_path / 'volume'
    root.mkdir()
    targets = {}
    for key in configuration['roots']:
        (root / key).mkdir()
        targets[key] = tmp_path / 'installed' / key
    targets['downloads'].mkdir(parents=True)
    (targets['downloads'] / 'existing-weight').write_text('must survive')
    monkeypatch.setattr(volume, 'verify_volume', lambda *args: root)
    calls = []
    with pytest.raises(ValueError, match='migration required'):
        volume.bind(configuration, root, targets, lambda *args, **kwargs: calls.append(args))
    assert not calls
    assert (targets['downloads'] / 'existing-weight').read_text() == 'must survive'


def test_model_free_build_accepts_empty_scaffolding_but_refuses_weights(tmp_path):
    target = tmp_path / image.ROOTS[0] / 'hub/empty'
    target.mkdir(parents=True)
    assert image.verify(tmp_path)['model_storage_excluded']
    (target / 'model.gguf').write_bytes(b'weights')
    with pytest.raises(ValueError, match='model storage'):
        image.verify(tmp_path)
    assert (target / 'model.gguf').read_bytes() == b'weights'


def test_model_free_build_cannot_ship_a_machine_volume_binding(tmp_path):
    target = tmp_path / 'var/lib/agent-rocko/model-storage.json'
    target.parent.mkdir(parents=True)
    target.write_text('{}')
    with pytest.raises(ValueError, match='binding'):
        image.verify(tmp_path)


@pytest.mark.skipif(os.name == 'nt', reason='The runtime replacement uses GNU tar in Linux')
def test_guardian_archive_excludes_every_model_root_but_keeps_user_state(tmp_path):
    source = (ROOT / 'native/windows_guardian/src/main.rs').read_text()
    command = source.split('fn archive_wsl_persistent_state', 1)[1].split('fn ', 1)[0]
    helper = source.split('fn persistent_archive_code', 1)[1].split('fn ', 1)[0]
    from agent_rocko.storage_archive import archive_exclusions
    assert 'persistent_archive_code()' in command and 'storage_archive.py' in helper
    config = {'schema': 1, 'volume_id': 'a' * 32,
        'filesystem_uuid': '01234567-89ab-cdef-0123-456789abcdef', 'roots': list(volume.TARGETS)}
    excluded = {value.removeprefix('--exclude=') for value in archive_exclusions(model=config)}
    roots = {value.lstrip('/') for value in volume.TARGETS.values()}
    assert excluded == roots | {path + '.pre-model-volume-*' for path in roots}
    stored = roots | {path + '.pre-model-volume-' + 'a' * 32 for path in roots}
    for directory in stored | {'var/lib/agent-rocko/credentials', 'var/lib/agent-rocko/projects'}:
        path = tmp_path / 'input' / directory / 'sentinel'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'fixture')
    archive = tmp_path / 'state.tar'
    subprocess.run(['tar', *['--exclude=' + name for name in sorted(excluded)],
                    '--one-file-system', '-C', str(tmp_path / 'input'), '-cf', str(archive),
                    'var/lib/agent-rocko', 'var/cache/agent-rocko'], check=True)
    with tarfile.open(archive) as saved:
        names = saved.getnames()
    assert 'var/lib/agent-rocko/credentials/sentinel' in names
    assert 'var/lib/agent-rocko/projects/sentinel' in names
    assert all(not any(name == root or name.startswith(root + '/') for root in stored) for name in names)
