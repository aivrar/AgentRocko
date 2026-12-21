export function createComfyModelSearch(client, {navigate} = {}) {
  const el = (tag, text = '', cls = '') => {const node = document.createElement(tag); node.textContent = text; node.className = cls; return node;};
  const root = el('details', '', 'creator-advanced comfy-model-catalog'); root.append(el('summary', 'Find catalog models'));
  root.append(el('p', 'Search ComfyUI-Manager model declarations. Review the source in Models before downloading, then return here to bind the file. Catalog names and size hints are not verified installation evidence.', 'creator-field-help'));
  const query = el('input', '', 'creator-input'); query.type = 'search'; query.maxLength = 256; query.setAttribute('aria-label', 'Catalog model name');
  const label = el('label', 'Model name', 'creator-field creator-field-label'); label.append(query);
  const search = el('button', 'Search models', 'button secondary'), refresh = el('button', 'Refresh catalog', 'button secondary'); search.type = refresh.type = 'button';
  const actions = el('div', '', 'creator-actions'); actions.append(search, refresh);
  const status = el('p', '', 'creator-field-help'); status.setAttribute('role', 'status'); const list = el('div', '', 'work-stack'); root.append(label, actions, status, list);
  let active = true, busy = false, generation = 0, controller = null, category = null;
  const controls = new Set([query, search, refresh]);
  async function load(offset = 0, force = false, requested = query.value.trim(), selectedCategory = category) {
    if (!active || busy) return;
    if (!requested) {status.textContent = 'Enter a model name.'; return;}
    busy = true; const current = ++generation; controller = new AbortController();
    for (const node of controls) node.disabled = true;
    status.textContent = 'Searching model catalog…'; status.className = 'creator-field-help';
    try {
      const value = await client.searchModelCatalog(requested, {category:selectedCategory, offset, refresh:force, signal:controller.signal});
      if (!active || current !== generation) return;
      list.replaceChildren(); controls.clear(); [query, search, refresh].forEach(node => controls.add(node));
      status.textContent = `${value.total_matches} matches${selectedCategory ? ` in ${selectedCategory}` : ''} · ${value.skipped_entries} invalid declarations omitted.${value.stale ? ' Cached results: '+(value.warning || 'refresh pending') : ''}`;
      for (const item of value.entries) {
        const row = el('section', '', 'creator-section'); row.append(el('strong', item.name), el('p', `${item.filename} · ${item.save_path}${item.size_hint ? ' · '+item.size_hint+' (catalog hint)' : ''}`, 'creator-field-help'));
        if (item.description) row.append(el('p', item.description, 'creator-field-help'));
        if (item.review_source && navigate) {
          const review = el('button', 'Review model source', 'button secondary'); review.type = 'button'; controls.add(review);
          review.addEventListener('click', () => {
            const {kind, ...source} = item.review_source;
            navigate('models', 'library', kind === 'huggingface' ? {modelSource:source} : {modelUrl:source});
          }); row.append(review);
        } else row.append(el('p', item.unsupported_reason || 'Open Models to review this source.', 'creator-field-help'));
        list.append(row);
      }
      function page(label, nextOffset) {
        const node = el('button', label, 'button secondary'); node.type = 'button'; controls.add(node); list.append(node);
        node.addEventListener('click', () => load(nextOffset, false, requested, selectedCategory));
      }
      if (offset) page('Previous models', Math.max(0, offset-20));
      if (value.has_more) page('More models', offset+value.entries.length);
    } catch(error) {if (active && current === generation) {status.textContent = error.message || String(error); status.className = 'inline-error';}}
    finally {if (current === generation) {busy = false; controller = null; for (const node of controls) node.disabled = false;}}
  }
  query.addEventListener('input', () => {category = null;});
  search.addEventListener('click', () => load()); refresh.addEventListener('click', () => load(0, true));
  const suspend = () => {
    const wasBusy = busy;
    active = false; generation++; controller?.abort(); controller = null; busy = false; for (const node of controls) node.disabled = false;
    if (wasBusy) {status.textContent = ''; status.className = 'creator-field-help';}
  };
  return {element:root, suspend, dispose:suspend, resume(){active=true;},
    findModel(name, modelCategory = null) {
      if (!active) return;
      if (busy) {generation++; controller?.abort(); controller = null; busy = false; for (const node of controls) node.disabled = false;}
      query.value = name; category = modelCategory; root.open = true; root.scrollIntoView?.({block:'nearest'}); return load();
    }};
}
