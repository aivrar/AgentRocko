"""Real keyboard delivery to an observed page landmark, with modal fencing."""
import pytest

from agent_rocko.browser_control import BrowserControlForbidden, validate_browser_interaction
from .test_browser_action_focus import driver_for, key
from .test_browser_snapshot_visibility import page as page


@pytest.mark.parametrize('pressed,observed', [('Space', ' '), ('r', 'r'), ('M', 'M')])
def test_landmark_press_targets_the_page_instead_of_the_previous_form_field(page, pressed, observed):
    page.set_content('''<input aria-label="Text" id="field">
        <main aria-label="Play area"><h1>Game</h1><p>Keyboard controls</p></main>
        <script>window.keys=[];document.addEventListener('keydown',e=>keys.push([e.key,e.target.tagName]));</script>''')
    driver = driver_for(page)
    target = key(driver, 'Play area')
    page.get_by_label('Text').fill('keep')
    driver.act(target, 'press', {'key': pressed}, timeout_ms=1000)
    assert page.evaluate('keys') == [[observed, 'MAIN']]
    assert page.get_by_label('Text').input_value() == 'keep'
    assert page.locator('main').get_attribute('tabindex') is None


def test_page_hotkey_cannot_cross_a_modal_or_a_focus_redirect(page):
    page.set_content('''<main aria-label="Play area"><h1>Game</h1></main>
        <input aria-label="Other" id="other"><dialog id="modal"><input aria-label="Modal" id="inside"></dialog>
        <script>window.keys=[];document.addEventListener('keydown',e=>keys.push(e.key));</script>''')
    driver = driver_for(page)
    target = key(driver, 'Play area')
    page.evaluate('modal.showModal();inside.focus()')
    with pytest.raises(BrowserControlForbidden, match='focus'):
        driver.act(target, 'press', {'key': 'r'}, timeout_ms=1000)
    assert page.evaluate('keys') == []
    page.evaluate('modal.close();document.querySelector("main").onfocus=()=>other.focus()')
    with pytest.raises(BrowserControlForbidden, match='focus'):
        driver.act(target, 'press', {'key': 'm'}, timeout_ms=1000)
    assert page.evaluate('keys') == []
    assert page.locator('main').get_attribute('tabindex') is None


def test_empty_fill_is_validated_as_a_clear_and_reaches_only_the_selected_field(page):
    page.set_content('<input aria-label="Target" value="old"><input aria-label="Other" value="keep">')
    driver = driver_for(page)
    request = validate_browser_interaction({'action': 'interact', 'session_id': 'browser-' + 'a' * 32,
        'ref': 'observed', 'interaction': 'fill', 'text': '', 'confirm': True})
    assert request['arguments'] == {'text': ''}
    driver.act(key(driver, 'Target'), 'fill', request['arguments'], timeout_ms=1000)
    assert page.get_by_label('Target').input_value() == ''
    assert page.get_by_label('Other').input_value() == 'keep'
