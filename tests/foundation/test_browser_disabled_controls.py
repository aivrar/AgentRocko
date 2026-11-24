"""A disabled control is a non-action, not a browser deadline or session loss."""
import pytest

from agent_rocko.browser_control import BrowserControlForbidden, BrowserControlTimeout
from .test_browser_snapshot_visibility import page as page
from .test_browser_action_focus import driver_for, key


@pytest.mark.parametrize('attribute', ['disabled', 'aria-disabled'])
def test_live_disabled_button_refuses_before_click_and_page_remains_usable(page, attribute):
    page.set_content('<button id="target" onclick="window.clicked=(window.clicked||0)+1">Target</button>')
    driver = driver_for(page)
    reference = key(driver, 'Target')
    page.evaluate('(attribute) => document.querySelector("#target").setAttribute(attribute, "true")', attribute)
    with pytest.raises(BrowserControlForbidden, match='disabled'):
        driver.act(reference, 'click', {}, timeout_ms=3000)
    assert page.evaluate('window.clicked || 0') == 0
    assert not page.is_closed()
    page.evaluate('(attribute) => document.querySelector("#target").removeAttribute(attribute)', attribute)
    driver.act(key(driver, 'Target'), 'click', {}, timeout_ms=3000)
    assert page.evaluate('window.clicked') == 1


@pytest.mark.parametrize('group_disabled', [False, True])
@pytest.mark.parametrize('match_by_label', [False, True])
@pytest.mark.parametrize('value', ['done', 'value"with-quote'])
def test_disabled_select_choice_refuses_without_change_then_enabled_choice_works(page, group_disabled, match_by_label, value):
    import html
    option = f'<option value="{html.escape(value, quote=True)}" {"" if group_disabled else "disabled"}>Done</option>'
    if group_disabled:
        option = f'<optgroup id="blocked" disabled label="Blocked">{option}</optgroup>'
    page.set_content('<select aria-label="Status" onchange="window.changed=(window.changed||0)+1">'
                     '<option value="todo">To do</option>' + option + '</select>')
    driver = driver_for(page)
    argument = 'Done' if match_by_label else value
    with pytest.raises(BrowserControlForbidden, match='option is disabled'):
        driver.act(key(driver, 'Status'), 'select_option', {'option': argument}, timeout_ms=2000)
    assert page.locator('select').input_value() == 'todo'
    assert page.evaluate('window.changed || 0') == 0
    assert not page.is_closed()
    page.evaluate("document.querySelector('[disabled]').removeAttribute('disabled')")
    driver.act(key(driver, 'Status'), 'select_option', {'option': argument}, timeout_ms=2000)
    assert page.locator('select').input_value() == value
    assert page.evaluate('window.changed') == 1


def test_readonly_fill_has_typed_timeout_and_page_can_be_used_again(page):
    page.set_content('<input id="target" aria-label="Target" readonly value="preserve">')
    driver = driver_for(page)
    with pytest.raises(BrowserControlTimeout, match='fresh snapshot'):
        driver.act(key(driver, 'Target'), 'fill', {'text': 'unreachable'}, timeout_ms=300)
    assert page.locator('#target').input_value() == 'preserve'
    assert not page.is_closed()
    page.evaluate('document.querySelector("#target").removeAttribute("readonly")')
    driver.act(key(driver, 'Target'), 'fill', {'text': 'recovered'}, timeout_ms=1000)
    assert page.locator('#target').input_value() == 'recovered'


@pytest.mark.parametrize('disabled_first', [False, True])
def test_duplicate_label_preserves_native_first_match_and_unique_value_can_select(page, disabled_first):
    disabled, enabled = '<option value="blocked" disabled>Done</option>', '<option value="allowed">Done</option>'
    options = disabled + enabled if disabled_first else enabled + disabled
    page.set_content('<select aria-label="Status"><option value="todo">To do</option>' + options + '</select>')
    driver = driver_for(page)
    if disabled_first:
        with pytest.raises(BrowserControlForbidden, match='option is disabled'):
            driver.act(key(driver, 'Status'), 'select_option', {'option': 'Done'}, timeout_ms=2000)
        assert page.locator('select').input_value() == 'todo'
        # An explicit unique value, not an invented choice of a later duplicate.
        driver.act(key(driver, 'Status'), 'select_option', {'option': 'allowed'}, timeout_ms=2000)
    else:
        driver.act(key(driver, 'Status'), 'select_option', {'option': 'Done'}, timeout_ms=2000)
    assert page.locator('select').input_value() == 'allowed'


@pytest.mark.parametrize('outer_seconds,inner_ms', [(1, 750), (10, 8500)])
def test_action_timeout_preserves_runtime_session_and_outer_deadline(tmp_path, outer_seconds, inner_ms):
    from .test_browser_control import _runtime, _context, _FakeFactory
    factory = _FakeFactory()
    runtime = _runtime(tmp_path, factory)
    context = _context()
    try:
        session_id = runtime.open_session(context, viewport=(800, 600))['session_id']
        first = runtime.snapshot(context, session_id=session_id, include_text=True,
                                 max_nodes=32, max_text_bytes=1000, timeout_seconds=2)
        seen = []
        def timeout(handle_key, action, arguments, *, timeout_ms):
            seen.append(timeout_ms)
            raise BrowserControlTimeout('inner action timed out; outcome unconfirmed')
        factory.drivers[0].act = timeout
        with pytest.raises(BrowserControlTimeout):
            runtime.action(context, session_id=session_id, reference=first['nodes'][0]['ref'],
                           interaction='click', arguments={}, timeout_seconds=outer_seconds)
        assert seen == [inner_ms]
        assert runtime.list_sessions(context)['session_count'] == 1
        assert not factory.drivers[0].closed
        assert runtime.list_sessions(context)['sessions'][0]['session_id'] == session_id
        assert runtime.snapshot(context, session_id=session_id, include_text=True,
                                max_nodes=32, max_text_bytes=1000, timeout_seconds=2)['nodes']
    finally:
        assert runtime.stop_all()['clean']
