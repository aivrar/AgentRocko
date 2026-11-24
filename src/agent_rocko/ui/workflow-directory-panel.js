/** Lazy, bounded cross-agent discovery. Opening is delegated to the draft-preserving owner. */
export function workflowDisplayName(row) {
  const name=row.title || row.goal || row.name;
  if(typeof name==='string'&&name.trim())return name.trim().slice(0,160);
  return String(row.workflow_id).replace(/[-_/]+/g,' ').replace(/\b\w/g,c=>c.toUpperCase());
}

export function createWorkflowDirectoryPanel({ orchestratorClient, onOpen = () => {}, canOpen = () => true }) {
  const node = (tag, text = '', css = '') => {
    const item = document.createElement(tag); item.textContent = text; item.className = css; return item;
  };
  const button = (text, action) => {
    const item = node('button', text, 'button secondary'); item.type = 'button';
    item.addEventListener('click', action); return item;
  };
  const element = node('details', '', 'work-stack workflow-global-directory');
  element.append(node('summary', 'Find work across agents'));
  const mode = node('select', '', 'creator-input'); mode.setAttribute('aria-label', 'Work directory');
  for (const [value, text] of [['newest', 'Newest plans'], ['active', 'Active now']]) {
    const option = node('option', text); option.value = value; mode.append(option);
  }
  mode.value = 'newest';
  const filter = node('input', '', 'creator-input'); filter.type = 'search'; filter.maxLength = 128;
  filter.placeholder = 'Filter this page'; filter.setAttribute('aria-label', 'Filter this work page');
  const status = node('p', '', 'inline-notice'); status.setAttribute('role', 'status');
  const error = node('p', '', 'inline-error'); error.setAttribute('role', 'alert');
  const rows = node('div', '', 'work-stack'), controls = node('div', '', 'creator-actions');
  let disposed = false, suspended = false, loading = false, generation = 0, controller = null;
  let state = { mode: 'newest', cursor: null, pageNumber: 1 }, page = null, selected = '';
  const visible = () => !disposed && !suspended && document.visibilityState !== 'hidden';
  const refresh = button('Refresh work', () => { void load(state.mode, null, 1); });
  const next = button('Next work page', () => { if (page?.hasMore) void load(state.mode, page.nextCursor, state.pageNumber + 1); });
  const first = button('First work page', () => { void load(state.mode, null, 1); });
  controls.append(mode, filter, refresh, first, next); element.append(controls, status, error, rows);
  function flags() {
    mode.disabled = refresh.disabled = loading;
    first.disabled = loading || state.pageNumber === 1;
    next.disabled = loading || !page?.hasMore;
    element.setAttribute('aria-busy', String(loading));
  }
  function draw() {
    flags(); rows.replaceChildren();
    if (!page) { status.textContent = loading ? 'Reading work…' : 'Open to find saved or active work.'; return; }
    if (!page.available) {
      status.textContent = 'Live work is unavailable. This does not mean that no work is pending. Newest plans remains available.';
      return;
    }
    status.textContent = `${state.mode === 'newest' ? 'Created newest first.' : 'Current ownership snapshot; refresh for changes.'} Page ${state.pageNumber}.` +
      (page.hasMore ? ' More pages available.' : '') + (page.incomplete ? ` ${page.failedCount} saved entries could not be read.` : '');
    const query = filter.value.trim().toLowerCase();
    const matching = page.workflows.filter(row => `${workflowDisplayName(row)} ${row.workflow_id} ${row.owner_capsule_id}`.toLowerCase().includes(query));
    for (const row of matching) {
      const item = node('div', '', 'creator-actions workflow-directory-row');
      const activity = { working: 'Working', queued: 'Queued', returning: 'Returning results', cleanup_required: 'Cleanup needed' };
      const terminal = { accepted: 'Reviewed', blocked: 'Needs attention', cancelled: 'Cancelled' };
      const title = workflowDisplayName(row);
      const label = node('span', title + ` · ${activity[row.activity] || terminal[row.terminal_status] || 'Saved'}`, 'workflow-directory-label');
      label.title=`Workflow ID: ${row.workflow_id} · Agent ID: ${row.owner_capsule_id}`;
      label.append(node('small', ` · Created ${new Date(row.created_at_ms).toLocaleString()}`));
      const open = button('Open workflow', async () => {
        if (!visible() || loading) return;
        if (!canOpen()) { error.textContent = 'Finish the current workflow request before opening another workflow.'; return; }
        try {
          selected = row.workflow_id; error.textContent = '';
          await onOpen({ ownerCapsuleId: row.owner_capsule_id, workflowId: row.workflow_id });
        } catch (failure) { if (visible()) error.textContent = failure.message || String(failure); }
      });
      open.disabled = !row.can_open || loading;
      open.setAttribute('aria-label', `Open workflow ${title}`);
      open.setAttribute('aria-pressed', String(selected === row.workflow_id));
      if (!row.can_open) item.append(node('small', 'Summary access only'));
      item.append(label, open); rows.append(item);
    }
    if (!matching.length) rows.append(node('p', query ? 'No matches on this page.' :
      page.hasMore ? 'No visible work on this page. More pages are available.' : 'No visible work on this page.', 'muted'));
  }
  async function load(requestedMode = state.mode, requestedCursor = state.cursor, requestedPage = state.pageNumber) {
    if (!visible()) return;
    const version = ++generation;
    controller?.abort(); controller = new AbortController(); loading = true; flags();
    try {
      const result = await orchestratorClient.listWorkflowDirectory({ mode: requestedMode, cursor: requestedCursor,
        limit: 16, signal: controller.signal });
      if (!visible() || version !== generation) return;
      page = result; state = { mode: requestedMode, cursor: requestedCursor, pageNumber: requestedPage };
      mode.value = state.mode; error.textContent = '';
    } catch (failure) {
      if (!visible() || version !== generation) return;
      mode.value = state.mode; error.textContent = `${failure.message || failure}${page ? ' Previous page retained.' : ''}`;
    } finally { if (visible() && version === generation) { loading = false; draw(); } }
  }
  mode.addEventListener('change', () => { void load(mode.value, null, 1); });
  filter.addEventListener('input', draw);
  element.addEventListener('toggle', () => { if (element.open && !page && !loading) void load(); });
  function suspend() { suspended = true; generation++; controller?.abort(); loading = false; flags(); }
  function resume() { if (disposed) return; suspended = false; if (element.open) void load(); }
  function exportState() { return { schema_version: 1, ...state, filter: filter.value, open: element.open, selected }; }
  function restoreState(value) {
    if (!value || value.schema_version !== 1 || !['newest', 'active'].includes(value.mode) ||
      !(value.cursor === null || typeof value.cursor === 'string' && value.cursor.length <= 256) ||
      !Number.isSafeInteger(value.pageNumber) || value.pageNumber < 1 || value.pageNumber > 1000000 ||
      typeof value.filter !== 'string' || value.filter.length > 128 || typeof value.open !== 'boolean' ||
      typeof value.selected !== 'string' || value.selected.length > 128) return false;
    generation++; controller?.abort(); loading = false; page = null;
    state = { mode: value.mode, cursor: value.cursor, pageNumber: value.pageNumber };
    mode.value = state.mode; filter.value = value.filter; selected = value.selected; element.open = value.open;
    draw(); if (element.open) void load(); return true;
  }
  draw();
  return { element, suspend, resume, exportState, restoreState, refresh: load,
    dispose() { suspend(); disposed = true; } };
}
