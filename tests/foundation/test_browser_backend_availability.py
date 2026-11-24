"""Optional browser status must never install or inspect an unselected backend."""

import sys
from types import ModuleType

import pytest

from agent_rocko import browser_control
from agent_rocko.browser_control import BrowserBackendAvailability, DefaultBrowserDriverFactory


def _pkgman(monkeypatch, directory, *, platform='win', failure=None):
    package = ModuleType('camoufox')
    package.__path__ = []
    manager = ModuleType('camoufox.pkgman')
    manager.OS_NAME = platform
    manager.LAUNCH_FILE = {
        'win': 'camoufox.exe', 'lin': 'camoufox-bin', 'mac': '../MacOS/camoufox',
    }
    probes, downloads = [], []

    def camoufox_path(download_if_missing=True):
        probes.append(download_if_missing)
        if download_if_missing:
            downloads.append('implicit install')
            raise AssertionError('Availability attempted a browser download')
        if failure is not None:
            raise failure
        return directory

    def launch_path():
        downloads.append('launch_path')
        raise AssertionError('launch_path can implicitly install a browser')

    manager.camoufox_path = camoufox_path
    manager.launch_path = launch_path
    monkeypatch.setitem(sys.modules, 'camoufox', package)
    monkeypatch.setitem(sys.modules, 'camoufox.pkgman', manager)
    monkeypatch.setattr(browser_control, '_package_version', lambda _name: '0.5.5')
    return manager, probes, downloads


@pytest.mark.parametrize('failure', [FileNotFoundError('absent'), RuntimeError('outdated')])
def test_missing_or_outdated_camoufox_is_unavailable_without_download(tmp_path, monkeypatch, failure):
    _, probes, downloads = _pkgman(monkeypatch, tmp_path, failure=failure)

    availability = DefaultBrowserDriverFactory('camoufox').availability()

    assert len(availability) == 1
    assert not availability[0].available
    assert not availability[0].executable_verified
    assert probes == [False]
    assert downloads == []


@pytest.mark.parametrize('platform', ['win', 'lin', 'mac'])
def test_camoufox_status_verifies_each_installed_platform_executable(tmp_path, monkeypatch, platform):
    manager, probes, downloads = _pkgman(monkeypatch, tmp_path, platform=platform)
    directory = tmp_path
    if platform == 'mac':
        directory = directory / 'Camoufox.app' / 'Contents' / 'Resources'
        directory.mkdir(parents=True)
    executable = directory / manager.LAUNCH_FILE[platform]
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_bytes(b'installed-browser')

    available = DefaultBrowserDriverFactory('camoufox').availability()[0]
    assert available.available and available.executable_verified
    executable.unlink()
    missing = DefaultBrowserDriverFactory('camoufox').availability()[0]
    assert not missing.available and not missing.executable_verified
    assert probes == [False, False]
    assert downloads == []


@pytest.mark.parametrize('selected', ['playwright', 'camoufox'])
def test_explicit_environment_backend_never_probes_other_package(monkeypatch, selected):
    monkeypatch.setenv('AR_BROWSER_BACKEND', selected)
    expected = BrowserBackendAvailability(selected, True, 'test', True, 'installed')
    calls = []

    def selected_probe():
        calls.append(selected)
        return expected

    def unselected_probe():
        raise AssertionError('The unselected optional package must not be inspected')

    other = 'camoufox' if selected == 'playwright' else 'playwright'
    monkeypatch.setattr(DefaultBrowserDriverFactory, f'_{selected}_availability', staticmethod(selected_probe))
    monkeypatch.setattr(DefaultBrowserDriverFactory, f'_{other}_availability', staticmethod(unselected_probe))

    assert DefaultBrowserDriverFactory().availability() == (expected,)
    assert calls == [selected]


def test_auto_backend_preserves_order_without_downloading_missing_camoufox(tmp_path, monkeypatch):
    _, probes, downloads = _pkgman(monkeypatch, tmp_path, failure=FileNotFoundError('absent'))
    playwright = BrowserBackendAvailability('playwright', True, '1.60.0', True, 'installed')
    monkeypatch.setattr(DefaultBrowserDriverFactory, '_playwright_availability', staticmethod(lambda: playwright))

    camoufox, fallback = DefaultBrowserDriverFactory('auto').availability()

    assert camoufox.backend_id == 'camoufox' and not camoufox.available
    assert fallback == playwright
    assert probes == [False]
    assert downloads == []
