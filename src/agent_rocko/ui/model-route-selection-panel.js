// Explicit preferences for a new agent; existing execution stays bound.
export function createModelRouteSelectionPanel({ client, getRole, onSelect }) {
  const el = (tag, text = '') => { const node = document.createElement(tag); node.textContent = text; return node; };
  const root = el('details'); root.className = 'work-stack model-route-selection';
  root.append(el('summary', 'Choose from preferred models'));
  root.append(el('p', 'Refresh models, then check the models you allow in preference order. This selects a model for the new agent; it does not switch existing work.'));
  const list = el('div'); list.className = 'work-stack model-route-selection-list';
  const controls = el('div'); controls.className = 'creator-form-grid two';
  const field = (text, control) => {
    const label = el('label'); label.className = 'creator-field';
    const caption = el('span', text); caption.className = 'creator-field-label';
    control.className = 'creator-input'; control.setAttribute('aria-label', text);
    label.append(caption, control); return label;
  };
  const context = el('input'); context.type = 'number'; context.min = '512'; context.max = '2097152'; context.step = '512'; context.value = '16384';
  const privacy = el('select');
  for (const [value, text] of [['local_only', 'Local models only'], ['remote_allowed', 'Allow hosted and CLI models']]) {
    const option = el('option', text); option.value = value; privacy.append(option);
  }
  privacy.value = 'local_only';
  controls.append(field('Minimum context (tokens)', context), field('Model access', privacy));
  const choose = el('button', 'Choose model'); choose.type = 'button'; choose.className = 'button secondary';
  const feedback = el('p', 'No preferences selected.'); feedback.className = 'governance-scope-note'; feedback.setAttribute('role', 'status');
  let rows = [], revision = 0;
  const changed = () => { revision += 1; feedback.textContent = 'Preferences changed. Choose again to check availability.'; };
  context.addEventListener('input', changed); privacy.addEventListener('change', changed);
  const render = () => {
    list.replaceChildren();
    for (const [index, row] of rows.entries()) {
      const line = el('div');
      line.className = 'model-route-selection-row';
      const check = el('input'); check.type = 'checkbox'; check.checked = row.checked; check.className = 'creator-checkbox';
      const label = el('label'); label.append(check, el('span', `${row.model} · ${row.provider_id}`));
      label.className = 'model-route-selection-label';
      check.addEventListener('change', () => { row.checked = check.checked; changed(); });
      line.append(label);
      for (const [delta, title] of [[-1, 'Up'], [1, 'Down']]) {
        const move = el('button', title); move.type = 'button'; move.className = 'button secondary';
        move.disabled = index + delta < 0 || index + delta >= rows.length;
        move.setAttribute('aria-label', `Move ${row.model} ${title.toLowerCase()}`);
        move.addEventListener('click', () => {
          const target = index + delta;
          if (target < 0 || target >= rows.length) return;
          [rows[index], rows[target]] = [rows[target], rows[index]]; changed(); render();
        });
        line.append(move);
      }
      list.append(line);
    }
  };
  const reasons = {excluded: 'excluded', not_configured: 'no longer configured', remote_not_allowed: 'remote access not allowed',
    privacy_unknown: 'privacy unknown', role_not_supported: 'role unavailable', context_unknown: 'context unknown',
    context_too_small: 'context too small', availability_unknown: 'availability unknown', not_published: 'not ready',
    unhealthy: 'unhealthy', capacity_unknown: 'capacity unknown', busy: 'busy'};
  choose.addEventListener('click', async () => {
    const refs = rows.filter(row => row.checked).map(row => row.route_ref);
    const tokens = Number(context.value);
    if (refs.length < 1 || refs.length > 16 || !Number.isSafeInteger(tokens) || tokens < 512 || tokens > 2097152) {
      feedback.textContent = 'Choose 1–16 models and a context between 512 and 2,097,152 tokens.'; return;
    }
    const role = getRole(), version = revision;
    choose.disabled = true; feedback.textContent = 'Checking preferred models…';
    try {
      const result = await client.selectModelRoute({ candidate_route_refs: refs, role,
        minimum_context_tokens: tokens, privacy: privacy.value });
      if (revision !== version || getRole() !== role) { feedback.textContent = 'Preferences changed. Choose again.'; return; }
      const rejected = result.candidates.filter(row => !row.eligible).map(row => {
        const label = rows.find(item => item.route_ref === row.route_ref)?.model ?? row.route_ref;
        return `${label}: ${row.reasons.map(reason => reasons[reason] ?? reason).join(', ')}`;
      });
      if (result.selected_route_ref) {
        const selected = rows.find(row => row.route_ref === result.selected_route_ref);
        onSelect(result.selected_route_ref);
        feedback.textContent = `Selected ${selected?.model ?? result.selected_route_ref}. Availability is rechecked when work starts.`;
      } else feedback.textContent = 'No preferred model currently meets these settings.';
      if (rejected.length) feedback.textContent += ` Skipped — ${rejected.join('; ')}.`;
    } catch (error) { feedback.textContent = error.message || 'Model selection could not be checked.'; }
    finally { choose.disabled = false; }
  });
  root.append(list, controls, choose, feedback);
  return { root, setRoutes(routes) {
    const previous = new Map(rows.map(row => [row.route_ref, row]));
    const available = new Map(routes.map(row => [row.route_ref, row]));
    const order = [...previous.keys()].filter(ref => available.has(ref));
    order.push(...routes.filter(row => !previous.has(row.route_ref)).map(row => row.route_ref));
    rows = order.map(ref => ({ ...available.get(ref), checked: previous.get(ref)?.checked ?? false }));
    changed(); render();
  }};
}
