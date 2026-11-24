"""Real page shortcuts retain target focus and the existing narrow key boundary."""
import pytest

from agent_rocko.browser_control import BrowserControlInvalidRequest, validate_browser_interaction
from .test_browser_snapshot_visibility import page as page
from .test_browser_action_focus import driver_for, key


def validated_key(value):
    return validate_browser_interaction(dict(action='interact', session_id='owned', ref='s1-n1',
                                             interaction='press', key=value, confirm=True))


def test_form_submit_shortcut_is_validated_without_allowing_arbitrary_modifiers():
    request = validated_key('Control+Enter')
    assert request['arguments'] == {'key': 'Control+Enter'}
    for value in ('Control+Shift+Enter', 'Control+Alt+Enter', 'Control+w'):
        with pytest.raises(BrowserControlInvalidRequest, match='unsupported'):
            validated_key(value)


def test_control_enter_reaches_only_the_observed_form_field(page):
    page.set_content('''<main aria-label="Workbench"><input aria-label="Title"></main>
      <script>window.submitted=[];document.addEventListener('keydown',e=>{
        if(e.ctrlKey&&e.key==='Enter'){e.preventDefault();submitted.push(e.target.getAttribute('aria-label'));}
      });</script>''')
    driver = driver_for(page)
    driver.act(key(driver, 'Title'), 'press', validated_key('Control+Enter')['arguments'], timeout_ms=2000)
    assert page.evaluate('submitted') == ['Title']


def test_page_undo_redo_and_search_do_not_hijack_native_input_editing(page):
    page.set_content('''<main aria-label="Workbench"><input aria-label="Search"></main>
      <script>window.appUndo=0;window.appRedo=0;document.addEventListener('keydown',e=>{
        if(e.target.matches('input,textarea,[contenteditable]'))return;
        if(e.key==='/'){e.preventDefault();document.querySelector('input').focus();}
        if(e.ctrlKey&&e.key.toLowerCase()==='z'){e.preventDefault();if(e.shiftKey)appRedo++;else appUndo++;}
      });</script>''')
    driver = driver_for(page)
    for value in ('Control+z', 'Control+Shift+z'):
        validated_key(value)
        driver.act(key(driver, 'Workbench'), 'press', {'key': value}, timeout_ms=2000)
    assert page.evaluate('[appUndo,appRedo]') == [1, 1]
    validated_key('/')
    driver.act(key(driver, 'Workbench'), 'press', {'key': '/'}, timeout_ms=2000)
    assert page.get_by_label('Search').evaluate('(el)=>el===document.activeElement')
    page.keyboard.type('native edit')
    driver.act(key(driver, 'Search'), 'press', {'key': 'Control+z'}, timeout_ms=2000)
    assert page.get_by_label('Search').input_value() != 'native edit'
    assert page.evaluate('[appUndo,appRedo]') == [1, 1]
    assert page.get_by_role('main').get_attribute('tabindex') is None


def test_same_page_reload_shortcut_preserves_origin_storage(page):
    html = '''<main aria-label="Workbench">Reload test</main><script>
      window.visits=Number(localStorage.getItem('visits')||0)+1;
      localStorage.setItem('visits',String(visits));</script>'''
    page.route('https://preview.test/**', lambda route: route.fulfill(status=200, content_type='text/html', body=html))
    page.goto('https://preview.test/index.html')
    page.evaluate("localStorage.setItem('saved-work','preserve')")
    driver = driver_for(page)
    validated_key('Control+r')
    driver.act(key(driver, 'Workbench'), 'press', {'key': 'Control+r'}, timeout_ms=2000)
    page.wait_for_function('window.visits === 2', timeout=2000)
    assert page.evaluate("localStorage.getItem('saved-work')") == 'preserve'
    assert page.url == 'https://preview.test/index.html'
    assert not page.is_closed()


def test_reload_command_cannot_bypass_live_modal_focus(page):
    from agent_rocko.browser_control import BrowserControlForbidden
    page.set_content('<main aria-label="Workbench">Outside</main><dialog id="modal"><input aria-label="Inside"></dialog>')
    driver = driver_for(page)
    outside = key(driver, 'Workbench')
    page.evaluate('modal.showModal()')
    with pytest.raises(BrowserControlForbidden, match='focus'):
        driver.act(outside, 'press', {'key': 'Control+r'}, timeout_ms=1000)
    assert page.get_by_label('Inside').is_visible()


def test_general_browser_reload_is_refused_before_driver_action(tmp_path):
    from agent_rocko.browser_control import BrowserControlForbidden
    from .test_browser_control import _runtime, _context, _FakeFactory
    factory = _FakeFactory()
    runtime, context = _runtime(tmp_path, factory), _context()
    try:
        session_id = runtime.open_session(context, viewport=(800, 600))['session_id']
        snapshot = runtime.snapshot(context, session_id=session_id, include_text=True,
                                    max_nodes=16, max_text_bytes=1000, timeout_seconds=2)
        with pytest.raises(BrowserControlForbidden, match='managed app previews'):
            runtime.action(context, session_id=session_id, reference=snapshot['nodes'][0]['ref'],
                           interaction='press', arguments={'key': 'Control+r'}, timeout_seconds=2)
        assert factory.drivers[0].actions == []
        assert runtime.list_sessions(context)['session_count'] == 1
    finally:
        assert runtime.stop_all()['clean']


def test_managed_preview_reload_uses_same_owned_session_and_invalidates_refs(tmp_path):
    from .test_canvas_managed_preview import publish_and_open
    values, identity = publish_and_open(tmp_path)
    _, _, _, context, browser, previews, services, _, factory = values
    try:
        observed = services.invoke('canvases.read', context, {'action': 'preview.view', **identity})
        ref = observed.result['snapshot']['nodes'][0]['ref']
        result = services.invoke('canvases.manage', context, {'action': 'preview.interact', **identity,
                                 'interaction': 'press', 'ref': ref, 'key': 'Control+r'})
        assert result.ok, result.as_dict()
        assert result.result['preview_id'] == identity['preview_id']
        assert factory.drivers[0].actions == [('k_0123456789abcdef_1', 'press', {'key': 'Control+r'})]
        assert result.result['interaction']['refs_invalidated'] is True
    finally:
        assert previews.stop_all()['clean']
        assert browser.stop_all()['clean']


@pytest.mark.parametrize('value', ['Control+w', 'Alt+F4', 'Meta', 'Control+Alt+Delete', 'Ctrl+Z'])
def test_unlisted_shortcuts_still_refuse_before_any_input(value):
    with pytest.raises(BrowserControlInvalidRequest, match='unsupported'):
        validated_key(value)
