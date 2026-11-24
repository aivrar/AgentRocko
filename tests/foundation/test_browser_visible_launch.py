"""Explicit visible sessions keep browser containment and defaults unchanged."""

import sys
from types import ModuleType
from unittest.mock import MagicMock

import pytest

from agent_rocko import browser_control
from agent_rocko.browser_control import (
    BrowserBackendAvailability,
    BrowserControlInvalidRequest,
    BrowserNavigationPolicy,
    DefaultBrowserDriverFactory,
)


def _backend(monkeypatch, backend):
    browser = MagicMock()
    context = browser.new_context.return_value
    if backend == "playwright":
        package = ModuleType("playwright")
        module = ModuleType("playwright.sync_api")
        runtime = MagicMock()
        runtime.chromium.launch.return_value = browser
        module.sync_playwright = MagicMock()
        module.sync_playwright.return_value.start.return_value = runtime
        launch = runtime.chromium.launch
    else:
        package = ModuleType("camoufox")
        module = ModuleType("camoufox.sync_api")
        module.Camoufox = MagicMock()
        module.Camoufox.return_value.__enter__.return_value = browser
        launch = module.Camoufox
    package.__path__ = []
    monkeypatch.setitem(sys.modules, backend, package)
    monkeypatch.setitem(sys.modules, f"{backend}.sync_api", module)
    return browser, context, launch


@pytest.mark.parametrize("backend", ["playwright", "camoufox"])
@pytest.mark.parametrize("headless", [None, True, False])
def test_factory_launches_requested_visibility_without_relaxing_context(
    monkeypatch, backend, headless,
):
    browser, context, launch = _backend(monkeypatch, backend)
    options = {} if headless is None else {"headless": headless}
    factory = DefaultBrowserDriverFactory(backend, **options)
    monkeypatch.setattr(factory, "availability", lambda: (
        BrowserBackendAvailability(backend, True, "test", True, "verified"),
    ))
    monkeypatch.setattr(browser_control, "_find_playwright_executable", lambda **_kw: "full-chromium")
    policy = BrowserNavigationPolicy()

    driver = factory.open_session(viewport=(900, 700), navigation_policy=policy)
    try:
        assert launch.call_args.kwargs["headless"] is (True if headless is None else headless)
        assert launch.call_args.kwargs["proxy"]["server"] == driver._connection_proxy.server
        if backend == "playwright":
            assert launch.call_args.kwargs["proxy"]["bypass"] == "<-loopback>"
            assert "--disable-quic" in launch.call_args.kwargs["args"]
            assert "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1" in launch.call_args.kwargs["args"]
        else:
            assert launch.call_args.kwargs["firefox_user_prefs"]["network.proxy.socks_remote_dns"] is True
            assert launch.call_args.kwargs["firefox_user_prefs"]["network.proxy.allow_hijacking_localhost"] is True
        assert driver._policy is policy
        assert browser.new_context.call_args.kwargs == {
            "viewport": {"width": 900, "height": 700},
            "accept_downloads": False,
            "service_workers": "block",
        }
        context.route.assert_called_once_with("**/*", driver._route_request)
    finally:
        assert driver.close() is True
    context.close.assert_called_once()


@pytest.mark.parametrize("invalid", [0, 1, "false", None])
def test_visibility_requires_an_actual_bool(invalid):
    with pytest.raises(BrowserControlInvalidRequest, match="headless must be true or false"):
        DefaultBrowserDriverFactory("playwright", headless=invalid)


def test_headed_availability_refuses_a_headless_only_install(tmp_path, monkeypatch):
    shell = tmp_path / "chromium_headless_shell-1223" / "chrome-headless-shell-win64" / "chrome-headless-shell.exe"
    shell.parent.mkdir(parents=True)
    shell.write_bytes(b"installed")
    monkeypatch.delenv("AR_PLAYWRIGHT_EXECUTABLE", raising=False)
    monkeypatch.setattr(browser_control, "_package_version", lambda _name: "1.60.0")
    monkeypatch.setattr(browser_control, "_playwright_cache_roots", lambda: (tmp_path,))
    monkeypatch.setattr(browser_control, "_playwright_browser_revisions", lambda: {
        "chromium": "1223", "chromium-headless-shell": "1223",
    })

    assert DefaultBrowserDriverFactory("playwright").availability()[0].available is True
    headed = DefaultBrowserDriverFactory("playwright", headless=False).availability()[0]
    assert headed.available is False
    assert "full Chromium executable is absent" in headed.reason

    chromium = tmp_path / "chromium-1223" / "chrome-win" / "chrome.exe"
    chromium.parent.mkdir(parents=True)
    chromium.write_bytes(b"installed")
    assert DefaultBrowserDriverFactory("playwright", headless=False).availability()[0].available is True
    assert browser_control._find_playwright_executable(headless=False) == str(chromium.resolve())


def test_explicit_headless_shell_is_not_used_for_a_visible_session(tmp_path, monkeypatch):
    shell = tmp_path / "chrome-headless-shell.exe"
    shell.write_bytes(b"installed")
    monkeypatch.setenv("AR_PLAYWRIGHT_EXECUTABLE", str(shell))
    monkeypatch.setattr(browser_control, "_playwright_cache_roots", lambda: ())

    assert browser_control._find_playwright_executable() == str(shell.resolve())
    assert browser_control._find_playwright_executable(headless=False) is None


def test_browser_launch_failure_closes_transport_listener_and_threads(monkeypatch):
    _browser, _context, launch = _backend(monkeypatch, "playwright")
    launch.side_effect = RuntimeError("browser launch failed")
    proxies = []
    original = browser_control.BrowserConnectionProxy

    def create_proxy(resolve):
        proxy = original(resolve)
        proxies.append(proxy)
        return proxy

    monkeypatch.setattr(browser_control, "BrowserConnectionProxy", create_proxy)
    with pytest.raises(RuntimeError, match="browser launch failed"):
        browser_control._PlaywrightSessionDriver(
            backend_id="playwright", viewport=(900, 700),
            navigation_policy=BrowserNavigationPolicy(),
        )
    assert len(proxies) == 1
    assert proxies[0]._stopped.is_set()
    assert not proxies[0]._thread.is_alive()
    assert proxies[0]._listener.fileno() == -1
