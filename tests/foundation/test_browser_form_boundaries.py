"""Real browser forms: deadlines, pointer checks and live upload inertness."""
import time

import pytest

from agent_rocko.browser_control import (
    BrowserControlDriverFailure, BrowserControlForbidden, BrowserControlTimeout, _PlaywrightSessionDriver,
)
from .test_browser_snapshot_visibility import page as page


def driver(page):
    value = _PlaywrightSessionDriver.__new__(_PlaywrightSessionDriver)
    value._page = page
    value.backend_id = 'playwright'
    value._last_blocked = None
    return value


def nodes(browser):
    return {n['name']: n for n in browser.snapshot(include_text=False, max_nodes=64)['nodes']}


def test_detached_focus_target_uses_action_budget_not_page_default(page):
    page.set_default_timeout(2000)
    page.set_content('<input aria-label="Target" onfocus="this.remove()"><input id="other">')
    browser = driver(page)
    key = nodes(browser)['Target']['handle_key']
    start = time.monotonic()
    with pytest.raises(BrowserControlTimeout):
        browser.act(key, 'fill', {'text': 'never typed'}, timeout_ms=250)
    elapsed = time.monotonic() - start
    assert elapsed < 1.5, (elapsed, 'locator resolution ignored the short action budget')
    assert page.locator('#other').input_value() == ''


@pytest.mark.parametrize('role', ['checkbox', 'switch'])
def test_nonfocusable_aria_controls_support_pointer_check_and_uncheck(page, role):
    page.set_content(f'''<div role="{role}" aria-label="Toggle" aria-checked="false"
      onclick="this.setAttribute('aria-checked',this.getAttribute('aria-checked')==='true'?'false':'true')">Toggle</div>''')
    browser = driver(page)
    for action, expected in [('check', 'true'), ('uncheck', 'false')]:
        browser.act(nodes(browser)['Toggle']['handle_key'], action, {}, timeout_ms=500)
        assert page.get_by_label('Toggle').get_attribute('aria-checked') == expected
        assert nodes(browser)['Toggle']['checked'] is (expected == 'true')


@pytest.mark.parametrize('checked,action', [('false', 'check'), ('true', 'uncheck')])
def test_modal_blocks_pointer_state_changes_on_background_aria_control(page, checked, action):
    page.set_content(f'''<div id="target" role="checkbox" aria-label="Toggle" aria-checked="{checked}"
      onclick="window.changed=true;this.setAttribute('aria-checked','{str(checked != 'true').lower()}')">Toggle</div>
      <dialog id="modal"><button>Inside</button></dialog>''')
    browser = driver(page)
    key = nodes(browser)['Toggle']['handle_key']
    page.evaluate('window.changed=false;modal.showModal()')
    with pytest.raises((BrowserControlTimeout, BrowserControlForbidden)):
        browser.act(key, action, {}, timeout_ms=250)
    assert page.locator('#target').get_attribute('aria-checked') == checked
    assert page.evaluate('window.changed') is False


def test_custom_checked_state_does_not_invent_boolean_for_mixed_or_unknown(page):
    page.set_content('''<div role="checkbox" aria-label="True" aria-checked="true">True</div>
      <div role="switch" aria-label="False" aria-checked="false">False</div>
      <div role="checkbox" aria-label="Mixed" aria-checked="mixed">Mixed</div>
      <div role="radio" aria-label="Unknown">Unknown</div>
      <input type="checkbox" aria-label="Native" checked aria-checked="false">
      <input id="mixed" type="checkbox" aria-label="Native mixed" checked>''')
    page.evaluate('mixed.indeterminate=true')
    value = nodes(driver(page))
    assert value['True']['checked'] is True and value['False']['checked'] is False
    assert value['Native']['checked'] is True
    assert all('checked' not in value[name] for name in ('Mixed', 'Unknown', 'Native mixed'))


FILES = [{'name': 'fixture.txt', 'media_type': 'text/plain', 'content': b'exact fixture'}]


def test_stale_background_upload_refuses_without_files_or_events(page):
    page.set_content('''<input type="file" id="outside" aria-label="Outside">
      <dialog id="modal"><input id="inside" type="file" aria-label="Inside"></dialog>''')
    browser = driver(page)
    key = nodes(browser)['Outside']['handle_key']
    page.evaluate('window.fileEvents=[];outside.oninput=()=>fileEvents.push("input");outside.onchange=()=>fileEvents.push("change");modal.showModal()')
    with pytest.raises(BrowserControlForbidden, match='inert|modal'):
        browser.upload(key, FILES, timeout_ms=1000)
    assert page.evaluate('outside.files.length') == 0
    assert page.evaluate('window.fileEvents') == []
    browser.upload(nodes(browser)['Inside']['handle_key'], FILES, timeout_ms=1000)
    assert page.evaluate('inside.files[0].text()') == 'exact fixture'


def test_upload_follows_shadow_slots_and_explicit_inertness_without_requiring_visibility(page):
    page.set_content('<section id="host"><input slot="upload" type="file" id="target" aria-label="Slotted file"></section>')
    page.evaluate('''host.attachShadow({mode:'open'}).innerHTML='<dialog><section id="panel"><slot name="upload"></slot></section></dialog>';
      host.shadowRoot.querySelector('dialog').showModal();''')
    browser = driver(page)
    key = nodes(browser)['Slotted file']['handle_key']
    page.evaluate('host.shadowRoot.querySelector("#panel").inert=true')
    with pytest.raises(BrowserControlForbidden):
        browser.upload(key, FILES, timeout_ms=1000)
    assert page.evaluate('target.files.length') == 0
    page.evaluate('host.shadowRoot.querySelector("#panel").inert=false;target.style.display="none"')
    browser.upload(key, FILES, timeout_ms=1000)
    assert page.evaluate('target.files[0].text()') == 'exact fixture'


def test_changed_native_modal_refuses_upload_before_assignment(page, monkeypatch):
    from agent_rocko import browser_modal
    page.set_content('<input type="file" id="target" aria-label="Target"><dialog id="modal"><button>Inside</button></dialog>')
    browser = driver(page)
    key = nodes(browser)['Target']['handle_key']
    original = browser_modal._identity
    count = 0

    def changed(client, group):
        nonlocal count
        count += 1
        if count == 2:
            page.evaluate('modal.showModal()')
        return original(client, group)

    monkeypatch.setattr(browser_modal, '_identity', changed)
    with pytest.raises(BrowserControlDriverFailure):
        browser.upload(key, FILES, timeout_ms=1000)
    assert page.evaluate('target.files.length') == 0
