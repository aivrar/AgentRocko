// Explicit proposed procedure capture. Saving never activates a skill.
import { createSkillLifecyclePanel } from './skill-lifecycle-panel.js';
export function createSkillCandidatePanel({ governanceClient, owner, visible = () => true }) {
  const node = (tag, text = '') => {
    const value = document.createElement(tag); value.textContent = text; return value;
  };
  const element = node('div'); element.className = 'work-stack'; element.hidden = false;
  const capture = node('details'); capture.className = 'panel work-stack'; capture.hidden = true;
  element.append(capture);
  capture.append(node('summary', 'Save a proposed skill'));
  capture.append(node('p', 'Keep a reusable procedure with this saved work. It stays inactive until qualification and independent review. Saving is not evidence that it improves performance.'));
  const form = node('form'); form.className = 'work-stack';
  const field = (label, input) => {
    if (input.type === 'checkbox') {
      const wrap = node('label'); wrap.className = 'creator-check';
      input.className = 'creator-checkbox'; input.setAttribute('aria-label', label);
      wrap.append(input, node('span', label)); return wrap;
    }
    const wrap = node('label', label); wrap.className = 'work-stack';
    input.className = 'creator-input'; input.setAttribute('aria-label', label); wrap.append(input); return wrap;
  };
  const source = node('select'), name = node('input'), description = node('input'), procedure = node('textarea');
  name.maxLength = 64; description.maxLength = 512; procedure.maxLength = 4096; procedure.rows = 5;
  name.placeholder = 'check-saved-results';
  form.append(field('Saved task', source), field('Skill name', name), field('When it helps', description), field('Proposed steps', procedure));
  const provenance = node('p'); provenance.className = 'muted';
  const status = node('p'); status.className = 'inline-notice'; status.setAttribute('aria-live', 'polite');
  const error = node('p'); error.className = 'inline-error'; error.setAttribute('role', 'alert'); error.hidden = true;
  const save = node('button', 'Save candidate'); save.type = 'submit'; save.className = 'button secondary';
  const discard = node('button', 'New draft'); discard.type = 'button'; discard.className = 'button secondary'; discard.hidden = true;
  const actions = node('div'); actions.className = 'creator-actions'; actions.append(save, discard);
  form.append(provenance, actions, status, error); capture.append(form);
  let workflow = null, busy = false, pending = null, controller = null, epoch = 0, disposed = false;
  const catalog = node('details'); catalog.className = 'panel work-stack';
  catalog.append(node('summary', 'Find skills'));
  catalog.append(node('p', 'Search compact descriptions across built-in skills, qualified publications, donor references and your proposals. References and proposals stay inactive; finding a skill does not enable it.'));
  const catalogForm = node('form'); catalogForm.className = 'work-stack';
  const catalogQuery = node('input'); catalogQuery.maxLength = 512; catalogQuery.placeholder = 'video render, speech, music...';
  const catalogSource = node('select'), catalogState = node('select'), catalogRole = node('input'); catalogRole.maxLength = 128;
  for (const [value, label] of [['', 'All sources'], ['builtin', 'Built-in'], ['published', 'Qualified publications'],
    ['reference', 'Donor references'], ['candidate', 'Saved proposals']]) {
    const option = node('option', label); option.value = value; catalogSource.append(option);
  }
  for (const [value, label] of [['', 'All statuses'], ['available', 'Available'], ['disabled', 'Disabled'],
    ['published', 'Published'], ['reference_only', 'Reference only'], ['candidate', 'Inactive proposal'], ['archived', 'Archived proposal']]) {
    const option = node('option', label); option.value = value; catalogState.append(option);
  }
  const search = node('button', 'Search skills'); search.type = 'submit'; search.className = 'button secondary';
  catalogForm.append(field('Search skills by name or purpose', catalogQuery), field('Skill source', catalogSource),
    field('Skill status', catalogState), field('Skill role (optional)', catalogRole), search);
  const catalogRows = node('div'); catalogRows.className = 'work-stack';
  const catalogStatus = node('p'); catalogStatus.className = 'inline-notice'; catalogStatus.setAttribute('aria-live', 'polite');
  const catalogNext = node('button', 'Next skills'); catalogNext.type = 'button'; catalogNext.className = 'button secondary'; catalogNext.hidden = true;
  catalog.append(catalogForm, catalogRows, catalogNext, catalogStatus); element.append(catalog);
  let catalogController = null, catalogEpoch = 0, catalogCursor = null, catalogFilters = null;
  const loadCatalog = async (continuing = false) => {
    if (disposed || !visible() || typeof governanceClient.skillCatalog !== 'function') return;
    catalogController?.abort(); const version = ++catalogEpoch;
    catalogController = new AbortController(); search.disabled = true; catalogNext.disabled = true;
    if (!continuing) catalogFilters = { query: catalogQuery.value.trim(), source: catalogSource.value || null,
      status: catalogState.value || null, roleId: catalogRole.value.trim() || null };
    catalogStatus.textContent = 'Searching skill metadata...';
    try {
      const result = await governanceClient.skillCatalog(owner, { ...catalogFilters,
        cursor: continuing ? catalogCursor : null, signal: catalogController.signal });
      if (disposed || version !== catalogEpoch) return;
      catalogRows.replaceChildren(); catalogCursor = result.next_cursor; catalogNext.hidden = !catalogCursor;
      for (const row of result.entries) {
        const item = node('div'); item.className = 'work-stack';
        item.append(node('strong', row.skill_id), node('p', `${row.source} / ${row.status}`), node('p', row.description));
        if (row.allowed_roles.length) item.append(node('p', 'Roles: ' + row.allowed_roles.join(', ') +
          (row.allowed_role_count > row.allowed_roles.length ? ' (more in exact definition)' : '')));
        if (row.required_tools.length) item.append(node('p', 'Tools: ' + row.required_tools.join(', ') +
          (row.required_tool_count > row.required_tools.length ? ' (more in exact definition)' : '')));
        if (row.selected_phase_count) item.append(node('p', 'Selected in: ' + row.selected_phases.join(', ')));
        catalogRows.append(item);
      }
      catalogStatus.textContent = result.entries.length ? `${result.entries.length} skills on this page. Full instructions load only when needed.`
        : catalogCursor ? 'No matches in this bounded scan. Continue with Next skills.' : 'No matching skills.';
      if (result.unavailable_sources.length) catalogStatus.textContent += ' Unavailable sources: ' + result.unavailable_sources.join(', ') + '.';
    } catch (failure) {
      if (disposed || version !== catalogEpoch || failure.name === 'AbortError') return;
      catalogCursor = null; catalogNext.hidden = true; catalogRows.replaceChildren(); catalogStatus.textContent = failure.message;
    } finally { if (version === catalogEpoch) { search.disabled = false; catalogNext.disabled = false; } }
  };
  catalogForm.addEventListener('submit', event => { event.preventDefault(); return loadCatalog(); });
  catalogNext.addEventListener('click', () => loadCatalog(true));
  for (const input of [catalogQuery, catalogSource, catalogState, catalogRole]) input.addEventListener('input', () => {
    catalogController?.abort(); catalogEpoch++; catalogCursor = null; catalogNext.hidden = true;
    search.disabled = false; catalogRows.replaceChildren(); catalogStatus.textContent = 'Filters changed. Search to refresh.';
  });
  const inventory = node('details'); inventory.className = 'panel work-stack';
  inventory.append(node('summary', 'Saved proposed skills'));
  const refresh = node('button', 'Refresh candidates'); refresh.type = 'button'; refresh.className = 'button secondary';
  const archived = node('input'); archived.type = 'checkbox';
  const candidateQuery = node('input'); candidateQuery.maxLength = 512; candidateQuery.placeholder = 'Name or purpose';
  const candidates = node('div'); candidates.className = 'work-stack';
  const inventoryStatus = node('p'); inventoryStatus.className = 'inline-notice'; inventoryStatus.setAttribute('aria-live', 'polite');
  const next = node('button', 'Next candidates'); next.type = 'button'; next.className = 'button secondary'; next.hidden = true;
  inventory.append(field('Search saved proposals', candidateQuery), field('Include archived candidates', archived), refresh, candidates, next, inventoryStatus);
  element.append(inventory);
  const lifecycle = createSkillLifecyclePanel({ governanceClient, owner, visible });
  element.append(lifecycle.element);
  let inventoryController = null, inventoryEpoch = 0, cursor = null;
  candidateQuery.addEventListener('input', () => { inventoryController?.abort(); inventoryEpoch++; cursor = null; next.hidden = true; refresh.disabled = false; candidates.replaceChildren(); inventoryStatus.textContent = 'Search changed. Refresh candidates to apply.'; });
  const loadCandidates = async (after = null) => {
    if (disposed || !visible() || typeof governanceClient.skillCandidates !== 'function') return;
    inventoryController?.abort(); const version = ++inventoryEpoch;
    inventoryController = new AbortController(); refresh.disabled = true; next.disabled = true;
    inventoryStatus.textContent = 'Reading saved candidates...';
    try {
      const result = await governanceClient.skillCandidates(owner, { afterPackageId: after,
        includeArchived: archived.checked, query: candidateQuery.value.trim(), signal: inventoryController.signal });
      if (version !== inventoryEpoch || disposed) return;
      candidates.replaceChildren(); cursor = result.next_after_package_id; next.hidden = !cursor;
      inventoryStatus.textContent = `${result.retained_count} retained / ${result.retained_limit}. Archive retains evidence. Delete an archived proposal to reclaim storage; qualified or published evidence is protected.`;
      if (result.legacy_index_complete === false) inventoryStatus.textContent += ' Some older packages were not indexed; recapture their saved work to include them.';
      for (const row of result.candidates) {
        const item = node('div'); item.className = 'work-stack';
        item.append(node('strong', row.name + (row.archived ? ' (archived)' : '')), node('p', row.description));
        const inspect = node('button', 'Inspect ' + row.name); inspect.type = 'button'; inspect.className = 'button secondary';
        const details = node('pre'); details.hidden = true; details.className = 'code-output';
        inspect.addEventListener('click', async () => {
          inspect.disabled = true;
          try {
            const saved = await governanceClient.skillCandidates(owner, { packageId: row.package_id,
              signal: inventoryController.signal });
            if (version !== inventoryEpoch || disposed) return;
            details.textContent = saved.deleted ? 'This proposal was explicitly deleted.' : saved.candidates[0].instructions ?? 'Cleanup is pending; retry the exact deletion.'; details.hidden = false;
          } catch (failure) { if (version === inventoryEpoch && !disposed) inventoryStatus.textContent = failure.message; }
          finally { inspect.disabled = false; }
        });
        item.append(inspect, details);
        if (!row.archived) {
          const archive = node('button', 'Archive ' + row.name); archive.type = 'button'; archive.className = 'button secondary';
          archive.addEventListener('click', async () => {
            archive.disabled = true;
            try {
              const saved = await governanceClient.manageOrchestrator({ action: 'archive_skill_candidate', capsule_id: owner,
                package_id: row.package_id, expected_package_sha256: row.package_sha256 }, { signal: inventoryController.signal });
              if (version !== inventoryEpoch || disposed) return;
              if (saved.archived !== true || saved.evidence_retained !== true || saved.activation_changed !== false) throw new Error('Archive was not confirmed. Refresh before retrying.');
              await loadCandidates();
            } catch (failure) { if (version === inventoryEpoch && !disposed) inventoryStatus.textContent = failure.message; }
            finally { archive.disabled = false; }
          });
          item.append(archive);
          const send = node('button', 'Send ' + row.name + ' to qualification'); send.type = 'button'; send.className = 'button secondary';
          const sendOk = node('input'); sendOk.type = 'checkbox'; send.disabled = true;
          const sendStatus = node('p'); sendStatus.className = 'inline-notice'; sendStatus.setAttribute('aria-live', 'polite');
          let sending = false;
          item.append(field('Confirm sending ' + row.name + ' to qualification', sendOk));
          sendOk.addEventListener('change', () => { send.disabled = sending || !sendOk.checked || version !== inventoryEpoch || disposed; });
          send.addEventListener('click', async () => {
            if (sending || !sendOk.checked) return;
            if (version !== inventoryEpoch || disposed) { sendStatus.textContent = 'Inventory changed. Refresh before sending.'; return; }
            sending = true; send.disabled = true; sendStatus.textContent = 'Sending ' + row.name + ' to qualification...';
            try {
              const saved = await governanceClient.manageOrchestrator({ action: 'propose_skill_candidate', capsule_id: owner,
                package_id: row.package_id, expected_package_sha256: row.package_sha256 }, { signal: inventoryController.signal });
              if (version !== inventoryEpoch || disposed) return;
              if (typeof saved.learned_artifact_id !== 'string' || saved.activation_performed !== false) throw new Error('Qualification proposal was not confirmed. Refresh before retrying.');
              sendStatus.textContent = `${row.name}: ${saved.learned_status} artifact ${saved.learned_artifact_id}. ${saved.next_step}`;
            } catch (failure) { if (version === inventoryEpoch && !disposed) sendStatus.textContent = failure.message; }
            finally { sending = false; if (version !== inventoryEpoch || disposed) { send.disabled = true; sendStatus.textContent = 'Inventory changed while sending. Refresh to see the result.'; } else send.disabled = !sendOk.checked; }
          });
          item.append(send, sendStatus);
        }
        if (row.archived) {
          const remove = node('button', 'Delete archived ' + row.name); remove.type = 'button'; remove.className = 'button secondary';
          const confirm = node('input'); confirm.type = 'checkbox';
          let deleting = false;
          item.append(field('Confirm deletion of ' + row.name, confirm));
          remove.disabled = true;
          confirm.addEventListener('change', () => { remove.disabled = deleting || !confirm.checked || version !== inventoryEpoch || disposed; });
          remove.addEventListener('click', async () => {
            if (deleting || !confirm.checked || version !== inventoryEpoch || disposed) return;
            deleting = true;
            remove.disabled = true;
            try {
              const saved = await governanceClient.manageOrchestrator({ action: 'delete_skill_candidate', capsule_id: owner,
                package_id: row.package_id, expected_package_sha256: row.package_sha256 }, { signal: inventoryController.signal });
              if (version !== inventoryEpoch || disposed) return;
              if (saved.deleted !== true || saved.cleanup_complete !== true || saved.activation_changed !== false) throw new Error('Deletion was not confirmed. Refresh before retrying.');
              await loadCandidates();
            } catch (failure) { if (version === inventoryEpoch && !disposed) inventoryStatus.textContent = failure.message; }
            finally { deleting = false; remove.disabled = version !== inventoryEpoch || disposed || !confirm.checked; }
          });
          item.append(remove);
        }
        candidates.append(item);
      }
    } catch (failure) { if (version === inventoryEpoch && !disposed) inventoryStatus.textContent = failure.message || String(failure); }
    finally { if (version === inventoryEpoch) { refresh.disabled = false; next.disabled = false; } }
  };
  refresh.addEventListener('click', () => loadCandidates());
  archived.addEventListener('change', () => loadCandidates());
  next.addEventListener('click', () => { if (cursor) loadCandidates(cursor); });
  const eligible = () => workflow?.owner_capsule_id === owner && workflow.resource_status === 'clear' && ['accepted', 'blocked', 'cancelled'].includes(workflow.status);
  const sync = () => {
    const disabled = busy || !!pending;
    for (const input of [source, name, description, procedure]) input.disabled = disabled;
    save.disabled = busy || !eligible() || !source.value || !visible() || disposed;
    save.textContent = busy ? 'Saving...' : pending ? 'Retry exact save' : 'Save candidate';
    discard.hidden = !pending; discard.disabled = busy;
    capture.setAttribute('aria-busy', String(busy));
  };
  const showSource = () => {
    const receipt = workflow?.outputs?.[source.value];
    provenance.textContent = receipt ? `Source: ${workflow.workflow_id} / ${source.value}. Output SHA-256: ${receipt.artifact.sha256}. ${workflow.status === 'accepted' ? 'Source work reviewed; procedure not qualified.' : `Source work ${workflow.status} (not accepted); procedure not qualified.`}` : '';
  };
  source.addEventListener('change', showSource);
  discard.addEventListener('click', () => { if (!busy) { pending = null; error.textContent = ''; error.hidden = true; status.textContent = ''; sync(); } });
  form.addEventListener('submit', async event => {
    event.preventDefault(); if (busy || !eligible() || !visible() || disposed) return;
    error.textContent = ''; error.hidden = true; let version = null;
    try {
      if (!pending) {
        if (!/^[a-z0-9]+(-[a-z0-9]+)*$/.test(name.value) || name.value.length > 64) throw new Error('Use a skill name with lowercase letters, digits and hyphens.');
        if (!description.value.trim() || description.value.length > 512 || !procedure.value.trim() || procedure.value.length > 4096) throw new Error('Add a short description and proposed steps.');
        const receipt = workflow.outputs[source.value];
        if (!receipt) throw new Error('Choose a saved worker output.');
        pending = { action: 'capture_skill_candidate', capsule_id: owner,
          workflow_id: workflow.workflow_id, expected_revision: workflow.revision,
          workload_id: source.value, expected_output_sha256: receipt.artifact.sha256,
          name: name.value, description: description.value, procedure: procedure.value };
      }
      version = ++epoch; const request = structuredClone(pending);
      controller = new AbortController(); busy = true; status.textContent = 'Saving proposed procedure and exact evidence...'; sync();
      const result = await governanceClient.manageOrchestrator(request, { signal: controller.signal });
      if (version !== epoch || disposed) return;
      if (result.status !== 'candidate_saved' || result.activation_performed !== false || result.qualification_performed !== false || typeof result.currently_published !== 'boolean' ||
          result.output_sha256 !== request.expected_output_sha256 || result.workflow_id !== request.workflow_id || typeof result.package_id !== 'string') {
        throw new Error('Candidate result was not confirmed. Retry the exact save.');
      }
      pending = null;
      const verb = result.replayed === true ? 'Already saved' : 'Saved';
      status.textContent = result.currently_published ? `${verb} candidate: ${result.package_id}. This exact package already has a qualified publication; existing routes are unchanged.`
        : `${verb} proposed candidate: ${result.package_id}. This save does not qualify or activate it. Held-out qualification, failure replay, canary and publication review are required before use.`;
    } catch (failure) { if (version === null || version === epoch) { error.textContent = failure.message || String(failure); error.hidden = false; } }
    finally { if (version === null || version === epoch) { busy = false; controller = null; sync(); } }
  });
  return {
    element,
    update(value) {
      const changed = workflow?.workflow_id !== value?.workflow_id;
      if (changed) {
        epoch++; controller?.abort(); busy = false; pending = null;
        name.value = ''; description.value = ''; procedure.value = ''; status.textContent = ''; error.textContent = ''; error.hidden = true;
      }
      workflow = value;
      capture.hidden = !value || value.owner_capsule_id !== owner || value.resource_status !== 'clear' ||
        !['accepted', 'blocked', 'cancelled'].includes(value.status);
      const selected = source.value;
      source.replaceChildren();
      for (const [id, receipt] of Object.entries(value?.outputs ?? {})) {
        if (receipt.role !== 'worker' || !/^[0-9a-f]{64}$/.test(receipt.artifact?.sha256 ?? '') || receipt.artifact.size_bytes > 32768) continue;
        const option = node('option', id); option.value = id; source.append(option);
      }
      if ([...source.options].some(option => option.value === selected)) source.value = selected;
      capture.hidden ||= source.options.length === 0;
      showSource(); sync();
    },
    suspend() { lifecycle.suspend(); inventoryEpoch++; inventoryController?.abort(); catalogController?.abort(); catalogEpoch++; search.disabled = false; catalogNext.disabled = false; refresh.disabled = false; next.disabled = false; epoch++; controller?.abort(); busy = false; if (pending) status.textContent = 'Save not confirmed. Retry the exact save when ready.'; sync(); },
    dispose() { disposed = true; this.suspend(); lifecycle.dispose(); },
  };
}
