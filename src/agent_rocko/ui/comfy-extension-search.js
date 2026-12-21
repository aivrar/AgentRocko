export function createComfyExtensionSearch(client, {onPrepare = null} = {}) {
  const el = (tag, text = '', cls = '') => {const node = document.createElement(tag); node.textContent = text; node.className = cls; return node;};
  const root = el('details', '', 'creator-advanced'); root.append(el('summary', 'Find extensions'));
  root.append(el('p', 'Search the public ComfyUI-Manager catalog. Catalog claims identify candidates; they do not prove compatibility or install code.', 'creator-field-help'));
  const label = el('label', 'Extension or node name', 'creator-field-label');
  const query = el('input', '', 'creator-input'); query.type = 'search'; query.maxLength = 256; query.setAttribute('aria-label', 'Extension or node name'); label.append(query);
  const actions = el('div', '', 'creator-actions');
  const searchButton = el('button', 'Search catalog', 'button secondary'), refresh = el('button', 'Refresh catalog', 'button secondary');
  searchButton.type = refresh.type = 'button'; actions.append(searchButton, refresh);
  const status = el('p', '', 'creator-field-help'); status.setAttribute('role', 'status');
  const list = el('div', '', 'work-stack'); root.append(label, actions, status, list);
  let active = true, busy = false, generation = 0, controller = null, nodeClass = null;
  async function search(force = false) {
    if (!active || busy) return;
    const text = query.value.trim();
    if (!text) {status.textContent = 'Enter an extension or node name.'; return;}
    const current = ++generation; busy = true; searchButton.disabled = refresh.disabled = true;
    controller = new AbortController(); status.className = 'creator-field-help'; status.textContent = 'Searching extension catalog…';
    try {
      const value = await client.searchExtensions(text, {nodeClass, refresh: force, signal: controller.signal});
      if (!active || current !== generation) return;
      list.replaceChildren();
      for (const entry of value.entries) {
        const row = el('details', '', 'creator-advanced'); row.append(el('summary', entry.title));
        row.append(el('p', entry.description, 'creator-field-help'), el('p', entry.repository, 'creator-field-help'));
        row.append(el('p', entry.declared_node_match ? 'The catalog declares this node. Verify it in the selected instance after installation.' : `${entry.provided_node_count} declared nodes`, 'creator-field-help'));
        if (entry.provided_nodes.length) row.append(el('p', entry.provided_nodes.slice(0, 20).join(' · '), 'creator-field-help'));
        if (onPrepare) {
          const prepare = el('button', 'Review source options', 'button secondary'); prepare.type = 'button';
          prepare.addEventListener('click', () => onPrepare(entry.repository, value.node_class ? [value.node_class] : [])); row.append(prepare);
        } else row.append(el('p', 'Source preparation is not available in this view.', 'creator-field-help'));
        list.append(row);
      }
      status.textContent = `${value.total_matches} matches for “${text}”${value.has_more ? ' · first 20 shown; narrow your search' : ''}.`
        + (value.stale ? ` Cached snapshot: ${value.warning || 'refresh unavailable'}.` : '')
        + (value.skipped_entries ? ` ${value.skipped_entries} unsupported or duplicate catalog entries omitted.` : '');
    } catch (error) {
      if (active && current === generation) {status.textContent = error.message || String(error); status.className = 'inline-error';}
    } finally {
      if (current === generation) {busy = false; controller = null; searchButton.disabled = refresh.disabled = false;}
    }
  }
  query.addEventListener('input', () => {nodeClass = null;});
  query.addEventListener('keydown', event => {if (event.key === 'Enter') {event.preventDefault(); search();}});
  searchButton.addEventListener('click', () => search()); refresh.addEventListener('click', () => search(true));
  const suspend = () => {
    const wasBusy = busy;
    active = false; generation++; controller?.abort(); controller = null; busy = false; searchButton.disabled = refresh.disabled = false;
    if (wasBusy) {status.textContent = ''; status.className = 'creator-field-help';}
  };
  return {element: root, suspend, dispose: suspend, resume() {active = true;},
    findNode(name) {
      if (busy) {generation++; controller?.abort(); controller = null; busy = false; searchButton.disabled = refresh.disabled = false;}
      query.value = name; nodeClass = name; root.open = true; root.scrollIntoView?.({block: 'nearest'}); return search();
    }};
}
