const el = (tag, text = '', cls = '') => {const node = document.createElement(tag); node.textContent = text; node.className = cls; return node;};

function activity(status) {
  let active = true, generation = 0, controller = null, busy = false;
  const controls = new Set();
  return {controls, busy: () => busy,
    async run(message, operation, done) {
      if (!active || busy) return;
      busy = true; const current = ++generation; controller = new AbortController();
      for (const control of controls) control.disabled = true;
      status.textContent = message; status.className = 'creator-field-help';
      try {const value = await operation(controller.signal); if (active && current === generation) done(value);}
      catch (error) {if (active && current === generation) {status.textContent = error.message || String(error); status.className = 'inline-error';}}
      finally {if (current === generation) {busy = false; controller = null; for (const control of controls) control.disabled = false;}}
    },
    suspend() {active = false; generation++; controller?.abort(); controller = null; busy = false; for (const control of controls) control.disabled = false;},
    resume() {active = true;},
  };
}

export function createExtensionInstallControls(client, job, onChanged = () => {}) {
  const root = el('details', '', 'creator-advanced'); root.append(el('summary', 'Install or replace'));
  const body = el('div', '', 'work-stack'); root.append(body);
  body.append(el('p', 'Stop Comfy before applying. An existing package is retained for rollback. Source files and dependencies are checked again before replacement.', 'creator-field-help'));
  const label = el('label', 'Package name', 'creator-field-label'), name = el('input', '', 'creator-input');
  name.value = job.request.package_name || job.request.repository.split('/').at(-1); name.maxLength = 200; name.setAttribute('aria-label', 'Package name'); label.append(name);
  const enableLabel = el('label', '', 'creator-check'), enabled = el('input', '', 'creator-checkbox'); enabled.type = 'checkbox'; enabled.checked = false;
  enableLabel.append(enabled, el('span', 'Enable at next start'));
  body.append(label, enableLabel, el('p', 'Leave unchecked to install disabled. Enabled extensions run third-party code when Comfy starts.', 'creator-field-help'));
  const review = el('button', 'Review installation', 'button secondary'); review.type = 'button';
  const status = el('p', '', 'creator-field-help'); status.setAttribute('role', 'status');
  const result = el('div'), actions = el('div', '', 'creator-actions'); actions.append(review); body.append(actions, status, result);
  const work = activity(status); [name, enabled, review].forEach(node => work.controls.add(node));
  let apply = null, preferredTransaction = null;
  function clear() {if (apply) work.controls.delete(apply); apply = null; result.replaceChildren();}
  name.addEventListener('input', clear); enabled.addEventListener('change', clear);
  review.addEventListener('click', () => {
    clear(); const request = {operation_id: job.operation_id, name: name.value.trim(), enabled: enabled.checked};
    return work.run('Checking source, dependencies and existing package…',
      signal => client.extensionPublication('install_review', request, {signal}), plan => {
        result.append(el('p', `${plan.old ? 'Replace' : 'Install'} ${plan.target_name} · ${(plan.new.size_bytes/1048576).toFixed(2)} MiB. ${plan.old ? 'The previous copy stays available for rollback.' : 'No existing package will be replaced.'}`, 'creator-field-help'));
        if (!plan.can_apply) {
          for (const blocker of plan.dependencies.blockers.slice(0, 20)) result.append(el('p', `${blocker.source}: ${blocker.detail}`, 'inline-error'));
          status.textContent = 'Dependencies require a qualified environment update. Installation is blocked.'; return;
        }
        apply = el('button', 'Apply installation', 'button secondary'); apply.type = 'button'; work.controls.add(apply); result.append(apply);
        apply.addEventListener('click', () => work.run('Publishing reviewed source…',
          signal => client.extensionPublication('install', {...request, expected_sha256: plan.review_sha256, confirmed: true}, {signal}), value => {
            preferredTransaction = value.transaction_id;
            clear(); status.textContent = `Installed ${value.target_name}. ${request.enabled ? 'Start Comfy to verify its nodes.' : 'Enable it when ready to verify its nodes.'}`; onChanged();
          }));
        status.textContent = 'Review complete. Apply when ready.';
      });
  });
  const verification = el('details', '', 'creator-advanced'); verification.append(el('summary', 'Check installed nodes'));
  const verifyBody = el('div', '', 'work-stack'); verification.append(verifyBody); body.append(verification);
  verifyBody.append(el('p', 'Enable the package and start Comfy first. Keep its source preparation for this check. This observes node registration; it does not run a workflow or load weights.', 'creator-field-help'));
  function select(title) {
    const label = el('label', title, 'creator-field-label'), control = el('select', '', 'creator-input');
    control.setAttribute('aria-label', title); label.append(control); verifyBody.append(label); return control;
  }
  const installed = select('Installed update'), instance = select('Running instance');
  const nodeLabel = el('label', 'Expected node classes, one per line', 'creator-field-label'), nodes = el('textarea', '', 'creator-input');
  nodes.rows = 3; nodes.maxLength = 12050; nodes.value = (job.request.expected_nodes || []).join('\n'); nodes.setAttribute('aria-label', 'Node classes to verify'); nodeLabel.append(nodes); verifyBody.append(nodeLabel);
  const reload = el('button', 'Refresh instances', 'button secondary'), check = el('button', 'Check nodes', 'button secondary'); reload.type = check.type = 'button';
  const verifyActions = el('div', '', 'creator-actions'); verifyActions.append(reload, check);
  const verifyStatus = el('p', '', 'creator-field-help'); verifyStatus.setAttribute('role', 'status'); const observed = el('div');
  verifyBody.append(verifyActions, verifyStatus, observed); const observation = activity(verifyStatus);
  [installed, instance, nodes, reload, check].forEach(control => observation.controls.add(control));
  function clearVerification() {
    observed.replaceChildren();
    verifyStatus.textContent = '';
    verifyStatus.className = 'creator-field-help';
  }
  installed.addEventListener('change', clearVerification);
  instance.addEventListener('change', clearVerification);
  nodes.addEventListener('input', clearVerification);
  function fill(control, rows, selected) {
    control.replaceChildren(); const empty = el('option', 'Choose…'); empty.value = ''; control.append(empty);
    for (const [id, title] of rows) {const option = el('option', title); option.value = id; control.append(option);}
    control.value = rows.some(([id]) => id === selected) ? selected : rows.length === 1 ? rows[0][0] : '';
  }
  const loadInstances = () => observation.run('Reading installed updates and running instances…', signal => Promise.all([
    client.extensionPublication('publications', {}, {signal}), client.instances({signal}),
  ]), ([history, current]) => {
    observed.replaceChildren();
    const matches = history.transactions.filter(row => row.phase === 'completed' && row.component.repository === job.request.repository
      && row.component.commit === job.commit && JSON.stringify(row.component.extras || []) === JSON.stringify(job.request.extras || []));
    fill(installed, matches.map(row => [row.transaction_id, `${row.name} · ${row.component.commit.slice(0, 12)}`]), preferredTransaction || installed.value);
    fill(instance, current.instances.map(row => [row.instance_id, `${row.instance_id} · generation ${row.generation}`]), instance.value);
    verifyStatus.textContent = !matches.length ? 'No retained installed update matches this source.' : !current.instances.length ? 'Start an enabled Comfy instance, then refresh.' : 'Choose the update and instance to check.';
  });
  reload.addEventListener('click', loadInstances); verification.addEventListener('toggle', () => {if (verification.open) loadInstances();});
  check.addEventListener('click', () => {
    const nodeClasses = nodes.value.split('\n').map(value => value.trim()).filter(Boolean);
    if (!installed.value || !instance.value || !nodeClasses.length) {verifyStatus.textContent = 'Choose an installed update, a running instance and at least one node class.'; return;}
    return observation.run('Checking source files and live node ownership…', signal => client.extensionPublication('verify', {
      operation_id: job.operation_id, transaction_id: installed.value, instance_id: instance.value, node_classes: nodeClasses,
    }, {signal}), result => {
      observed.replaceChildren();
      for (const row of result.nodes) observed.append(el('p', `${row.class_type}: ${row.status.replaceAll('_', ' ')}${row.python_module ? ` · ${row.python_module}` : ''}`, row.status === 'available' ? 'creator-field-help' : 'inline-error'));
      verifyStatus.textContent = result.all_nodes_available ? `Expected nodes are registered by this extension in generation ${result.instance_generation}. Workflow execution still needs its own check.` : 'Some expected nodes are missing or belong to a different extension.';
      onChanged();
    });
  });
  const suspend = () => {work.suspend(); observation.suspend();};
  return {element: root, busy: () => work.busy() || observation.busy(), suspend, dispose: suspend, resume() {work.resume(); observation.resume();}};
}

export function createExtensionPublicationHistory(client) {
  const root = el('details', '', 'creator-advanced'); root.append(el('summary', 'Updates & recovery'));
  const body = el('div', '', 'work-stack'); root.append(body);
  body.append(el('p', 'Rollback restores the previous package, including its enabled state. Delete a snapshot only when you no longer need that rollback. Installed extensions are preserved.', 'creator-field-help'));
  const refresh = el('button', 'Refresh updates', 'button secondary'); refresh.type = 'button';
  const status = el('p', '', 'creator-field-help'); status.setAttribute('role', 'status'); const list = el('div', '', 'work-stack'); const actions = el('div', '', 'creator-actions'); actions.append(refresh); body.append(actions, status, list);
  const work = activity(status); work.controls.add(refresh);
  function draw(value) {
    list.replaceChildren(); work.controls.clear(); work.controls.add(refresh);
    for (const item of value.transactions) {
      const row = el('section', '', 'creator-section'); row.append(el('strong', item.name), el('p', `${item.phase} · ${item.component.commit.slice(0, 12)}`, 'creator-field-help'));
      if (item.verification) row.append(el('p', `Last node check: ${item.verification.all_nodes_available ? 'expected nodes found' : 'needs attention'} · ${item.verification.instance_id}, generation ${item.verification.instance_generation}. Recheck after another restart.`, 'creator-field-help'));
      const actions = el('div', '', 'creator-actions'), detail = el('div'); row.append(actions, detail); list.append(row);
      function button(title, parent, handler) {const node = el('button', title, 'button secondary'); node.type = 'button'; work.controls.add(node); node.addEventListener('click', handler); parent.append(node); return node;}
      const incomplete = ['staging', 'publishing', 'rolling_back'].includes(item.phase) || value.pending_transaction_id === item.transaction_id;
      if (incomplete) {
        let confirm = false;
        const recover = button('Recover interrupted update', actions, () => {
          if (!confirm) {confirm = true; recover.textContent = 'Confirm recovery'; detail.replaceChildren(el('p', 'Restores the prior package or finishes an interrupted rollback. Saved copies are preserved for inspection.', 'creator-field-help')); return;}
          return work.run('Recovering the interrupted update…', async signal => {
            await client.extensionPublication('recover', {transaction_id: item.transaction_id, confirmed: true}, {signal});
            return client.extensionPublication('publications', {}, {signal});
          }, draw);
        });
      } else if (!value.recovery_required) {
        function reviewed(kind) {
          const rollback = kind === 'rollback';
          let confirm = null;
          button(rollback ? 'Review rollback' : 'Review snapshot deletion', actions, () => {
            if (confirm) work.controls.delete(confirm); confirm = null; detail.replaceChildren();
            return work.run('Checking retained and installed files…',
              signal => client.extensionPublication(rollback ? 'rollback_review' : 'snapshot_review', {transaction_id: item.transaction_id}, {signal}), review => {
                detail.append(el('p', rollback ? (review.restore_name ? `Restore ${review.restore_name}. The displaced current copy is retained.` : 'Remove this new installation from Comfy. Its files are retained in the snapshot.')
                  : `Delete ${(review.size_bytes/1048576).toFixed(2)} MiB of retained files. Installed extensions stay unchanged.`, 'creator-field-help'));
                confirm = button(rollback ? 'Apply rollback' : 'Delete snapshot', detail, () => work.run(rollback ? 'Restoring the previous package…' : 'Deleting retained files…', async signal => {
                  await client.extensionPublication(rollback ? 'rollback' : 'snapshot_discard', {transaction_id: item.transaction_id, expected_sha256: review.review_sha256, confirmed: true}, {signal});
                  return client.extensionPublication('publications', {}, {signal});
                }, draw));
                status.textContent = 'Review complete. Confirm the change below.';
              });
          });
        }
        if (item.phase === 'completed') reviewed('rollback');
        if (['completed', 'recovered', 'rolled_back'].includes(item.phase)) reviewed('discard');
      }
    }
    status.textContent = value.recovery_required ? 'An interrupted update needs recovery. Comfy changes may be blocked until it is resolved.' : `${value.transactions.length} of ${value.limit} update snapshots retained.`;
  }
  const load = () => work.run('Reading extension updates…', signal => client.extensionPublication('publications', {}, {signal}), draw);
  refresh.addEventListener('click', load); root.addEventListener('toggle', () => {if (root.open) load();});
  return {element: root, suspend: () => work.suspend(), dispose: () => work.suspend(), resume() {work.resume(); if (root.open) load();}, refresh() {if (root.open) return load();}};
}
