// Durable permissions remain visible after the chat turn has finished.
export function createExecutionGrantPanel({client, handle, isMounted = () => true}) {
  const node = (tag, text = '') => { const n = document.createElement(tag); n.textContent = text; return n; };
  const panel = node('details');
  panel.className = 'conversation-help';
  panel.append(node('summary', 'Saved automatic permissions'));
  const status = node('p', 'Open to inspect or revoke automatic permissions.');
  status.setAttribute('role', 'status');
  const receipts = node('div');
  const button = (label, fn) => { const b = node('button', label); b.type = 'button'; b.className = 'button secondary'; b.addEventListener('click', fn); return b; };
  let busy = false, loaded = false, next = null;
  const controls = [];
  const refresh = button('Refresh automatic permissions', () => load());
  const earlier = button('Earlier automatic permissions', () => load(next));
  earlier.hidden = true;
  const update = () => { for (const b of [refresh, earlier, ...controls]) b.disabled = busy; };
  async function load(before = null) {
    if (busy || !isMounted()) return;
    busy = true; update(); status.textContent = 'Reading automatic permissions...';
    try {
      const result = await client.executionGrantStatus(handle, before);
      if (!isMounted()) return;
      receipts.replaceChildren(); controls.length = 0;
      for (const grant of result.grants) {
        const row = node('div');
        row.append(node('p', `${grant.state}: ${grant.effects_used}/${grant.max_effects} automatic attempts. Request: ${grant.request_id}`));
        if (grant.allow_public_research === true) row.append(node('p', 'Includes public web research within the same action limit.'));
        if (grant.browser_origins?.length) row.append(node('p', 'Local preview controls: ' + grant.browser_origins.join(', ')));
        if (grant.state === 'active' || grant.state === 'exhausted') {
          const revoke = button('Revoke automatic permission', async () => {
            if (busy || !isMounted()) return;
            busy = true; update(); status.textContent = 'Revoking automatic permission...';
            try {
              await client.revokeExecutionGrant(handle, grant.request_id);
              busy = false; await load(before);
            } catch (error) { if (isMounted()) status.textContent = `Revocation unconfirmed: ${error.message}`; }
            finally { busy = false; if (isMounted()) update(); }
          });
          row.append(revoke); controls.push(revoke);
        }
        receipts.append(row);
      }
      loaded = true; next = result.next_before_sequence; earlier.hidden = next === null;
      status.textContent = 'Revocation stops future automatic actions. It does not undo completed work or cancel a job already running.';
    } catch (error) { if (isMounted()) status.textContent = `Automatic permissions unavailable: ${error.message}`; }
    finally { busy = false; if (isMounted()) update(); }
  }
  panel.addEventListener('toggle', () => { if (panel.open && !loaded) load(); });
  panel.append(refresh, earlier, status, receipts);
  // Source218: a warning while Settings lets Full auto run stops without asking. Read once, only when Full auto is
  // chosen, so the panel stays lazy otherwise.
  const banner = node('p');
  banner.className = 'conversation-error';
  banner.setAttribute('role', 'status');
  banner.hidden = true;
  const names = {write_back: 'writing back into your folders', folder_access: 'adding folders to copy from',
    research: 'public web research', runtime_stops: 'stopping runtimes', workspace_edits: 'editing your repo copies'};
  let checked = false;
  async function checkUnlocked() {
    if (checked || !isMounted()) return;
    checked = true;
    try {
      const result = await client.executionGrantStatus(handle, null);
      if (!isMounted()) return;
      const running = result.runs_without_asking ?? [];
      banner.textContent = result.never_asks === true
        ? 'Full auto never asks is on in Settings: every stop runs without asking, including downloads, paid services, writing back into your folders and safety self-builds. Revoke, undo and rollback still work.'
        : running.length ? `Settings let Full auto run these without asking: ${running.map(name => names[name] ?? name).join(', ')}.` : '';
    } catch (error) {
      checked = false;
      if (isMounted()) banner.textContent = `Could not read which Full auto stops are on: ${error.message}`;
    }
    banner.hidden = !banner.textContent;
  }
  return {element: panel, banner, checkUnlocked};
}
