function normalizeModelReference(value) {
  return typeof value === 'string' ? value.replaceAll('\\', '/').trim() : null;
}

export function applyRequirementBinding(workflow, requirement, binding) {
  if (!binding.present || binding.category !== requirement.category) throw new TypeError('Choose an available binding in this model category.');
  const next = JSON.parse(JSON.stringify(workflow));
  const expected = normalizeModelReference(requirement.name);
  for (const ref of requirement.references) {
    const node = next[ref.node_id];
    const current = normalizeModelReference(node?.inputs?.[ref.input_name]);
    if (!node || node.class_type !== ref.class_type || current === null || current !== expected) {
      throw new TypeError('The graph changed. Check requirements again.');
    }
    node.inputs[ref.input_name] = binding.name;
  }
  return next;
}

export function renderComfyRequirements(report, { stale, busy, search, prepareBinding, applyBinding, findExtension, findCatalogModel }) {
  const el = (tag, text = '', className = '') => { const node = document.createElement(tag); node.textContent = text; node.className = className; return node; };
  const panel = el('section', '', 'creator-section comfy-requirements');
  panel.append(el('h3', 'Workflow requirements'));
  panel.append(el('p', stale ? 'Graph or runtime changed. Check requirements again before using these suggestions.'
    : 'Availability comes from the selected runtime. Same-named files are suggestions; review the source before using them.', 'creator-field-help'));
  if (!report.inventory_available) panel.append(el('p', 'Downloaded model inventory is unavailable.', 'inline-error'));
  if (report.inventory_has_more) panel.append(el('p', 'The bounded downloaded-file inventory has more entries. Use Models for the full list.', 'creator-field-help'));
  const rows = [...report.models.map(value => ({kind: 'model', value})),
    ...report.nodes.map(value => ({kind: 'node', value})),
    ...report.unclassified_weight_inputs.map(value => ({kind: 'unknown', value}))];
  const controls = el('div', '', 'creator-form-grid two');
  const filter = el('input', '', 'creator-input'); filter.type = 'search'; filter.placeholder = 'Filter models and nodes'; filter.setAttribute('aria-label', 'Filter workflow requirements');
  const page = el('select', '', 'creator-input'); page.setAttribute('aria-label', 'Requirements page');
  const list = el('div', '', 'work-stack'), count = el('p', '', 'creator-field-help');
  controls.append(filter, page); panel.append(controls, count, list);
  const action = (label, callback) => { const b = el('button', label, 'button secondary'); b.type = 'button'; b.disabled = busy || stale; b.addEventListener('click', callback); return b; };
  function draw(reset = false) {
    const query = filter.value?.trim().toLowerCase() || '';
    const matches = rows.filter(row => [row.kind, row.value.name, row.value.class_type, row.value.category, row.value.availability].join(' ').toLowerCase().includes(query));
    const selected = reset ? 0 : Math.min(Number(page.value) || 0, Math.max(0, Math.ceil(matches.length / 50) - 1));
    page.replaceChildren();
    for (let index = 0; index < Math.max(1, Math.ceil(matches.length / 50)); index++) page.append(new Option(`Page ${index + 1}`, String(index)));
    page.value = String(selected); list.replaceChildren();
    count.textContent = `${matches.length} of ${rows.length} requirements · up to 50 per page`;
    for (const {kind, value} of matches.slice(selected * 50, (selected + 1) * 50)) {
      const row = el('details', '', 'creator-advanced');
      row.append(el('summary', `${value.name || value.class_type} · ${kind === 'unknown' ? 'Needs category review' : value.availability}`));
      if (kind === 'node') {
        if (value.availability !== 'available' && findExtension) row.append(action('Find extension', () => findExtension(value.class_type)));
        row.append(el('p', value.availability === 'missing' ? 'This node is missing from the selected instance. Review its extension and restart the instance before checking again.'
          : value.availability === 'unverified' ? 'Start or select a ready Comfy instance to verify this node.' : 'Reported by the selected instance.', 'creator-field-help'));
      } else if (kind === 'unknown') {
        row.append(el('p', `Node ${value.node_id} · ${value.input_name}. Choose the correct loader category; Agent Rocko will not guess.`, 'creator-field-help'));
      } else {
        row.append(el('p', `${value.category} · ${value.references.length} input reference(s)`, 'creator-field-help'));
        if (value.matched_names.length) row.append(el('p', `Runtime names: ${value.matched_names.join(', ')}`, 'creator-field-help'));
        row.append(action('Find model', () => search(value.search_query)));
        if (findCatalogModel) row.append(action('Find in catalog', () => findCatalogModel(value.name, value.category)));
        for (const candidate of value.bound_candidates) {
          row.append(el('p', `${candidate.source.repository_id || 'Downloaded file'} · ${candidate.source.filename}`, 'creator-field-help'),
            el('code', candidate.name), action('Use this binding', () => applyBinding(value, candidate)));
        }
        for (const candidate of value.download_candidates) {
          row.append(el('p', `Downloaded: ${candidate.source.repository_id || 'Downloaded file'} · ${candidate.source.filename}`, 'creator-field-help'),
            action('Review binding', () => prepareBinding(value, candidate)));
        }
        if (value.candidate_count > value.bound_candidates.length + value.download_candidates.length) row.append(el('p', 'More same-named files exist. Review them in Model files.', 'creator-field-help'));
      }
      list.append(row);
    }
  }
  filter.addEventListener('input', () => draw(true)); page.addEventListener('change', () => draw()); draw(true);
  return panel;
}
