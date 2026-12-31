"""Fresh worker-path parity and failed optional facts must not admit work."""
import importlib.util
import shutil

import pytest

from agent_rocko.omni_private_worker import OmniPrivateWorkerUnavailable
from tests.foundation.test_audio_lab_variant_preflight import _binding
from tests.foundation.test_omni_engine_catalog import _context
from tests.foundation.test_omni_private_worker import _audio_lab_configuration, _manager


def _install(root):
    directory = root / 'audio_lab/sao-open-small'
    directory.mkdir(parents=True)
    (directory / 'model.safetensors').write_bytes(b'isolated dummy weights')
    (directory / 'model_config.json').write_text('{}')
    return directory


def _fresh_worker_config(manager):
    path = manager.source_root / 'engines/omni/server/config.py'
    spec = importlib.util.spec_from_file_location('audio_lab_fresh_worker_fixture', path)
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    return config


def test_app_dir_only_fallback_matches_fresh_worker_before_start(tmp_path, monkeypatch):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    shutil.rmtree(manager.state_root / 'models/audio_lab')
    app = tmp_path / 'portable-app'
    _install(app / 'models')
    conf = tmp_path / 'omni.env'
    conf.write_text(f'APP_DIR={app}\n')
    monkeypatch.setenv('AR_OMNI_ENV_CONF', str(conf))
    monkeypatch.setenv('AR_STATE_ROOT', str(manager.state_root))
    fresh = _fresh_worker_config(manager)
    assert fresh.is_audio_lab_variant_installed('sao-open-small') is True
    assert manager.variant_content('audio_lab', 'sao-open-small')['content_present'] is True
    assert manager._audio_lab_config.audio_lab_weights_path(
        'sao-open-small', state_root=manager.state_root) == fresh.audio_lab_weights_path('sao-open-small')
    assert not manager._pending and not manager.list()
    assert not containment.active() and broker.snapshot()['active_count'] == 0
    assert lifecycle.get(_audio_lab_configuration().worker_id) is None


def test_cached_host_tracks_real_conf_rewrite_and_removed_old_files(tmp_path, monkeypatch):
    manager, _, _, broker = _manager(tmp_path)
    first, second = tmp_path / 'models-first', tmp_path / 'models-second'
    installed = _install(first)
    conf = tmp_path / 'omni.env'
    conf.write_text(f'MODELS_DIR={first}\n')
    monkeypatch.setenv('AR_OMNI_ENV_CONF', str(conf))
    assert manager.variant_content('audio_lab', 'sao-open-small')['content_present'] is True
    cached = manager._audio_lab_config
    _install(second)
    shutil.rmtree(installed)
    conf.write_text(f'MODELS_DIR={second}\n')
    fresh = _fresh_worker_config(manager)
    assert fresh.is_audio_lab_variant_installed('sao-open-small') is True
    assert manager.variant_content('audio_lab', 'sao-open-small')['content_present'] is True
    assert manager._audio_lab_config is cached  # Static metadata remains cached.
    assert cached.audio_lab_weights_path('sao-open-small', state_root=manager.state_root) == fresh.audio_lab_weights_path('sao-open-small')
    assert broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('failure', [PermissionError, ValueError, TypeError])
def test_optional_variant_error_keeps_unrelated_catalog_and_valid_facts(tmp_path, monkeypatch, failure):
    manager, _, _, broker = _manager(tmp_path)
    original = manager.variant_content

    def content(engine, variant):
        if engine == 'audio_lab' and variant == 'sao-open-1.0':
            raise failure('private path must not appear in diagnostics')
        return original(engine, variant)

    monkeypatch.setattr(manager, 'variant_content', content)
    result = _binding(tmp_path, manager).handler(_context(), {'action': 'catalog'})
    assert len(result['engines']) == 14  # red1: YuE2 (omni.yue2) + GroovaMusic (omni.groova-music) added
    audio = next(record for record in result['engines'] if record['definition']['engine_id'] == 'audio_lab')
    assert audio['variant_content_errors'] == [
        {'variant_id': 'sao-open-1.0', 'code': 'omni.variant_content_unavailable'}]
    assert next(record for record in audio['variant_content'] if record['variant_id'] == 'sao-open-small')['content_present'] is True
    assert 'private path' not in str(result)
    assert any(record['definition']['engine_id'] == 'qwen_omni_3b' for record in result['engines'])
    assert not manager.list() and broker.snapshot()['active_count'] == 0


@pytest.mark.parametrize('published', [False, True])
def test_conf_read_denial_is_unavailable_and_start_has_no_side_effect(tmp_path, monkeypatch, published):
    manager, containment, lifecycle, broker = _manager(tmp_path)
    assert manager.variant_content('audio_lab', 'sao-open-small')['content_present'] is True

    def denied():
        raise PermissionError('private config location')

    monkeypatch.setattr(manager._audio_lab_config, '_read_env_conf', denied)
    if published:
        view = manager.state_root / 'component-pack-views/components/omni.audio-lab'
        target = view / 'sao-open-small'
        target.mkdir(parents=True)
        (target / 'model.safetensors').write_bytes(b'isolated published dummy weights')
        (target / 'model_config.json').write_text('{}')
        (view / 'pack-manifest.json').write_text('{}')
    try:
        with pytest.raises(OmniPrivateWorkerUnavailable, match='could not be checked'):
            manager.start(_audio_lab_configuration())
    finally:
        manager.stop_all()  # Also fence the old source if this regression fails.
    assert manager.list() == () and manager._pending == {}
    assert lifecycle.get(_audio_lab_configuration().worker_id) is None
    assert not containment.active() and broker.snapshot()['active_count'] == 0
