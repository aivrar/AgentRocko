import {createExtensionInstallControls, createExtensionPublicationHistory} from './comfy-extension-publications.js';

export function createComfyExtensionPreparations(client) {
  const el = (tag, text = '', cls = '') => {const node = document.createElement(tag); node.textContent = text; node.className = cls; return node;};
  const root = el('details', '', 'creator-advanced'); root.append(el('summary', 'Prepare extension source'));
  root.append(el('p', 'Download an exact public GitHub revision for review. This step does not install packages or execute extension code. Up to 16 preparations are retained; discard those you no longer need.', 'creator-field-help'));
  const fields = el('div', '', 'creator-form-grid two');
  function field(title, maximum, placeholder) {
    const label = el('label', title, 'creator-field-label'), input = el('input', '', 'creator-input');
    input.type = 'text'; input.maxLength = maximum; input.placeholder = placeholder; input.setAttribute('aria-label', title);
    label.append(input); fields.append(label); return input;
  }
  const repository = field('GitHub repository', 240, 'https://github.com/owner/repository');
  const ref = field('Revision (optional)', 128, 'Branch, tag or commit; blank uses the default branch');
  const extras = field('Optional features', 1024, 'Comma-separated names from the extension documentation');
  const packageName = field('Package name (optional)', 200, 'Blank uses the repository name');
  const nodeOptions = el('details', '', 'creator-advanced'); nodeOptions.append(el('summary', 'Expected nodes (optional)'));
  const nodeLabel = el('label', 'Exact node classes, one per line', 'creator-field-label');
  const expectedNodes = el('textarea', '', 'creator-input'); expectedNodes.rows = 3; expectedNodes.maxLength = 12050;
  expectedNodes.setAttribute('aria-label', 'Expected node classes'); nodeLabel.append(expectedNodes); nodeOptions.append(nodeLabel);
  const actions = el('div', '', 'creator-actions'), prepare = el('button', 'Prepare source', 'button secondary'), refresh = el('button', 'Refresh preparations', 'button secondary');
  prepare.type = refresh.type = 'button'; actions.append(prepare, refresh);
  const status = el('p', '', 'creator-field-help'); status.setAttribute('role', 'status');
  const list = el('div', '', 'work-stack'); root.append(fields, nodeOptions, actions, status, list);
  const history = createExtensionPublicationHistory(client); root.append(history.element);
  let installers = [];
  let active = true, busy = false, generation = 0, controller = null, timer = null, submitted = null, lastValue = null;
  const controls = new Set([prepare, refresh, repository, ref, extras, expectedNodes, packageName]);
  const stopTimer = () => {if (timer !== null) clearTimeout(timer); timer = null;};
  function schedule(value) {
    stopTimer();
    if (active && root.open && value.jobs.some(job => job.active)) timer = setTimeout(load, 1000);
  }
  async function run(message, operation, done) {
    if (!active || busy) return;
    stopTimer(); busy = true; const current = ++generation;
    for (const control of controls) control.disabled = true;
    status.textContent = message; status.className = 'creator-field-help'; controller = new AbortController();
    try {
      const value = await operation(controller.signal);
      if (active && generation === current) done(value);
    } catch (error) {
      if (active && generation === current) {status.textContent = error.message || String(error); status.className = 'inline-error';}
    } finally {
      if (generation === current) {busy = false; controller = null; for (const control of controls) control.disabled = false;}
    }
  }
  function draw(value) {
    lastValue = value;
    if (installers.some(panel => panel.busy())) {schedule(value); status.textContent = 'An extension review or change is still running.'; return;}
    installers.forEach(panel => panel.dispose()); installers = [];
    list.replaceChildren(); controls.clear(); [prepare, refresh, repository, ref, extras, expectedNodes, packageName].forEach(node => controls.add(node));
    for (const job of value.jobs) {
      const row = el('section', '', 'creator-section'); row.append(el('strong', job.request.repository));
      row.append(el('p', `${job.phase} · ${job.message}`, 'creator-field-help'));
      if (Number.isSafeInteger(job.bytes_done)) row.append(el('p', `${(job.bytes_done/1048576).toFixed(2)} MiB${job.total_bytes ? ` of ${(job.total_bytes/1048576).toFixed(2)} MiB` : ''}`, 'creator-field-help'));
      function button(label, click) {const node = el('button', label, 'button secondary'); node.type = 'button'; controls.add(node); row.append(node); node.addEventListener('click', click); return node;}
      if (job.active) button('Cancel preparation', () => run('Stopping acquisition…', async signal => {
        await client.extensionPreparation('cancel', {operation_id: job.operation_id}, {signal});
        return client.extensionPreparation('jobs', {}, {signal});
      }, draw));
      else if (!job.in_use) {
        if (job.state === 'prepared') button('Inspect source', () => run('Reading prepared source…',
          signal => client.extensionPreparation('result', {operation_id: job.operation_id}, {signal}), result => {
            report.replaceChildren(el('p', `Commit ${result.commit} · ${result.files.length} files · ${(result.total_bytes/1048576).toFixed(2)} MiB`, 'creator-field-help'));
            report.append(el('p', result.dependencies.declared_requirements_satisfied ? 'Declared requirements are satisfied. This source has not been installed or runtime-verified.' : 'Dependencies need attention. The shared Python environment was not changed.', 'creator-field-help'));
            for (const issue of result.dependencies.blockers.slice(0, 20)) report.append(el('p', `${issue.source}: ${issue.detail}`, 'inline-error'));
            for (const warning of result.dependencies.warnings) report.append(el('p', warning, 'creator-field-help'));
            status.textContent = 'Source receipt inspected.';
            if (lastValue) schedule(lastValue);
          }));
        let confirmed = false;
        const discard = button('Discard preparation', () => {
          if (!confirmed) {confirmed = true; discard.textContent = 'Confirm discard'; report.replaceChildren(el('p', 'Deletes only this preparation and its staged source. Installed extensions stay unchanged.', 'creator-field-help')); return;}
          run('Removing preparation…', async signal => {
            await client.extensionPreparation('discard', {operation_id: job.operation_id, removal_token: job.removal_token}, {signal});
            submitted = null; return client.extensionPreparation('jobs', {}, {signal});
          }, draw);
        });
      }
      const report = el('div'); row.append(report); list.append(row);
      if (job.state === 'prepared' && !job.in_use) {
        const installer = createExtensionInstallControls(client, job, () => history.refresh());
        installers.push(installer); row.append(installer.element);
      }
    }
    status.textContent = `${value.jobs.length} of ${value.limit} preparations retained.`;
    schedule(value);
  }
  function load() {return run('Checking preparations…', signal => client.extensionPreparation('jobs', {}, {signal}), draw);}
  prepare.addEventListener('click', () => {
    const request = {repository: repository.value.trim(), ref: ref.value.trim() || null,
      extras: extras.value.split(',').map(value => value.trim()).filter(Boolean),
      expected_nodes: expectedNodes.value.split('\n').map(value => value.trim()).filter(Boolean),
      package_name: packageName.value.trim() || null};
    if (!/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/?$/.test(request.repository)) {status.textContent = 'Enter a public GitHub repository URL.'; return;}
    const identity = JSON.stringify(request);
    if (submitted?.identity !== identity) submitted = {identity, key: crypto.randomUUID()};
    return run('Starting source preparation…', async signal => {
      await client.extensionPreparation('prepare', {...request, idempotency_key: submitted.key}, {signal});
      return client.extensionPreparation('jobs', {}, {signal});
    }, draw);
  });
  refresh.addEventListener('click', load);
  root.addEventListener('toggle', () => {if (root.open) load(); else stopTimer();});
  const suspend = () => {active = false; generation++; controller?.abort(); controller = null; busy = false; stopTimer(); for (const control of controls) control.disabled = false; installers.forEach(panel => panel.suspend()); history.suspend();};
  return {element: root, suspend, dispose: suspend, resume() {active = true; installers.forEach(panel => panel.resume()); history.resume(); if (root.open) load();},
    selectRepository(value, nodes = [], options = {}) {
      if (!active || busy) return;
      repository.value = value; ref.value = options.ref || ''; extras.value = (options.extras || []).join(', ');
      packageName.value = options.name || ''; expectedNodes.value = nodes.join('\n'); nodeOptions.open = nodes.length > 0;
      submitted = null; root.open = true; root.scrollIntoView?.({block: 'nearest'});
    }};
}
