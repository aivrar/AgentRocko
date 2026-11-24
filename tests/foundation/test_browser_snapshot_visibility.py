"""Real browser regression: hidden panels may retain positive layout rectangles."""
import os
from pathlib import Path

import pytest

from agent_rocko.browser_control import _SNAPSHOT_JS


@pytest.fixture
def page():
    playwright = pytest.importorskip('playwright.sync_api')
    with playwright.sync_playwright() as runtime:
        executable = os.environ.get('AR_PLAYWRIGHT_EXECUTABLE')
        if not executable:
            from agent_rocko.browser_control import _find_playwright_executable
            executable = _find_playwright_executable()
        if not executable and os.name == 'nt':
            edge = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)'))/'Microsoft/Edge/Application/msedge.exe'
            executable = str(edge) if edge.is_file() else None
        if not executable and not Path(runtime.chromium.executable_path).is_file():
            pytest.skip('No existing browser available; this test never downloads one')
        browser = runtime.chromium.launch(headless=True, **({'executable_path': executable} if executable else {}))
        try:
            yield browser.new_page()
        finally:
            browser.close()


def snapshot(page):
    return page.evaluate(_SNAPSHOT_JS, {'maxNodes': 100, 'includeText': True, 'keyPrefix': 'test'})['nodes']


def test_closed_panel_controls_disappear_until_opened_then_work(page):
    page.set_content('''<details id="panel"><summary>Manage a run</summary>
        <input aria-label="Operation ID"><input type="checkbox" aria-label="Confirm">
        <button>Run reviewed request</button></details>
        <input aria-label="Visible input">''')
    nodes = snapshot(page)
    assert {n['name'] for n in nodes} == {'Manage a run', 'Visible input'}
    page.get_by_text('Manage a run', exact=True).click()
    nodes = snapshot(page)
    target = next(n for n in nodes if n['name'] == 'Operation ID')
    page.locator(f'[data-ar-browser-key="{target["handle_key"]}"]').fill('exact-operation')
    assert page.get_by_label('Operation ID').input_value() == 'exact-operation'
    assert {'Operation ID', 'Confirm', 'Run reviewed request'} <= {n['name'] for n in nodes}
    page.get_by_text('Manage a run', exact=True).click()
    assert {n['name'] for n in snapshot(page)} == {'Manage a run', 'Visible input'}


def test_nested_closed_details_and_hidden_content_keep_only_visible_summary(page):
    page.set_content('''<details id="outer"><summary><span>Outer</span></summary>
        <details open><summary>Inner</summary><input aria-label="Hidden nested"></details></details>
        <section style="content-visibility:hidden"><input aria-label="Hidden section"></section>
        <button style="visibility:hidden">Hidden CSS</button>
        <button>Visible button</button>''')
    assert {n['name'] for n in snapshot(page)} == {'Outer', 'Visible button'}
    page.get_by_text('Outer', exact=True).click()
    assert {n['name'] for n in snapshot(page)} == {'Outer', 'Inner', 'Hidden nested', 'Visible button'}
