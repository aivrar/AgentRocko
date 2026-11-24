"""Separate model volumes keep one weights inode through native Comfy paths."""
import errno
import json
import os
from pathlib import Path
import tempfile

import pytest

from agent_rocko.comfy_model_bindings import ComfyModelBindings, ComfyModelBindingError
from agent_rocko.comfy_placement import _weight_path
from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory
from agent_rocko.model_hub import ModelHubConflict
from .test_comfy_model_bindings import assets
from .test_comfy_private_supervisor import _supervisor


def force_cross_device(store, monkeypatch):
    original_link = os.link
    def link(source, target, **kwargs):
        if Path(target).is_relative_to(store.models):
            raise OSError(errno.EXDEV, 'fixture separate state volume')
        return original_link(source, target, **kwargs)
    monkeypatch.setattr('agent_rocko.comfy_model_bindings.os.link', link)


def test_cross_device_pin_replay_inventory_placement_and_remove(assets, monkeypatch):
    store, source, original = assets
    force_cross_device(store, monkeypatch)
    bound = store.bind('vae', source, dry_run=False)
    entry = bound['binding']
    _, _, target = store._target('vae', source, entry=entry)
    assert target.samefile(original) and not target.is_symlink()
    assert entry['storage'] == {'kind':'hub_pins', 'owner':store.pin_owner}
    assert original.stat().st_nlink == 2
    restored = ComfyModelBindings(store.root, store.hub)
    assert restored.bind('vae', source, dry_run=False) == bound
    assert restored.inventory()['bindings'] == [{**entry, 'present':True}]
    assert _weight_path(restored.model_roots(), 'vae', entry['name']) == target
    assert _weight_path(restored.model_roots(), 'vae', '../outside.safetensors') is None
    assert restored.remove(entry['binding_id'])['removed']
    assert original.is_file() and not target.exists() and original.stat().st_nlink == 1


@pytest.mark.skipif(os.name != 'posix', reason='Real Linux tmpfs versus disk')
def test_real_distinct_linux_filesystems(assets):
    store, source, original = assets
    with tempfile.TemporaryDirectory(prefix='ar-comfy-crossfs-', dir='/tmp') as folder:
        if original.stat().st_dev == Path(folder).stat().st_dev:
            pytest.skip('This runner has no distinct /tmp and fixture filesystems')
        separate = ComfyModelBindings(Path(folder) / 'comfy', store.hub)
        entry = separate.bind('vae', source, dry_run=False)['binding']
        _, _, target = separate._target('vae', source, entry=entry)
        assert target.samefile(original) and not target.is_symlink()
        assert target.stat().st_dev == original.stat().st_dev
        assert target.stat().st_dev != separate.models.stat().st_dev
        separate.remove(entry['binding_id'])
        assert original.is_file() and not target.exists()


@pytest.mark.parametrize('change', ['removed', 'replaced'])
def test_cache_path_cleanup_or_replacement_does_not_change_pinned_bytes(assets, monkeypatch, change):
    store, source, original = assets
    force_cross_device(store, monkeypatch)
    entry = store.bind('vae', source, dry_run=False)['binding']
    _, _, target = store._target('vae', source, entry=entry)
    content = target.read_bytes()
    if change == 'removed':
        original.unlink()
    else:
        replacement = original.with_name('replacement')
        replacement.write_bytes(b'x' * len(content))
        os.replace(replacement, original)
        with pytest.raises(ModelHubConflict, match='SHA-256'):
            store.bind('vae', source, dry_run=False)
    assert target.read_bytes() == content
    assert store.inventory()['bindings'][0]['present']
    store.remove(entry['binding_id'])
    assert not target.exists()
    if change == 'replaced':
        assert original.read_bytes() == b'x' * len(content)


def test_lost_receipt_replays_exact_pin_without_another_copy(assets, monkeypatch):
    store, source, original = assets
    force_cross_device(store, monkeypatch)
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError('fixture lost receipt')
        patch.setattr('agent_rocko.comfy_model_bindings.os.replace', fail)
        with pytest.raises(OSError, match='lost receipt'):
            store.bind('vae', source, dry_run=False)
    entry = store.bind('vae', source, dry_run=False)['binding']
    _, _, target = store._target('vae', source, entry=entry)
    assert target.samefile(original) and original.stat().st_nlink == 2
    assert len(store.inventory()['bindings']) == 1


def test_relocated_state_keeps_recorded_pin_root_and_two_owners_do_not_conflict(assets, monkeypatch, tmp_path):
    store, source, original = assets
    force_cross_device(store, monkeypatch)
    first = store.bind('vae', source, dry_run=False)['binding']
    # A different state root can use another pin without stealing this owner.
    other = ComfyModelBindings(tmp_path/'other-comfy', store.hub)
    force_cross_device(other, monkeypatch)
    second = other.bind('vae', source, dry_run=False)['binding']
    assert first['storage']['owner'] != second['storage']['owner']
    moved_root = tmp_path/'relocated-comfy'
    store.root.rename(moved_root)
    moved = ComfyModelBindings(moved_root, store.hub)
    assert moved.bind('vae', source, dry_run=False)['binding'] == first
    assert moved.inventory()['bindings'][0]['present']
    moved.remove(first['binding_id'])
    assert other.inventory()['bindings'][0]['present'] and original.is_file()
    other.remove(second['binding_id'])


def test_native_launch_registers_pins_and_fences_missing_model_volume(assets, monkeypatch, tmp_path):
    store, source, original = assets
    force_cross_device(store, monkeypatch)
    entry = store.bind('vae', source, dry_run=False)['binding']
    (tmp_path/'native').mkdir()
    sample, containment, lifecycle = _supervisor(tmp_path/'native')
    directory = ComfySupervisorDirectory(source_root=sample.source_root, state_root=store.root,
        cache_root=tmp_path/'cache', log_root=tmp_path/'logs', containment=containment,
        lifecycle=lifecycle, require_linux=False)
    directory.configure_model_bindings(store)
    prepared = directory._new_supervisor(sample.configuration)
    prepared._prepare_roots()
    config = json.loads(prepared.source_paths_config.read_text())
    root = store._pin_models(entry['storage']['owner'])
    declared = [value for value in config.values() if value.get('base_path') == str(root)]
    assert len(declared) == 1 and declared[0]['vae'] == 'vae'
    _, _, target = store._target('vae', source, entry=entry)
    target.unlink()
    with pytest.raises(ComfyModelBindingError, match='unavailable'):
        directory._new_supervisor(sample.configuration)
    assert original.is_file()


def test_duplicate_managed_names_are_refused_without_deleting_either_file(assets, monkeypatch):
    store, source, original = assets
    force_cross_device(store, monkeypatch)
    entry = store.bind('vae', source, dry_run=False)['binding']
    state_target = store.models/'vae'/entry['name']
    state_target.parent.mkdir(parents=True, exist_ok=True)
    state_target.write_bytes(original.read_bytes())
    with pytest.raises(ComfyModelBindingError, match='more than one'):
        store.bind('vae', source, dry_run=False)
    assert state_target.is_file() and original.is_file()


def test_automatic_guard_resolves_only_exact_completed_metadata_without_publication(assets):
    store, source, original = assets
    payload = {'action':'model_bind','category':'vae','source':source,'dry_run':False}
    assert store.permits_automatic(payload)
    assert not store.root.exists()
    assert not store.permits_automatic({**payload, 'source':{**source,'sha256':'0'*64}})
    assert not store.permits_automatic({**payload, 'source':{**source,'filename':'../outside.safetensors'}})
    assert not store.permits_automatic({**payload, 'category':'custom_nodes'})
    assert not store.permits_automatic({**payload, 'dry_run':0})
    assert not store.permits_automatic({**payload, 'action':'model_unbind'})
    assert not store.root.exists()
    bound = store.bind('vae',source,dry_run=False)
    assert bound['retention'] == {'binding_id':bound['binding']['binding_id'],
        'storage':'state','weight_bytes':original.stat().st_size,'release_action':'model_unbind',
        'notice':'This binding retains shared weight bytes until unbound; it is not a second copy.'}
