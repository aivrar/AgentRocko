"""Preparation interruption never wedges an identical, still-unadmitted request."""
from pathlib import Path

import pytest

from .test_application_source_update import updates, installed, snapshot


def test_partial_preparation_can_retry_without_changing_the_installed_base(updates, monkeypatch):
    owner, context, host, installation, _ = updates
    before = snapshot(installation)
    prepare = installation.prepare
    attempts = []
    def interrupted(candidate, destination):
        attempts.append(destination)
        if len(attempts) == 1:
            (destination / 'files').mkdir(parents=True)
            (destination / 'files/partial.py').write_text('partial')
            raise OSError('Simulated interrupted preparation')
        return prepare(candidate, destination)
    monkeypatch.setattr(installation, 'prepare', interrupted)
    with pytest.raises(OSError, match='interrupted preparation'):
        owner.request(context, 'candidate-one', 'checkpoint-one')
    assert owner._load() is None and not (host / 'pending.guard').exists()
    assert owner.request(context, 'candidate-one', 'checkpoint-one')['state'] == 'queued'
    assert attempts[0] == attempts[1] and not (attempts[0] / 'files/partial.py').exists()
    assert snapshot(installation) == before


def test_complete_preparation_before_request_save_is_verified_and_reused(updates, monkeypatch):
    owner, context, host, installation, _ = updates
    save = owner._save
    calls = []
    def interrupted(row):
        calls.append(row)
        if len(calls) == 1:
            raise OSError('Simulated request save interruption')
        return save(row)
    monkeypatch.setattr(owner, '_save', interrupted)
    with pytest.raises(OSError, match='request save'):
        owner.request(context, 'candidate-one', 'checkpoint-one')
    monkeypatch.setattr(installation, 'prepare', lambda *_: pytest.fail('Do not overwrite a complete bundle'))
    assert owner.request(context, 'candidate-one', 'checkpoint-one')['state'] == 'queued'
    assert calls[0]['source_revision'] == calls[1]['source_revision']


def test_partial_cleanup_refuses_symlink_and_preserves_external_data(updates, monkeypatch, tmp_path):
    owner, context, _, installation, _ = updates
    outside = tmp_path / 'outside'; outside.mkdir()
    sentinel = outside / 'keep'; sentinel.write_text('keep')
    def interrupted(candidate, destination):
        destination.mkdir(parents=True)
        (destination / 'unsafe-link').symlink_to(outside, target_is_directory=True)
        raise OSError('Interrupted with unsafe entry')
    monkeypatch.setattr(installation, 'prepare', interrupted)
    with pytest.raises(OSError):
        owner.request(context, 'candidate-one', 'checkpoint-one')
    with pytest.raises(ValueError, match='Link/reparse'):
        owner.request(context, 'candidate-one', 'checkpoint-one')
    assert sentinel.read_text() == 'keep' and owner._load() is None
