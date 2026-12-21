const bytes = value => new TextEncoder().encode(value).length;
const id = value => typeof value === 'string' && /^[A-Za-z0-9._:/-]{1,128}$/.test(value);
const integer = (value, low, high, name) => {
  if (!/^\d+$/.test(String(value)) || !Number.isSafeInteger(Number(value)) || Number(value) < low || Number(value) > high) {
    throw new TypeError(`${name} must be a whole number from ${low} to ${high}.`);
  }
  return Number(value);
};

export function copyWorkspaceTaskDraft(value) {
  if (value === null) return null;
  if (value && Object.hasOwn(value, 'continueRequestId')) {
    if (Object.keys(value).length !== 2 || typeof value.enabled !== 'boolean' || !id(value.continueRequestId)) {
      throw new TypeError('Choose one saved workspace permission without adding new limits.');
    }
    return Object.freeze({enabled:value.enabled, continueRequestId:value.continueRequestId});
  }
  if (!value || typeof value !== 'object' || typeof value.enabled !== 'boolean' ||
      typeof value.experimentId !== 'string' || value.experimentId.length > 128 ||
      typeof value.paths !== 'string' || bytes(value.paths) > 16384 ||
      (value.deletablePaths !== undefined && (typeof value.deletablePaths !== 'string' || bytes(value.deletablePaths) > 16384)) ||
      !Array.isArray(value.commands) || value.commands.length > 8 ||
      value.commands.some(c => !c || typeof c.arguments !== 'string' || bytes(c.arguments) > 16384)) {
    throw new TypeError('Workspace permission fields exceed their limits.');
  }
  return Object.freeze({enabled:value.enabled, experimentId:value.experimentId, paths:value.paths,
    ...(value.deletablePaths ? {deletablePaths:value.deletablePaths} : {}),
    maxWrites:String(value.maxWrites).slice(0, 8), maxRuns:String(value.maxRuns).slice(0, 8),
    commands:Object.freeze(value.commands.map(c => Object.freeze({arguments:c.arguments, timeout:String(c.timeout).slice(0, 8)})))});
}

export function workspaceTaskFromDraft(draft) {
  if (!draft?.enabled) return null;
  if (Object.hasOwn(draft, 'continueRequestId')) {
    return {continue_request_id:copyWorkspaceTaskDraft(draft).continueRequestId};
  }
  if (!id(draft.experimentId)) throw new TypeError('Open a conversation bound to a workspace copy first.');
  const paths = draft.paths.split(/\r?\n/).map(p => p.trim()).filter(Boolean);
  if (paths.length > 32 || new Set(paths).size !== paths.length || paths.some(p => bytes(p) > 4096 ||
      /[\\:\x00\r\n]/.test(p) || p.split('/').some(v => ['', '.', '..', '.git', '.recovery', '__pycache__'].includes(v)))) {
    throw new TypeError('Use up to 32 distinct relative file paths, one per line; no wildcard or parent paths.');
  }
  const commands = draft.commands.map(c => {
    // Each line is exactly one argument. Never shell-split or evaluate the text.
    const args = c.arguments.split(/\r?\n/);
    if (!c.arguments || args.length > 32 || args.some(a => a.includes('\0') || bytes(a) > 4096) ||
        args.reduce((n, a) => n + bytes(a), 0) > 16384) throw new TypeError('Enter 1–32 Python arguments, one per line.');
    // A blank line (often a trailing Enter) would become an exact empty argument
    // that the test command and worker must reproduce. Ask instead of guessing.
    if (args.includes('')) throw new TypeError('Remove empty argument lines; each line is one exact argument.');
    return {runtime:'python', arguments:args, timeout_seconds:integer(c.timeout, 1, 30, 'Timeout')};
  });
  if (new Set(commands.map(c => JSON.stringify(c))).size !== commands.length) throw new TypeError('Remove duplicate test commands.');
  const max_writes = integer(draft.maxWrites, 0, 32, 'Write attempts');
  const max_runs = integer(draft.maxRuns, 0, 32, 'Test attempts');
  if (Boolean(paths.length) !== Boolean(max_writes) || Boolean(commands.length) !== Boolean(max_runs) || !(paths.length || commands.length)) {
    throw new TypeError('Named files need write attempts; test commands need test attempts. Use 0 when that list is empty.');
  }
  const deletable = (draft.deletablePaths || '').split(/\r?\n/).map(p => p.trim()).filter(Boolean);
  if (deletable.length > 32 || new Set(deletable).size !== deletable.length || deletable.some(p => !paths.includes(p))) {
    throw new TypeError('Files allowed for deletion must also be listed under Editable files.');
  }
  return {experiment_id:draft.experimentId, editable_paths:paths, commands, max_writes, max_runs,
    ...(deletable.length ? {deletable_paths:deletable} : {})};
}

export function validateWorkspaceTaskStatus(value, capsuleId) {
  if (!value || value.capsule_id !== capsuleId || !(value.experiment_id === null || id(value.experiment_id)) ||
      !Array.isArray(value.grants) || value.grants.length > 16 ||
      !(value.next_before_sequence === null || Number.isSafeInteger(value.next_before_sequence) && value.next_before_sequence > 0)) {
    throw new TypeError('Invalid workspace permission status.');
  }
  const seen = new Set();
  for (const g of value.grants) {
    if (!g || !id(g.request_id) || seen.has(g.request_id) || !['active','pending_message','revoked','expired'].includes(g.state) ||
        !Number.isSafeInteger(g.expires_at_ms) || g.expires_at_ms < 1 ||
        !Number.isInteger(g.writes_used) || g.writes_used < 0 || !Number.isInteger(g.runs_used) || g.runs_used < 0) {
      throw new TypeError('Invalid workspace grant receipt.');
    }
    const o = g.options;
    if (o?.deletable_paths !== undefined && (!Array.isArray(o.deletable_paths) || o.deletable_paths.length > 32 ||
        new Set(o.deletable_paths).size !== o.deletable_paths.length || o.deletable_paths.some(p => !o.editable_paths?.includes(p)))) {
      throw new TypeError('Invalid workspace deletion permission.');
    }
    if (!o || !id(o.experiment_id) || !Array.isArray(o.editable_paths) || o.editable_paths.length > 32 ||
        new Set(o.editable_paths).size !== o.editable_paths.length || o.editable_paths.some(p => typeof p !== 'string' || !p || bytes(p) > 4096 ||
          /[\\:\x00\r\n]/.test(p) || p.split('/').some(v => ['', '.', '..', '.git', '.recovery', '__pycache__'].includes(v))) ||
        !Array.isArray(o.commands) || o.commands.length > 8 || o.commands.some(c => !c || c.runtime !== 'python' ||
          !Number.isInteger(c.timeout_seconds) || c.timeout_seconds < 1 || c.timeout_seconds > 30 ||
          !Array.isArray(c.arguments) || !c.arguments.length || c.arguments.length > 32 ||
          c.arguments.some(a => typeof a !== 'string' || a.includes('\0') || bytes(a) > 4096) ||
          c.arguments.reduce((n,a) => n + bytes(a), 0) > 16384) ||
        !Number.isInteger(o.max_writes) || o.max_writes < 0 || o.max_writes > 32 ||
        !Number.isInteger(o.max_runs) || o.max_runs < 0 || o.max_runs > 32 ||
        Boolean(o.editable_paths.length) !== Boolean(o.max_writes) || Boolean(o.commands.length) !== Boolean(o.max_runs) ||
        !(o.editable_paths.length || o.commands.length)) {
      throw new TypeError('Invalid workspace grant scope.');
    }
    // Saved API grants may exceed the compact form's text limit or contain a
    // newline inside one argument. Inspect them without re-tokenizing/reissuing.
    if (g.writes_used > o.max_writes || g.runs_used > o.max_runs) throw new TypeError('Invalid workspace attempt counts.');
    seen.add(g.request_id);
  }
  return value;
}

export function createWorkspaceTaskPermissions({client, handle, isMounted = () => true}) {
  const node = (tag, text = '', className = '') => {
    const n = document.createElement(tag); n.textContent = text; n.className = className; return n;
  };
  const panel = node('details', '', 'workspace-task-permissions');
  panel.append(node('summary', 'Workspace permissions'));
  const help = node('p', 'For the next message only. Work stays in this copy. No promotion or installation.', 'conversation-help');
  const status = node('p', 'Open to inspect this conversation’s workspace and saved permissions.', 'conversation-help');
  status.setAttribute('role', 'status');
  const field = (label, control, parent) => {
    const wrap = node('label', label, 'creator-field'); control.className = 'creator-input';
    control.setAttribute('aria-label', label); wrap.append(control); parent.append(wrap); return control;
  };
  const form = node('div', '', 'workspace-task-grid');
  const enabled = node('input'); enabled.type = 'checkbox';
  const enableLabel = node('label', ''); enableLabel.append(enabled, document.createTextNode(' Allow edits and tests for the next message'));
  const copy = node('p', '', 'conversation-help');
  const paths = field('Editable files', node('textarea'), form); paths.rows = 3; paths.maxLength = 16384;
  paths.placeholder = 'src/module.py\ntests/test_module.py';
  const deletablePaths = field('Files allowed for deletion (optional)', node('textarea'), form);
  deletablePaths.rows = 2; deletablePaths.maxLength = 16384;
  deletablePaths.placeholder = 'Only named Editable files; leave blank to disallow deletion';
  const limits = node('div', '', 'workspace-task-limits');
  const writes = field('Write attempts', node('input'), limits);
  const runs = field('Test attempts', node('input'), limits);
  for (const input of [writes, runs]) { input.type = 'number'; input.min = '0'; input.max = '32'; }
  const commandList = node('div', '', 'workspace-task-commands');
  const controls = [], continuationControls = [];
  const button = (text, fn) => { const b = node('button', text, 'button secondary'); b.type = 'button'; b.addEventListener('click', fn); return b; };
  let experimentId = '', rows = [], loaded = false, busy = false, next = null, signature = '';
  let permissionRequest = '', permissionExecutionRequest = '', refreshPending = false;
  let latest = client.state(handle);
  const initial = latest.workspaceTaskDraft;
  let continueRequestId = initial?.continueRequestId ?? '';
  const continuationNotice = node('p', '', 'conversation-help');
  const fresh = button('Use new permission instead', () => { continueRequestId = ''; save(); });
  let draftErrorShown = Boolean(latest.workspaceTaskDraftError);
  enabled.checked = Boolean(initial?.enabled || latest.workspaceTaskDraftError); paths.value = initial?.paths ?? '';
  deletablePaths.value = initial?.deletablePaths ?? '';
  writes.value = initial?.maxWrites ?? '2'; runs.value = initial?.maxRuns ?? '1';
  const save = () => {
    try {
      client.setWorkspaceTaskDraft(handle, !enabled.checked ? null : continueRequestId
        ? {enabled:true, continueRequestId} : {enabled:true, experimentId,
          paths:paths.value, maxWrites:writes.value, maxRuns:runs.value,
          ...(deletablePaths.value ? {deletablePaths:deletablePaths.value} : {}),
          commands:rows.map(r => ({arguments:r.args.value, timeout:r.timeout.value}))});
      if (draftErrorShown) status.textContent = enabled.checked ? 'Permission draft corrected.' : 'Permission disabled for the next message.';
      draftErrorShown = false;
    } catch (error) { draftErrorShown = true; status.textContent = error.message; }
    updateControls();
  };
  const addCommand = (value = {arguments:'-m\nunittest\ndiscover', timeout:'20'}) => {
    const row = node('div', '', 'workspace-task-command');
    const args = field('Python arguments (one per line)', node('textarea'), row); args.rows = 3; args.maxLength = 16384; args.value = value.arguments;
    const timeout = field('Timeout (seconds)', node('input'), row); timeout.type = 'number'; timeout.min = '1'; timeout.max = '30'; timeout.value = value.timeout;
    const record = {row, args, timeout};
    record.remove = button('Remove command', () => { rows = rows.filter(r => r !== record); row.remove(); save(); });
    row.append(record.remove); rows.push(record); commandList.append(row);
    args.addEventListener('input', save); timeout.addEventListener('input', save);
  };
  for (const c of initial?.commands ?? [{arguments:'-m\nunittest\ndiscover', timeout:'20'}]) addCommand(c);
  const add = button('Add test command', () => { if (rows.length < 8) { addCommand(); save(); } });
  const refresh = button('Refresh permissions', () => load());
  const earlier = button('Earlier permissions', () => load(next)); earlier.hidden = true;
  const receipts = node('div', '', 'workspace-task-receipts');
  const actions = node('div', '', 'wo-actions'); actions.append(refresh, earlier);
  form.append(node('small', 'Paths are relative to the copy, one per line. Empty list means no file edits.', 'creator-field-help'));
  const testHelp = node('p', 'Python runs offline with 256 MiB memory and 16 processes. Each line is one exact argument, not a shell command. Failed attempts count toward the limits.', 'conversation-help');
  const body = node('div', '', 'workspace-task-body');
  body.append(help, copy, enableLabel, continuationNotice, fresh, form, limits, commandList, add, testHelp, actions, status, receipts);
  panel.append(body);
  for (const input of [enabled, paths, deletablePaths, writes, runs]) input.addEventListener('input', save);
  function updateControls() {
    const editable = loaded && Boolean(experimentId) && latest.sendAllowed;
    enabled.disabled = !editable;
    for (const input of [paths, deletablePaths, writes, runs, ...rows.flatMap(r => [r.args,r.timeout,r.remove])]) input.disabled = !editable || !enabled.checked;
    form.hidden = limits.hidden = commandList.hidden = add.hidden = testHelp.hidden = !enabled.checked || Boolean(continueRequestId);
    continuationNotice.hidden = fresh.hidden = !enabled.checked || !continueRequestId;
    continuationNotice.textContent = continueRequestId
      ? `Continue request ${continueRequestId} with its remaining permission. Files, commands, attempt counts and expiry stay shared; nothing is renewed.` : '';
    fresh.disabled = !editable;
    for (const control of continuationControls) control.disabled = busy || !editable;
    add.disabled = !editable || rows.length >= 8;
    refresh.disabled = earlier.disabled = busy;
    for (const c of controls) c.disabled = busy;
  }
  async function load(before = null) {
    if (busy || !isMounted()) return;
    busy = true; updateControls(); status.textContent = 'Reading saved permissions…';
    try {
      const result = await client.workspaceTaskStatus(handle, before);
      if (!isMounted()) return;
      experimentId = result.experiment_id ?? ''; loaded = true;
      copy.textContent = experimentId ? `Copy: ${experimentId}` : 'Create a workspace copy and open its conversation to allow edits.';
      receipts.replaceChildren(); controls.length = 0; continuationControls.length = 0;
      for (const g of result.grants) {
        const label = g.state === 'pending_message' ? 'Waiting for message' : g.state;
        const receipt = node('details'); receipt.append(node('summary', `${label} · ${g.writes_used}/${g.options.max_writes} writes · ${g.runs_used}/${g.options.max_runs} tests`));
        if (g.state === 'pending_message') receipt.append(node('p', 'Its message was never received, so nothing has used this permission. Sending again from here creates a new request with its own permission; revoke this one if it is no longer needed.', 'conversation-help'));
        receipt.append(node('p', `Request: ${g.request_id} · Expires ${new Date(g.expires_at_ms).toLocaleString()}`, 'conversation-help'),
          node('pre', JSON.stringify(g.options, null, 2), 'media-json'));
        if (g.state === 'active' && g.options.experiment_id === experimentId &&
            (g.writes_used < g.options.max_writes || g.runs_used < g.options.max_runs)) {
          const reuse = button('Use remaining permission for next message', () => {
            if (reuse.disabled) return;
            continueRequestId = g.request_id; enabled.checked = true; save();
          });
          receipt.append(reuse); continuationControls.push(reuse);
        }
        if (g.state === 'active' || g.state === 'pending_message') {
          const revoke = button('Revoke permission', async () => {
            if (busy) return; busy = true; updateControls();
            let revoked = false;
            try { await client.revokeWorkspaceTask(handle, g.request_id); revoked = true; }
            catch (error) { if (isMounted()) status.textContent = `Revocation unconfirmed: ${error.message}`; }
            finally {
              busy = false;
              if (isMounted()) {
                updateControls();
                if (refreshPending) refreshSaved();
                else if (revoked) void load(before);
              }
            }
          });
          receipt.append(revoke); controls.push(revoke);
        }
        receipts.append(receipt);
      }
      next = result.next_before_sequence; earlier.hidden = next === null;
      status.textContent = result.grants.length ? 'Saved permissions shown below. Revocation stops future effects; it does not undo completed work.' : 'No saved permissions on this page.';
      const selectedGrant = continueRequestId ? result.grants.find(g => g.request_id === continueRequestId) : null;
      if (selectedGrant && !(selectedGrant.state === 'active' && selectedGrant.options.experiment_id === experimentId &&
          (selectedGrant.writes_used < selectedGrant.options.max_writes || selectedGrant.runs_used < selectedGrant.options.max_runs))) {
        continueRequestId = '';
      }
      save();
    } catch (error) { if (isMounted()) status.textContent = `Permission status unavailable: ${error.message}`; }
    finally {
      busy = false;
      if (isMounted()) { updateControls(); refreshSaved(); }
    }
  }
  function refreshSaved() {
    if (!refreshPending || busy || !panel.open || !isMounted()) return;
    refreshPending = false;
    void load();
  }
  panel.addEventListener('toggle', () => {
    if (panel.open && !loaded) refreshPending = true;
    refreshSaved();
  });
  return {element:panel, update(snapshot) {
    latest = snapshot;
    continueRequestId = snapshot.workspaceTaskDraft?.continueRequestId ?? '';
    // Keep invalid fields visible for correction; an error still blocks Send.
    // A sent or explicitly disabled draft clears both the checkbox and the error.
    enabled.checked = Boolean(snapshot.workspaceTaskDraft?.enabled || snapshot.workspaceTaskDraftError);
    if (snapshot.workspaceTaskDraftError) {
      draftErrorShown = true;
      status.textContent = `${snapshot.workspaceTaskDraftError} Edit the fields or turn off permission.`;
    } else if (draftErrorShown) {
      draftErrorShown = false;
      status.textContent = enabled.checked ? 'Permission draft corrected.' : 'Workspace permission disabled for the next message.';
    }
    // Read only after the host confirms the grant, once for this request.
    // Queue behind an older status read; a closed panel refreshes when opened.
    const requestId = snapshot.activeTurn?.requestId;
    const authorized = requestId && snapshot.activityTurns?.some(turn => turn.requestId === requestId &&
      turn.entries?.some(entry => entry.activity_id === 'workspace-task-authorization' &&
        entry.kind === 'system' && entry.status === 'completed'));
    if (authorized && requestId !== permissionRequest) {
      permissionRequest = requestId; refreshPending = true;
    }
    // Authorization precedes saving the input. A first model event proves the
    // input is accepted, so replace any early 'Waiting for message' projection.
    const executing = requestId && permissionRequest === requestId &&
      snapshot.activityTurns?.some(turn => turn.requestId === requestId &&
        turn.entries?.some(entry => entry.kind === 'model' &&
          ['running', 'completed'].includes(entry.status)));
    if (executing && permissionExecutionRequest !== requestId) {
      permissionExecutionRequest = requestId; refreshPending = true;
    }
    const current = `${snapshot.phase}:${snapshot.turns?.at(-1)?.requestId ?? ''}`;
    if (signature && current !== signature && snapshot.phase === 'ready') refreshPending = true;
    signature = current; updateControls(); refreshSaved();
  }};
}
