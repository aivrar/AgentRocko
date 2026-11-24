"""Runtime disk admission is distinct from model storage and cannot hide data."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko import runtime_storage as runtime


@pytest.fixture
def config():
    return {'schema': 1, 'kind': 'runtimes', 'volume_id': 'a' * 32,
        'filesystem_uuid': '01234567-89ab-cdef-0123-456789abcdef', 'roots': sorted(runtime.TARGETS)}


@pytest.mark.parametrize('field,value', [('kind', 'models'), ('schema', True),
    ('roots', ['models']), ('roots', ['releases', 'releases']), ('volume_id', '../../outside'),
    ('filesystem_uuid', 'wrong')])
def test_wrong_disk_kind_unknown_layout_and_unsafe_identity_refused(config, field, value):
    config[field] = value
    with pytest.raises(ValueError):
        runtime.validate(config)


def test_absent_configuration_is_optional_but_configured_missing_disk_never_falls_back(tmp_path, config):
    path = tmp_path / 'runtime-storage.json'
    assert runtime.startup_status(path) == {'runtime_volume_configured': False}
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError, match='not mounted'):
        runtime.startup_status(path, root=tmp_path / 'missing')
    assert not (tmp_path / 'missing').exists()


def test_wrong_uuid_refused_before_any_bind(tmp_path, monkeypatch, config):
    monkeypatch.setattr(runtime.os.path, 'ismount', lambda path: True)
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout=json.dumps({'filesystems': [
            {'target': str(tmp_path), 'fstype': 'ext4', 'uuid': 'wrong'}]}))
    with pytest.raises(ValueError, match='identity differs'):
        runtime.bind(config, tmp_path, run=run)
    assert [call[0] for call in calls] == ['findmnt']


def test_preflight_checks_all_roots_before_any_mount_and_preserves_originals(tmp_path, monkeypatch, config):
    root = tmp_path / 'volume'
    root.mkdir()
    targets = {key: tmp_path / 'installed' / key for key in runtime.TARGETS}
    for key in config['roots']:
        (root / key).mkdir()
    targets['sdk_runtimes'].mkdir(parents=True)
    original = targets['sdk_runtimes'] / 'installed-library'
    original.write_bytes(b'must survive')
    monkeypatch.setattr(runtime, 'verify_volume', lambda *args, **kwargs: root)
    calls = []
    with pytest.raises(ValueError, match='explicit verified migration'):
        runtime.bind(config, root, targets=targets, run=lambda *args, **kwargs: calls.append(args))
    assert calls == []
    assert original.read_bytes() == b'must survive'


def test_user_state_and_models_are_outside_runtime_roots():
    targets = list(runtime.TARGETS.values())
    protected = ['/var/lib/agent-rocko/harness', '/var/lib/agent-rocko/accounts',
        '/var/lib/agent-rocko/projects', '/var/lib/agent-rocko/models',
        '/var/lib/agent-rocko/content', '/var/lib/agent-rocko/component-pack-views',
        '/var/cache/agent-rocko/inference/vllm/huggingface']
    assert all(not any(path == target or path.startswith(target + '/') for target in targets)
        for path in protected)


@pytest.mark.parametrize('path', ['/var/cache/agent-rocko/inference',
    '/var/cache/agent-rocko/inference/vllm/huggingface/child',
    '/var/lib/agent-rocko/models', '/var/lib/agent-rocko'])
def test_runtime_roots_cannot_contain_or_nest_in_model_storage(path):
    with pytest.raises(ValueError, match='overlap or nest'):
        runtime.validate_layout({'runtime': path})


def test_runtime_roots_cannot_nest_in_each_other():
    with pytest.raises(ValueError, match='overlap or nest'):
        runtime.validate_layout({'one': '/var/example', 'two': '/var/example/child'}, ())


def test_migration_fence_blocks_start_even_before_configuration_is_published(tmp_path):
    (tmp_path / 'runtime-storage-migration.json').write_text('{}')
    with pytest.raises(ValueError, match='requires recovery'):
        runtime.startup_status(tmp_path / 'runtime-storage.json')


def test_runtime_identity_write_refuses_another_owner(tmp_path, config):
    path = tmp_path / 'runtime-storage.json'
    runtime.write_config(config, path)
    runtime.write_config(config, path)
    other = {**config, 'volume_id': 'b' * 32}
    with pytest.raises(ValueError, match='configuration differs'):
        runtime.write_config(other, path)
    assert runtime.read_config(path) == config


def test_failed_bind_with_a_completed_mount_unwinds_only_its_own_intent(tmp_path, monkeypatch, config):
    import subprocess
    from pathlib import Path
    root = tmp_path / 'volume'
    targets = {key: tmp_path / 'installed' / key for key in config['roots']}
    for key in config['roots']:
        (root / key).mkdir(parents=True)
    mounted = set()
    original_stat = Path.stat
    source_by_target = {str(targets[key]): root / key for key in config['roots']}
    def stat(path, **kwargs):
        return original_stat(source_by_target[str(path)] if str(path) in mounted else path, **kwargs)
    monkeypatch.setattr(runtime, 'verify_volume', lambda *args, **kwargs: root)
    monkeypatch.setattr(runtime.os.path, 'ismount', lambda path: str(path) in mounted)
    monkeypatch.setattr(Path, 'stat', stat)
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        if args[0] == 'mount':
            mounted.add(args[-1])
            if len(mounted) == 2:
                raise subprocess.TimeoutExpired(args, 15)
        else:
            mounted.remove(args[-1])
    with pytest.raises(subprocess.TimeoutExpired):
        runtime.bind(config, root, targets=targets, run=run)
    assert not mounted
    assert [call[0] for call in calls] == ['mount', 'mount', 'umount', 'umount']
