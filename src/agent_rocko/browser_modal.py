"""Bounded Chromium modal identity; no DOM-order or focused-element guesses."""
import json
import uuid


def _identity(client, group):
    root = client.send('Runtime.evaluate', {
        'expression': 'document.documentElement', 'objectGroup': group,
        'returnByValue': False,
    })
    if 'exceptionDetails' in root:
        raise ValueError('browser document identity is unavailable')
    if root.get('result', {}).get('subtype') == 'null':
        return None, None
    object_id = root.get('result', {}).get('objectId')
    if not isinstance(object_id, str):
        raise ValueError('browser document identity is unavailable')
    tree = client.send('Accessibility.getPartialAXTree', {
        'objectId': object_id, 'fetchRelatives': False,
    })
    nodes = tree.get('nodes')
    if not isinstance(nodes, list) or len(nodes) != 1 or len(json.dumps(tree)) > 65536:
        raise ValueError('browser modal identity is ambiguous')
    node = nodes[0]
    document_id = node.get('backendDOMNodeId')
    if type(document_id) is not int or document_id <= 0:
        raise ValueError('browser document identity is unavailable')
    modal_ids = []
    for reason in node.get('ignoredReasons', []):
        if reason.get('name') != 'activeModalDialog':
            continue
        refs = reason.get('value', {}).get('relatedNodes')
        if not isinstance(refs, list) or len(refs) != 1:
            raise ValueError('browser modal identity is ambiguous')
        modal_id = refs[0].get('backendDOMNodeId')
        if type(modal_id) is not int or modal_id <= 0:
            raise ValueError('browser modal identity is unavailable')
        modal_ids.append(modal_id)
    if len(modal_ids) > 1:
        raise ValueError('browser modal identity is ambiguous')
    return document_id, modal_ids[0] if modal_ids else None


def chromium_snapshot(page, script, options):
    """Snapshot this document against its actual native top-layer dialog.

    Two bounded root AX queries bracket the snapshot; no full tree is fetched.
    The resolved DOM object is passed directly, never matched by mutable labels.
    Any missing/changed identity refuses this snapshot. Actions still perform
    their own live checks; a snapshot is not a transaction over future DOM state.
    """
    client = page.context.new_cdp_session(page)
    group = 'ar-modal-' + uuid.uuid4().hex
    try:
        before = _identity(client, group)
        if before[1] is None:
            result = page.evaluate(script, options)
        else:
            resolved = client.send('DOM.resolveNode', {
                'backendNodeId': before[1], 'objectGroup': group,
            })
            object_id = resolved.get('object', {}).get('objectId')
            if not isinstance(object_id, str):
                raise ValueError('browser modal is no longer available')
            response = client.send('Runtime.callFunctionOn', {
                'objectId': object_id,
                'functionDeclaration': '''function(options) {
                    if (!this.isConnected || this.ownerDocument !== document || !this.matches(':modal')) {
                        throw new Error('Native modal changed');
                    }
                    return (''' + script + ''')(options, this);
                }''',
                'arguments': [{'value': options}], 'returnByValue': True,
            })
            if 'exceptionDetails' in response:
                raise ValueError('browser modal changed during snapshot')
            result = response.get('result', {}).get('value')
        if _identity(client, group) != before:
            raise ValueError('browser document or modal changed during snapshot')
        return result
    finally:
        try:
            client.send('Runtime.releaseObjectGroup', {'objectGroup': group})
        finally:
            client.detach()


# File assignment is programmatic and does not receive pointer/focus checks.
# Find only an existing semantic key; never expose a new control or mutate DOM.
_PROGRAMMATIC_TARGET_JS = r"""
({key}, activeModal = null) => {
    const root = document.body || document.documentElement;
    if (!root) return 'target_unavailable';
    let walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    const stack = [];
    let target = null;
    let scanned = 0;
    while (true) {
        const el = walker.nextNode();
        if (!el) {
            if (!stack.length) break;
            walker = stack.pop();
            continue;
        }
        if (++scanned > 10000) return 'scan_limit';
        if (el.getAttribute('data-ar-browser-key') === key) { target = el; break; }
        if (el.shadowRoot) {
            stack.push(walker);
            walker = document.createTreeWalker(el.shadowRoot, NodeFilter.SHOW_ELEMENT);
        }
    }
    if (!target || !target.isConnected) return 'target_unavailable';
    if (target.disabled || target.matches(':disabled') ||
        target.getAttribute('aria-disabled') === 'true') return 'disabled';
    let withinModal = !activeModal;
    let inert = false;
    let escapedInert = false;
    let count = 0;
    for (let el = target; el; el = el.assignedSlot || el.parentElement || el.getRootNode().host || null) {
        if (++count > 10000) return 'ancestry_limit';
        if (el === activeModal) withinModal = true;
        if (!escapedInert && el.hasAttribute('inert')) inert = true;
        // A native modal escapes its ancestors' inertness, never its own.
        if (el.tagName === 'DIALOG' && el.matches(':modal')) escapedInert = true;
    }
    return !withinModal ? 'outside_modal' : inert ? 'inert' : 'allowed';
}
"""


def programmatic_target_refusal(page, key, *, chromium):
    """Check a live target, including hidden files; Chromium gets exact modality.

    Non-Chromium retains explicit-inert checks only. Neither this read nor the
    bracketing CDP identity is an atomic transaction with the following action.
    """
    options = {'key': key}
    value = (chromium_snapshot(page, _PROGRAMMATIC_TARGET_JS, options) if chromium
             else page.evaluate(_PROGRAMMATIC_TARGET_JS, options))
    if value == 'allowed':
        return None
    return value if value in ('scan_limit', 'ancestry_limit', 'disabled', 'inert', 'outside_modal') else 'target_unavailable'
