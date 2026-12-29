"""Checkout metadata is not an installed wheel; real wheel failures stay strict."""
from pathlib import Path

import pytest

from agent_rocko import installed_runtime


def _metadata(monkeypatch, files, *, editable=False):
    class Distribution:
        def read_text(self, name):
            if editable:
                return 'fixture' if name in {'PKG-INFO', 'SOURCES.txt'} else None
            return 'fixture' if name == 'METADATA' else None
        def locate_file(self, entry):
            if str(entry) == 'agent_rocko/installed_runtime.py':
                return Path(installed_runtime.__file__)
            return Path('/fixture') / str(entry)
    value = Distribution()
    value.files = files
    monkeypatch.setattr(installed_runtime.importlib.metadata, 'distribution', lambda name: value)
    monkeypatch.setattr(installed_runtime.sys, 'platform', 'linux')


@pytest.mark.parametrize('files', [None, [], [Path('src/agent_rocko.egg-info/PKG-INFO')]])
def test_running_checkout_does_not_claim_installed_source_revision(monkeypatch, files):
    _metadata(monkeypatch, files, editable=True)
    monkeypatch.setattr(installed_runtime, 'verify_source_update', lambda *args: pytest.fail('checkout cannot verify installed receipt'))
    assert installed_runtime.running_source_revision('build-fixture') is None


@pytest.mark.parametrize('files', [None, [Path('agent_rocko-1.dist-info/METADATA')],
    [Path('one.dist-info/RECORD'), Path('two.dist-info/RECORD'), Path('src/agent_rocko.egg-info/PKG-INFO')]])
def test_wheel_record_absence_or_ambiguity_is_still_refused(monkeypatch, files):
    _metadata(monkeypatch, files)
    with pytest.raises(ValueError, match='RECORD is ambiguous or absent'):
        installed_runtime.running_source_revision('build-fixture')


def test_installed_wheel_still_verifies_its_exact_record(monkeypatch):
    monkeypatch.delenv('AR_STATE_ROOT', raising=False)
    _metadata(monkeypatch, [Path('agent_rocko-1.dist-info/RECORD')])
    calls = []
    def verify(*args):
        calls.append(args)
        return 'a' * 64
    monkeypatch.setattr(installed_runtime, 'verify_source_update', verify)
    assert installed_runtime.running_source_revision('build-fixture') == 'a' * 64
    assert calls == [(Path('/fixture/agent_rocko-1.dist-info/RECORD'), 'build-fixture',
                      Path('/var/lib/agent-rocko/application-updates'))]
