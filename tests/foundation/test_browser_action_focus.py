"""Native modal focus must not redirect text to a different control."""
import pytest

from agent_rocko.browser_control import _PlaywrightSessionDriver, BrowserControlForbidden
from .test_browser_snapshot_visibility import page as page


def driver_for(page):
    driver = _PlaywrightSessionDriver.__new__(_PlaywrightSessionDriver)
    driver._page = page
    driver._last_blocked = None
    return driver


def key(driver, name):
    return next(n['handle_key'] for n in driver.snapshot(include_text=False,max_nodes=64)['nodes'] if n['name']==name)


@pytest.mark.parametrize('action,args', [('fill', {'text':'wrong target'}), ('press', {'key':'X'})])
def test_background_control_never_types_into_modal_focus(page, action, args):
    page.set_content('<input id="outside" aria-label="Outside"><dialog id="modal"><input id="inside" aria-label="Inside"></dialog>')
    driver=driver_for(page);outside=key(driver,'Outside')
    # The modal appears after the snapshot, exercising the live action boundary.
    page.evaluate('modal.showModal();inside.focus()')
    with pytest.raises(BrowserControlForbidden,match='focus'):
        driver.act(outside,action,args,timeout_ms=500)
    assert page.locator('#outside').input_value()==''
    assert page.locator('#inside').input_value()==''
    driver.act(key(driver,'Inside'),'fill',{'text':'right target'},timeout_ms=500)
    assert page.locator('#inside').input_value()=='right target'


def test_explicit_inertness_after_snapshot_is_checked_before_fill(page):
    page.set_content('<section id="panel"><input id="target" aria-label="Target"></section><input id="other" aria-label="Other">')
    driver=driver_for(page);target=key(driver,'Target')
    page.evaluate('panel.inert=true;other.focus()')
    with pytest.raises(BrowserControlForbidden,match='focus'):
        driver.act(target,'fill',{'text':'blocked'},timeout_ms=500)
    assert page.locator('#target').input_value()==page.locator('#other').input_value()==''


def test_focus_redirection_handler_cannot_receive_the_requested_text(page):
    page.set_content('<input id="target" aria-label="Target" onfocus="other.focus()"><input id="other" aria-label="Other">')
    driver=driver_for(page)
    with pytest.raises(BrowserControlForbidden,match='focus'):
        driver.act(key(driver,'Target'),'fill',{'text':'blocked'},timeout_ms=500)
    assert page.locator('#target').input_value()==page.locator('#other').input_value()==''


def test_nested_shadow_and_slotted_controls_keep_normal_editing(page):
    page.set_content('<section id="host"><input slot="content" aria-label="Slotted"></section>')
    page.evaluate('''host.attachShadow({mode:'open'}).innerHTML='<section id="nested"></section><slot name="content"></slot>';
      host.shadowRoot.querySelector('#nested').attachShadow({mode:'open'}).innerHTML='<input aria-label="Nested">';''')
    driver=driver_for(page)
    for name in ('Slotted','Nested'):
        driver.act(key(driver,name),'fill',{'text':name},timeout_ms=500)
        assert page.get_by_label(name).input_value()==name


def test_modal_select_and_check_work_but_background_select_stays_unchanged(page):
    page.set_content('''<select aria-label="Outside select"><option>a</option><option>b</option></select>
      <dialog id="modal"><select aria-label="Inside select"><option>a</option><option>b</option></select>
      <input aria-label="Inside check" type="checkbox"></dialog>''')
    driver=driver_for(page);outside=key(driver,'Outside select');page.evaluate('modal.showModal()')
    with pytest.raises(BrowserControlForbidden,match='focus'):
        driver.act(outside,'select_option',{'option':'b'},timeout_ms=500)
    assert page.get_by_label('Outside select').input_value()=='a'
    driver.act(key(driver,'Inside select'),'select_option',{'option':'b'},timeout_ms=500)
    assert page.get_by_label('Inside select').input_value()=='b'
    driver.act(key(driver,'Inside check'),'check',{},timeout_ms=500)
    assert page.get_by_label('Inside check').is_checked()
    driver.act(key(driver,'Inside check'),'uncheck',{},timeout_ms=500)
    assert not page.get_by_label('Inside check').is_checked()
