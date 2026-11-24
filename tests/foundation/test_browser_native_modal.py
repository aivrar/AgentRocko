"""Native top-layer modality, with exact owner-document and composed ancestry."""
import pytest

from agent_rocko.browser_control import _PlaywrightSessionDriver, BrowserControlDriverFailure
from agent_rocko import browser_modal
from .test_browser_snapshot_visibility import page as page


def driver(page):
    result = _PlaywrightSessionDriver.__new__(_PlaywrightSessionDriver)
    result._page = page
    result.backend_id = 'playwright'
    return result


def controls(driver):
    return {n['name']: n.get('disabled', False) for n in driver.snapshot(include_text=False, max_nodes=64)['nodes'] if n['kind'] == 'interactive'}


def test_stacked_reopened_dialogs_follow_native_order_not_dom_order(page):
    page.set_content('<button>Outside</button><dialog id="a"><button>A</button></dialog><dialog id="b"><button>B</button></dialog>')
    browser = driver(page)
    page.evaluate('a.showModal();b.showModal()')
    assert controls(browser) == {'Outside': True, 'A': True, 'B': False}
    page.evaluate('a.close();a.showModal()')
    assert controls(browser) == {'Outside': True, 'A': False, 'B': True}
    page.evaluate('a.close();b.close()')
    assert controls(browser) == {'Outside': False}


def test_native_dialog_with_shadow_and_slotted_controls_preserves_explicit_inert(page):
    page.set_content('<button>Outside</button><section id="host"><button slot="action">Slotted</button></section>')
    page.evaluate('''host.attachShadow({mode:'open'}).innerHTML='<dialog><input aria-label="Inside"><slot name="action"></slot><section inert><button>Inert</button></section></dialog>';
        host.shadowRoot.querySelector('dialog').showModal();''')
    assert controls(driver(page)) == {'Outside': True, 'Inside': False, 'Slotted': False, 'Inert': True}


def test_closed_shadow_modal_never_exposes_background_controls_as_available(page):
    page.set_content('<button>Outside</button><section id="host"></section>')
    page.evaluate('''const root=host.attachShadow({mode:'closed'});root.innerHTML='<dialog><button>Hidden root</button></dialog>';root.querySelector('dialog').showModal();''')
    assert controls(driver(page)) == {'Outside': True}


def test_modeless_and_child_frame_dialogs_do_not_disable_main_document(page):
    page.set_content('<button>Outside</button><dialog open><button>Modeless</button></dialog><iframe srcdoc="<dialog id=d><button>Child</button></dialog>"></iframe>')
    child = page.frames[1]
    child.evaluate('d.showModal()')
    assert controls(driver(page)) == {'Outside': False, 'Modeless': False}


@pytest.mark.parametrize('attribute', ['aria-hidden', 'inert'])
def test_root_accessibility_attributes_do_not_hide_native_modal_inertness(page, attribute):
    page.set_content('<button>Outside</button><dialog id="a"><button>A</button></dialog>')
    page.evaluate('(attribute) => { document.documentElement.setAttribute(attribute, "true");a.showModal(); }', attribute)
    assert controls(driver(page)) == {'Outside': True, 'A': False}


@pytest.mark.parametrize('change', ['modal', 'document'])
def test_changed_identity_refuses_snapshot_instead_of_returning_stale_enabled_controls(page, monkeypatch, change):
    page.set_content('<button>Outside</button><dialog id="a"><button>A</button></dialog>')
    original = browser_modal._identity
    count = 0

    def changing(client, group):
        nonlocal count
        count += 1
        if count == 2:
            if change == 'modal':
                page.evaluate('a.showModal()')
            else:
                page.goto('data:text/html,<button>New page</button>')
        return original(client, group)

    monkeypatch.setattr(browser_modal, '_identity', changing)
    with pytest.raises(BrowserControlDriverFailure, match='snapshot failed'):
        controls(driver(page))


def test_ambiguous_or_unsupported_modality_never_silently_falls_back(page, monkeypatch):
    page.set_content('<button>Outside</button>')
    def unsupported(*args):
        raise ValueError('identity unavailable')
    monkeypatch.setattr(browser_modal, '_identity', unsupported)
    with pytest.raises(BrowserControlDriverFailure, match='snapshot failed'):
        controls(driver(page))
