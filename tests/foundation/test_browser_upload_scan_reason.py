"""A formerly valid file target must not be mislabeled when scanning is bounded."""
import pytest

from agent_rocko.browser_control import BrowserControlForbidden
from .test_browser_form_boundaries import FILES, driver, nodes
from .test_browser_snapshot_visibility import page as page


def test_retained_file_key_after_large_insertion_refuses_with_exact_scan_reason(page):
    page.set_content('<input id="target" type="file" aria-label="Upload">')
    browser = driver(page)
    key = nodes(browser)['Upload']['handle_key']
    page.evaluate('''() => {
        window.fileEvents = [];
        target.oninput = () => fileEvents.push('input');
        target.onchange = () => fileEvents.push('change');
        const prefix = document.createDocumentFragment();
        for (let i = 0; i < 12000; i++) prefix.append(document.createElement('span'));
        target.before(prefix);
    }''')
    with pytest.raises(BrowserControlForbidden, match='scan_limit'):
        browser.upload(key, FILES, timeout_ms=1000)
    assert page.evaluate('target.files.length') == 0
    assert page.evaluate('window.fileEvents') == []
    assert page.evaluate('target.disabled || target.inert') is False
