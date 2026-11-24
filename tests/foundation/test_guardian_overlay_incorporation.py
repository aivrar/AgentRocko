"""A new image incorporates an adopted catalog without a new transition."""
import json
import pytest
from .test_guardian_catalog_recovery import fixture, recovery


def setup(tmp_path, *, projection=True, stale=True):
    trial = fixture(tmp_path, projection=projection, overlay=True, incorporated=True)
    root = trial['state'].root
    journal = root / 'catalog-recovery.json'
    if stale:
        journal.write_bytes(b'{"historical":"not this generation"}')
    live = tmp_path / 'live-catalog.json'
    live.write_text(json.dumps(trial['old']), encoding='utf-8')
    trial['call'] = lambda: recovery.recover(*trial['args'], live_catalog=live)
    trial['live'] = live
    return trial


@pytest.mark.parametrize('projection', [False, True])
@pytest.mark.parametrize('stale', [False, True])
def test_incorporation_recovers_only_startup_projection_and_leaves_old_journal(tmp_path, projection, stale):
    trial = setup(tmp_path, projection=projection, stale=stale)
    journal = trial['state'].root / 'catalog-recovery.json'
    old = journal.read_bytes() if journal.exists() else None
    result = trial['call']()
    assert result['reason'] == 'incorporated_overlay'
    assert trial['state'].path.read_bytes() == trial['original']
    assert (journal.read_bytes() if journal.exists() else None) == old
    assert trial['call']()['reason'] == 'incorporated_overlay'


@pytest.mark.parametrize('changed', ['catalog', 'receipt', 'later_work'])
def test_incorporation_refuses_unproved_catalog_or_later_work_without_writes(tmp_path, changed):
    trial = setup(tmp_path)
    if changed == 'catalog':
        value = json.loads(trial['live'].read_bytes())
        value['components'][0]['description'] += ' different'
        trial['live'].write_text(json.dumps(value), encoding='utf-8')
    elif changed == 'receipt':
        path = trial['state'].root / 'catalog-overlay.json'
        value = json.loads(path.read_bytes()); value['added_component_ids'] = ['missing']
        path.write_text(json.dumps(value), encoding='utf-8')
    else:
        trial['state'].record_component_state('cli.codex', status='absent', expected_revision=trial['state'].observe()['revision'])
    saved = {p:p.read_bytes() for p in trial['state'].root.glob('*.json')}
    with pytest.raises(ValueError): trial['call']()
    assert {p:p.read_bytes() for p in saved} == saved


def test_interrupted_projection_fence_can_resume(tmp_path, monkeypatch):
    trial = setup(tmp_path)
    write = recovery.atomic_json
    def interrupted(path, value):
        write(path, value)
        if path.name == 'rootfs-projection.json': raise OSError('simulated interruption')
    monkeypatch.setattr(recovery, 'atomic_json', interrupted)
    with pytest.raises(OSError): trial['call']()
    monkeypatch.setattr(recovery, 'atomic_json', write)
    trial['call']()
    assert trial['state'].path.read_bytes() == trial['original']
