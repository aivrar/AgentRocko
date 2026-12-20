import {createComfyExtensionSearch} from './comfy-extension-search.js';
import {createComfyExtensionPreparations} from './comfy-extension-preparations.js';

export function createComfyExtensionsPanel(client) {
  const el = (tag, text = '', cls = '') => { const node = document.createElement(tag); node.textContent = text; node.className = cls; return node; };
  const root = el('details', '', 'creator-advanced comfy-extensions');
  root.append(el('summary', 'Extensions'));
  root.append(el('p', 'Stop all Comfy instances before changing extensions. Removed extensions stay available to restore until you delete their files.', 'creator-field-help'));
  root.append(el('p', 'Bundled nodes stay under component ownership. Source preparation checks new candidates without changing the shared Python environment.', 'creator-field-help'));
  const preparations = createComfyExtensionPreparations(client);
  const catalog = createComfyExtensionSearch(client, {onPrepare: (value, nodes) => preparations.selectRepository(value, nodes)}); root.append(catalog.element, preparations.element);
  const inspect = el('button', 'Inspect extensions', 'button secondary'); inspect.type = 'button';
  const status = el('p', '', 'creator-field-help'); status.setAttribute('role', 'status');
  const list = el('div', '', 'work-stack'); root.append(inspect, status, list);
  let busy = false, active = true, controller = null, generation = 0;
  const controls = new Set([inspect]);
  async function run(message, operation, done, onError = null) {
    if (!active || busy) return;
    busy = true; status.textContent = message; status.className = 'creator-field-help';
    for (const node of controls) node.disabled = true;
    controller = new AbortController(); const current = ++generation;
    try {
      const result = await operation(controller.signal);
      if (active && generation === current) done(result);
    } catch (error) {
      if (active && generation === current) {
        if (onError) await onError(error, controller.signal);
        if (active && generation === current) { status.textContent = error.message || String(error); status.className = 'inline-error'; }
      }
    } finally {
      if (generation === current) { busy = false; controller = null; for (const node of controls) node.disabled = false; }
    }
  }
  function draw(value) {
    list.replaceChildren(); controls.clear(); controls.add(inspect);
    function lifecycleControl(row, entry, operation) {
      const labels = {remove: ['Review removal', 'Remove extension'], restore: ['Review restore', 'Restore extension'], purge: ['Review deletion', 'Delete files']};
      const review = el('button', labels[operation][0], 'button secondary'); review.type = 'button'; controls.add(review);
      const result = el('div'); row.append(review, result);
      let apply = null;
      review.addEventListener('click', () => {
        if (apply) {controls.delete(apply); apply = null;} result.replaceChildren();
        run('Checking extension files…', signal => client.reviewExtensionLifecycle(entry.name, operation, {signal}), plan => {
          const consequence = operation === 'purge' ? 'These files will be deleted permanently.' : operation === 'remove' ? 'Files stay available to restore; no storage is reclaimed yet.' : 'The previous enabled or disabled state will be restored.';
          result.append(el('p', `${(plan.size_bytes / 1048576).toFixed(2)} MiB · ${plan.entry_count} entries. ${consequence} Shared dependencies and models stay unchanged.`, 'creator-field-help'));
          apply = el('button', labels[operation][1], 'button secondary'); apply.type = 'button'; controls.add(apply); result.append(apply);
          apply.addEventListener('click', () => run('Applying reviewed change…', signal => client.applyExtensionLifecycle(plan, {signal}), () => {
            const removed = value.removed_extensions || [];
            const kept = rows => rows.filter(item => item !== entry);
            draw({extensions: operation === 'remove' ? kept(value.extensions) : operation === 'restore' ? [...value.extensions, entry] : value.extensions,
              removed_extensions: operation === 'remove' ? [...removed, entry] : kept(removed)});
            status.textContent = operation === 'purge' ? 'Extension files deleted.' : operation === 'remove' ? 'Extension removed. You can restore it below.' : 'Extension restored. Start Comfy when ready.';
          }, async (_error, signal) => {
            if (apply) { controls.delete(apply); apply = null; }
            result.replaceChildren();
            if (typeof client.extensions === 'function') {
              try {
                const fresh = await client.extensions({signal});
                if (!signal.aborted && active) draw(fresh);
              } catch (_) {}
            }
          }));
          status.textContent = 'Review complete. Confirm the change below.';
        });
      });
    }
    for (const entry of value.extensions) {
      const row = el('section', '', 'creator-section');
      const label = el('strong', entry.name);
      row.append(label, el('p', `${entry.enabled ? 'Enabled' : 'Disabled'} · ${entry.origin === 'bundled' ? 'Bundled' : 'State directory'}`, 'creator-field-help'));
      if (entry.reason) row.append(el('p', entry.reason, 'creator-field-help'));
      if (entry.component_error) row.append(el('p', entry.component_error, 'inline-error'));
      if (entry.component && entry.can_toggle) {
        const component = entry.component;
        row.append(el('p', `${component.repository} · ${component.commit.slice(0, 12)}`, 'creator-field-help'));
        const actions = el('div', '', 'creator-actions');
        for (const [label, ref] of [['Prepare update', null], ['Prepare repair', component.commit]]) {
          const button = el('button', label, 'button secondary'); button.type = 'button'; controls.add(button); actions.append(button);
          button.addEventListener('click', () => preparations.selectRepository(component.repository, [], {
            name: entry.name.replace(/\.disabled$/, ''), ref, extras: component.extras,
          }));
        }
        row.append(actions, el('p', 'Update reviews the latest default-branch source. Repair reviews the installed revision. Both retain the package name and optional features; nothing changes until you apply the review.', 'creator-field-help'));
      }
      if (entry.can_inspect_dependencies) {
        const check = el('button', 'Check requirements', 'button secondary'); check.type = 'button'; controls.add(check);
        const report = el('div'); row.append(check, report);
        const extras = new Set(); let extraControls = [];
        check.addEventListener('click', () => run('Checking declared requirements…',
          signal => client.extensionDependencies(entry.name, [...extras].sort(), {signal}), value => {
            for (const control of extraControls) controls.delete(control); extraControls = [];
            report.replaceChildren();
            report.append(el('p', value.declared_requirements_satisfied ? 'Declared requirements are satisfied. Extension execution still needs verification.' : 'Requirements need attention. The Python environment was not changed.', 'creator-field-help'));
            report.append(el('p', `Python ${value.environment.python_full_version} · ${value.environment.sys_platform}`, 'creator-field-help'));
            for (const blocker of value.blockers.slice(0, 20)) report.append(el('p', `${blocker.source}: ${blocker.detail}`, 'inline-error'));
            if (value.blockers.length > 20) report.append(el('p', `${value.blockers.length} issues in total; inspect the API report for the full list.`, 'creator-field-help'));
            for (const warning of value.warnings) report.append(el('p', warning, 'creator-field-help'));
            if (Object.keys(value.available_extras).length) {
              const groups = el('fieldset', '', 'creator-form-grid two'); groups.append(el('legend', 'Optional features'));
              for (const name of Object.keys(value.available_extras).sort()) {
                const label = el('label', '', 'creator-check'), toggle = el('input', '', 'creator-checkbox'); toggle.type = 'checkbox'; toggle.checked = extras.has(name);
                toggle.addEventListener('change', () => {if (toggle.checked) extras.add(name); else extras.delete(name);});
                controls.add(toggle); extraControls.push(toggle); label.append(toggle, el('span', name)); groups.append(label);
              }
              report.append(groups, el('p', 'Select optional features, then check requirements again.', 'creator-field-help'));
            }
            status.textContent = 'Requirements checked. No packages installed.';
          }));
      }
      if (entry.can_toggle) {
        const review = el('button', entry.enabled ? 'Review disable' : 'Review enable', 'button secondary'); review.type = 'button'; controls.add(review);
        const result = el('div'); row.append(review, result);
        let apply = null;
        review.addEventListener('click', () => {
          if (apply) { controls.delete(apply); apply = null; } result.replaceChildren();
          run('Checking extension files…', signal => client.reviewExtension(entry.name, !entry.enabled, {signal}), plan => {
            result.append(el('p', `${plan.entry_count} entries · ${(plan.size_bytes / 1048576).toFixed(2)} MiB checked. Enabling an extension allows its code to run when Comfy starts.`, 'creator-field-help'));
            apply = el('button', plan.enabled ? 'Enable extension' : 'Disable extension', 'button secondary'); apply.type = 'button'; controls.add(apply); result.append(apply);
            apply.addEventListener('click', () => run('Applying reviewed change…', signal => client.toggleExtension(plan, {signal}), () => {
              draw({...value, extensions: value.extensions.map(item => item === entry ? {...item, name: plan.target_name, enabled: plan.enabled} : item)});
              status.textContent = 'Extension updated. Start Comfy to use the new state.';
            }));
            status.textContent = 'Review complete. Confirm the change below.';
          });
        });
        lifecycleControl(row, entry, 'remove');
      }
      list.append(row);
    }
    if (value.removed_extensions?.length) {
      const removed = el('details', '', 'creator-advanced'); removed.append(el('summary', 'Removed extensions'));
      for (const entry of value.removed_extensions) {
        const row = el('section', '', 'creator-section'); row.append(el('p', entry.name, 'creator-field-label'));
        if (entry.incomplete_deletion) row.append(el('p', 'Deletion interrupted. Review the remaining files to finish; this partial copy cannot be restored.', 'creator-field-help'));
        if (entry.reason) row.append(el('p', entry.reason, 'creator-field-help'));
        if (entry.can_toggle) {if (!entry.incomplete_deletion) lifecycleControl(row, entry, 'restore'); lifecycleControl(row, entry, 'purge');}
        removed.append(row);
      }
      list.append(removed);
    }
  }
  inspect.addEventListener('click', () => run('Reading extension inventory…', signal => client.extensions({signal}), value => {
    draw(value); status.textContent = `${value.extensions.length} installed · ${(value.removed_extensions || []).length} removed.`;
  }));
  function suspend() { active = false; ++generation; controller?.abort(); controller = null; busy = false; for (const node of controls) node.disabled = false; catalog.suspend(); preparations.suspend(); }
  return {element: root, dispose: suspend, suspend, resume() {active = true; catalog.resume(); preparations.resume();},
    findNode(name) {root.open = true; return catalog.findNode(name);}};
}
