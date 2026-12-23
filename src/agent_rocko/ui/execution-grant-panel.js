// Durable permissions remain visible after the chat turn has finished.
export function createExecutionGrantPanel({client, handle, isMounted = () => true}) {
  const node = (tag, text = '') => { const n = document.createElement(tag); n.textContent = text; return n; };
  const panel = node('details');
  panel.className = 'conversation-help';
  panel.append(node('summary', 'Saved automatic permissions'));
  const status = node('p', 'Open to inspect or revoke automatic permissions.');
  status.setAttribute('role', 'status');
  const receipts = node('div');
  const standingSection = node('div');
  const standingStatus = node('p', '');
  standingStatus.setAttribute('role', 'status');
  const standingList = node('div');
  const button = (label, fn) => { const b = node('button', label); b.type = 'button'; b.className = 'button secondary'; b.addEventListener('click', fn); return b; };
  let busy = false, loaded = false, next = null;
  const controls = [];
  const standingControls = [];
  const refresh = button('Refresh automatic permissions', () => load());
  const earlier = button('Earlier automatic permissions', () => load(next));
  earlier.hidden = true;
  const hasStanding = typeof client.standingGrantStatus === 'function';
  const hasUnrestrictedBrowser =
    typeof client.unrestrictedBrowserStatus === 'function' &&
    typeof client.saveUnrestrictedBrowser === 'function';
  let unrestrictedBrowserOn = false;
  const browserSection = node('div');
  const browserStatus = node('p', 'Unrestricted browser mode: off (default).');
  browserStatus.setAttribute('role', 'status');
  const toggleBrowser = hasUnrestrictedBrowser ? button('Enable unrestricted browser mode', async () => {
    if (busy || !isMounted()) return;
    const nextEnabled = !unrestrictedBrowserOn;
    busy = true; update();
    browserStatus.textContent = nextEnabled ? 'Enabling unrestricted browser mode...' : 'Disabling unrestricted browser mode...';
    try {
      unrestrictedBrowserOn = await client.saveUnrestrictedBrowser(nextEnabled);
      if (isMounted()) syncBrowserToggle();
    } catch (error) {
      if (isMounted()) browserStatus.textContent = `Unrestricted browser update failed: ${error.message}`;
    } finally { busy = false; if (isMounted()) update(); }
  }) : null;
  const syncBrowserToggle = () => {
    if (!toggleBrowser) return;
    toggleBrowser.textContent = unrestrictedBrowserOn
      ? 'Disable unrestricted browser mode'
      : 'Enable unrestricted browser mode';
    browserStatus.textContent = unrestrictedBrowserOn
      ? 'Unrestricted browser mode: ON — allows public web, localhost, LAN, forms, downloads, and screenshots in Full auto and Standing autonomy.'
      : 'Unrestricted browser mode: off (default) — standard public/preview browser limits apply.';
  };
  async function loadUnrestrictedBrowser() {
    if (!hasUnrestrictedBrowser || !isMounted()) return;
    try {
      const result = await client.unrestrictedBrowserStatus();
      if (!isMounted()) return;
      unrestrictedBrowserOn = result?.enabled === true;
      syncBrowserToggle();
    } catch (error) {
      if (isMounted()) browserStatus.textContent = `Unrestricted browser status unavailable: ${error.message}`;
    }
  }
  const enableStanding = hasStanding ? button('Enable standing autonomy (90 days)', async () => {
    if (busy || !isMounted()) return;
    busy = true; en = true; sErr = null; update(); standingStatus.textContent = 'Enabling standing autonomy...';
    try {
      await client.grantStandingAutonomy(handle, {
        maxDailyEffects: 100,
        maxEffectsPerWake: 24,
        lifetimeSeconds: 90 * 86400,
        allowedTriggerKinds: ['schedule', 'agent', 'user_chat'],
        note: 'Operator-enabled standing autonomy for chat turns, scheduled wakes, and inter-agent wakes',
      });
      en = false; standingEpoch += 1; busy = false; await load(null);
    } catch (error) {
      if (isMounted()) {
        standingStatus.textContent = sErr = `Standing autonomy failed: ${error.message}`;
        if (typeof standingToggleCallback === 'function') standingToggleCallback();
        panel.open = true;
      }
    }
    finally { busy = false; en = false; if (isMounted()) update(); }
  }) : null;
  let en = false, sErr = null, activeStandingCount = 0;
  let hasChatStanding = false;
  let standingState = 'unknown';
  let standingEpoch = 0;
  let standingToggleCallback = null;
  const quickStanding = hasStanding ? button('Standing autonomy: check', async () => {
    if (busy || !isMounted()) return;
    if (standingState !== 'loaded' || activeStandingCount > 0) {
      if (typeof standingToggleCallback === 'function') standingToggleCallback();
      panel.open = true;
      await load(null);
      if (isMounted()) {
        standingSection.scrollIntoView?.({block: 'nearest'});
        if (activeStandingCount > 0 && !hasChatStanding) enableStanding.focus?.();
      }
      return;
    }
    enableStanding.click();
  }) : null;
  if (quickStanding) {
    quickStanding.setAttribute('title', 'Grants 90 days of bounded hands-free actions for chat turns, scheduled wakes, and inter-agent wakes (revocable anytime).');
  }
  const syncQuickStanding = () => {
    if (!quickStanding) return;
    if (standingState !== 'loaded') {
      quickStanding.textContent = 'Standing autonomy: check';
      return;
    }
    if (activeStandingCount === 0) {
      quickStanding.textContent = 'Enable standing autonomy (90d)';
      return;
    }
    quickStanding.textContent = hasChatStanding
      ? `Standing autonomy: ON (${activeStandingCount})`
      : 'Standing autonomy: wakes only (add chat)';
  };
  const update = () => { for (const b of [refresh, earlier, ...(enableStanding ? [enableStanding] : []), ...(quickStanding ? [quickStanding] : []), ...(toggleBrowser ? [toggleBrowser] : []), ...controls, ...standingControls]) b.disabled = busy; };
  async function loadStanding() {
    if (!hasStanding || !isMounted()) return;
    const myEpoch = ++standingEpoch;
    try {
      const result = await client.standingGrantStatus(handle, {includeInactive: false});
      if (!isMounted() || myEpoch !== standingEpoch) return;
      standingList.replaceChildren();
      standingControls.length = 0;
      const active = (result.grants || []).filter(g => g.status === 'active');
      activeStandingCount = active.length;
      hasChatStanding = active.some(g => Array.isArray(g.allowed_trigger_kinds) && g.allowed_trigger_kinds.includes('user_chat'));
      standingState = 'loaded';
      syncQuickStanding();
      if (active.length === 0) {
        if (!en && !sErr) standingStatus.textContent = 'Standing autonomy (chat turns, scheduled & inter-agent wakes): off. Enabling grants 90 days of bounded hands-free actions for chat turns and wakes.';
      } else {
        if (!en && !sErr) standingStatus.textContent = hasChatStanding
          ? `Standing autonomy active (${active.length} grant${active.length === 1 ? '' : 's'}) — chat turns and scheduled wakes run bounded workflows, memory saves, and configured upstream GitHub updates without approval cards.`
          : `Standing autonomy active (${active.length} grant${active.length === 1 ? '' : 's'}) — scheduled & inter-agent wakes only (does not cover chat turns; enable a new grant to include chat turns).`;
        for (const grant of active) {
          const row = node('div');
          const expires = grant.expires_at_ns ? new Date(Math.floor(grant.expires_at_ns / 1e6)).toISOString().slice(0, 10) : 'unknown';
          const triggers = Array.isArray(grant.allowed_trigger_kinds) && grant.allowed_trigger_kinds.length > 0
            ? ` [${grant.allowed_trigger_kinds.join(', ')}]`
            : '';
          row.append(node('p', `Standing grant ${grant.grant_id}${triggers}: ${grant.daily_effects_used}/${grant.max_daily_effects} today (max ${grant.max_effects_per_wake}/turn), expires ${expires}.`));
          if (typeof client.revokeStandingAutonomy === 'function') {
            const revokeStanding = button('Revoke standing autonomy', async () => {
              if (busy || !isMounted()) return;
              busy = true; sErr = null; update(); standingStatus.textContent = 'Revoking standing autonomy...';
              try {
                await client.revokeStandingAutonomy(handle, grant.grant_id);
                busy = false; await load(null);
              } catch (error) { if (isMounted()) standingStatus.textContent = `Standing revocation unconfirmed: ${error.message}`; }
              finally { busy = false; if (isMounted()) update(); }
            });
            revokeStanding.disabled = busy; row.append(revokeStanding); standingControls.push(revokeStanding);
          }
          standingList.append(row);
        }
      }
    } catch (error) {
      if (isMounted() && myEpoch === standingEpoch) {
        standingState = 'error';
        activeStandingCount = 0;
        hasChatStanding = false;
        syncQuickStanding();
        if (!en && !sErr) standingStatus.textContent = `Standing autonomy unavailable: ${error.message}`;
      }
    }
  }
  async function load(before = null) {
    if (busy || !isMounted()) return;
    try {
      busy = true; update(); status.textContent = 'Reading automatic permissions...';
      try {
        const result = await client.executionGrantStatus(handle, before);
        if (!isMounted()) return;
        if (checkFailed || (checked && (Object.hasOwn(result, 'never_asks') || Object.hasOwn(result, 'runs_without_asking')))) {
          checked = true; checkFailed = false; applyUnlockedBanner(result);
        }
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
      await loadStanding();
      await loadUnrestrictedBrowser();
    } finally { busy = false; if (isMounted()) update(); }
  }
  panel.addEventListener('toggle', () => { if (panel.open && !loaded) load(); });
  if (hasUnrestrictedBrowser) {
    browserSection.append(toggleBrowser, browserStatus);
  }
  if (hasStanding) {
    standingSection.append(enableStanding, standingStatus, standingList);
    panel.append(standingSection, ...(hasUnrestrictedBrowser ? [browserSection] : []), refresh, earlier, status, receipts);
  } else {
    panel.append(refresh, earlier, status, receipts, ...(hasUnrestrictedBrowser ? [browserSection] : []));
  }
  // Source218: a warning while Settings lets Full auto run stops without asking. Read once, only when Full auto is
  // chosen, so the panel stays lazy otherwise.
  const banner = node('p');
  banner.className = 'conversation-error';
  banner.setAttribute('role', 'status');
  banner.hidden = true;
  const names = {write_back: 'writing back into your folders', folder_access: 'adding folders to copy from',
    research: 'public web research', runtime_stops: 'stopping runtimes', workspace_edits: 'editing your repo copies'};
  let checked = false;
  let checkFailed = false;
  let retryTimer = null;
  let retryCount = 0;
  const RETRY_DELAYS_MS = [3000, 8000];
  function clearRetryTimer() {
    if (retryTimer !== null) {
      clearTimeout(retryTimer);
      retryTimer = null;
    }
  }
  function applyUnlockedBanner(result) {
    clearRetryTimer();
    retryCount = 0;
    const running = result.runs_without_asking ?? [];
    banner.textContent = result.never_asks === true
      ? 'Full auto never asks is on in Settings: every stop runs without asking, including downloads, paid services, writing back into your folders and safety self-builds. Revoke, undo and rollback still work.'
      : running.length ? `Settings let Full auto run these without asking: ${running.map(name => names[name] ?? name).join(', ')}.` : '';
    banner.hidden = !banner.textContent;
  }
  async function checkUnlocked({isRetry = false, retryDelays = RETRY_DELAYS_MS} = {}) {
    if (checked || !isMounted()) return;
    if (!isRetry) {
      clearRetryTimer();
      retryCount = 0;
    }
    checked = true;
    try {
      const result = typeof client.fullAutoStopsStatus === 'function'
        ? await client.fullAutoStopsStatus(handle)
        : await client.executionGrantStatus(handle, null);
      if (!isMounted()) return;
      checkFailed = false;
      applyUnlockedBanner(result);
    } catch (error) {
      checked = false;
      checkFailed = true;
      if (isMounted()) {
        banner.textContent = `Could not read which Full auto stops are on: ${error.message}`;
        banner.hidden = false;
        const isTimeout = error?.code === 'request.timeout' || /timed out/i.test(String(error?.message || ''));
        if (isTimeout && retryCount < retryDelays.length && typeof setTimeout === 'function') {
          const delay = retryDelays[retryCount++];
          clearRetryTimer();
          retryTimer = setTimeout(() => {
            retryTimer = null;
            if (!checked && isMounted()) checkUnlocked({isRetry: true, retryDelays});
          }, delay);
          retryTimer?.unref?.();
        }
      }
    }
  }
  return {
    element: panel,
    banner,
    checkUnlocked,
    standingButton: quickStanding,
    refreshStanding: loadStanding,
    onOpenStanding: (fn) => { standingToggleCallback = fn; },
  };
}
