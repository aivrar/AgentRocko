"""Bounded discovery and ordinary locator actions inside open web components."""
from agent_rocko.browser_control import _SNAPSHOT_JS
from .test_browser_snapshot_visibility import page, snapshot


def test_open_nested_shadow_controls_and_slotted_content_are_discovered_once(page):
    page.set_content('<section id="host"><button slot="actions">Slotted action</button></section>')
    page.evaluate('''() => {
        const root = document.querySelector('#host').attachShadow({mode:'open'});
        root.innerHTML = '<label>Name<input aria-label="Component name"></label><section id="nested"></section><slot name="actions"></slot>';
        root.querySelector('#nested').attachShadow({mode:'open'}).innerHTML = '<button>Nested action</button>';
    }''')
    nodes = snapshot(page)
    for name in ('Component name', 'Nested action', 'Slotted action'):
        assert len([n for n in nodes if n['name'] == name]) == 1
    control = next(n for n in nodes if n['name'] == 'Component name')
    page.locator(f'[data-ar-browser-key="{control["handle_key"]}"]').fill('Rocko')
    assert page.get_by_label('Component name').input_value() == 'Rocko'
    button = next(n for n in nodes if n['name'] == 'Nested action')
    page.get_by_role('button', name='Nested action').evaluate('(el) => el.onclick = () => el.textContent = "Clicked"')
    page.locator(f'[data-ar-browser-key="{button["handle_key"]}"]').click()
    assert page.get_by_role('button', name='Clicked').count() == 1


def test_explicit_inertness_crosses_shadow_and_slot_ancestry_and_restores(page):
    page.set_content('<section id="host" inert><button slot="action">Slotted</button></section>')
    page.evaluate('''() => {
        document.querySelector('#host').attachShadow({mode:'open'}).innerHTML =
          '<input aria-label="Shadow input"><slot name="action"></slot>';
    }''')
    for name in ('Shadow input', 'Slotted'):
        assert next(n for n in snapshot(page) if n['name'] == name)['disabled'] is True
    page.locator('#host').evaluate('(el) => el.inert = false')
    assert all(not n.get('disabled', False) for n in snapshot(page)
               if n['name'] in ('Shadow input', 'Slotted'))
    page.evaluate("document.querySelector('#host').shadowRoot.querySelector('slot').setAttribute('inert','')")
    nodes = snapshot(page)
    assert next(n for n in nodes if n['name'] == 'Slotted')['disabled'] is True
    assert not next(n for n in nodes if n['name'] == 'Shadow input').get('disabled', False)


def test_hidden_hosts_and_closed_roots_are_not_exposed(page):
    page.set_content('<div id="hidden" hidden></div><div id="closed"></div><button>Visible</button>')
    page.evaluate('''() => {
        document.querySelector('#hidden').attachShadow({mode:'open'}).innerHTML = '<button>Hidden component</button>';
        document.querySelector('#closed').attachShadow({mode:'closed'}).innerHTML = '<button>Closed component</button>';
    }''')
    assert {n['name'] for n in snapshot(page)} == {'Visible'}


def test_open_roots_share_one_scan_and_output_budget(page):
    page.set_content(''.join(f'<section id="host{i}"></section>' for i in range(8)))
    page.evaluate('''() => {
        for (const host of document.querySelectorAll('section')) {
            host.attachShadow({mode:'open'}).innerHTML =
                Array.from({length:8}, (_, i) => `<button>${host.id}-${i}</button>`).join('');
        }
    }''')
    result = page.evaluate(_SNAPSHOT_JS, {'maxNodes': 3, 'includeText': True, 'keyPrefix': 'bounded'})
    assert len(result['nodes']) == 3 and result['truncated']
    assert len({n['handle_key'] for n in result['nodes']}) == 3
    assert result['scanned'] <= 60


def test_modal_dialog_escapes_explicit_ancestor_inert_but_not_its_own(page):
    page.set_content('<section inert><dialog id="modal"><button>Modal action</button></dialog></section>')
    page.locator('#modal').evaluate('(el) => el.showModal()')
    target = next(n for n in snapshot(page) if n['name'] == 'Modal action')
    assert not target.get('disabled', False)
    page.locator('#modal').evaluate('(el) => el.inert = true')
    assert next(n for n in snapshot(page) if n['name'] == 'Modal action')['disabled'] is True
