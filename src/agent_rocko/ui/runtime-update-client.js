"use strict";

const ID = /^[a-z][a-z0-9._-]{0,191}$/;
const JOB = /^runtime-update-[0-9a-f]{40}$/;
const STATES = new Set(["queued", "running", "completed", "failed", "cancelled", "interrupted", "deferred"]);

function text(value, limit = 1024) {
  return typeof value === "string" && value.length <= limit;
}

function job(value) {
  if (!value || !JOB.test(value.job_id) || !STATES.has(value.state) || typeof value.active !== "boolean" ||
      !Number.isSafeInteger(value.revision) || value.revision < 1 || !text(value.message) ||
      !Number.isInteger(value.created_at_ns) || value.created_at_ns < 1) throw Error("Invalid runtime update job");
  return value;
}

export function validateRuntimeUpdates(value) {
  if (!value || value.schema_version !== 1 || value.automatic_installation_from_upstream !== false ||
      !Array.isArray(value.entries) || value.entries.length > 64 || !Array.isArray(value.jobs?.jobs) ||
      value.jobs.jobs.length > 32 || !text(value.notice, 4096)) throw Error("Invalid runtime update inventory");
  const ids = new Set();
  for (const item of value.entries) {
    if (!item || typeof item.id !== "string" || !ID.test(item.id) || ids.has(item.id) || !text(item.name) ||
        !(item.installed_version === null || text(item.installed_version, 256)) || !text(item.offered_version, 256) ||
        typeof item.qualified_update_available !== "boolean" || typeof item.requires_idle_engine !== "boolean" ||
        !["runtime_delivery", "review_installation"].includes(item.installation_path) || !item.upstream ||
        !(item.upstream.ref === null || text(item.upstream.ref, 256)) ||
        ![null, "check_failed"].includes(item.upstream.error) || typeof item.upstream.differs !== "boolean" ||
        typeof item.upstream.stale !== "boolean") throw Error("Invalid runtime update entry");
    if (item.upstream.newer !== undefined && typeof item.upstream.newer !== "boolean") throw Error("Invalid upstream version comparison");
    if (item.selected_release != null && (!/^[0-9a-f]{64}$/.test(item.selected_release.scope_id) ||
        !text(item.selected_release.version, 256) || !/^[0-9a-f]{40}$/.test(item.selected_release.ref) ||
        (item.installed_version !== null && item.installed_version !== item.selected_release.version))) throw Error("Invalid selected runtime release");
    ids.add(item.id);
  }
  value.jobs.jobs.forEach(job);
  return value;
}

export function createRuntimeUpdateClient(application) {
  return Object.freeze({
    async read(signal, poll = false) {
      return validateRuntimeUpdates(await application.invoke("/components?action=runtime_updates", {timeoutMs: 5000, signal, poll}));
    },
    async request(action, payload = {}, signal) {
      const result = await application.invoke("/components/actions", {
        method: "POST", body: {...payload, action}, timeoutMs: 15000, signal
      });
      if (["runtime_update_check", "runtime_cli_update", "runtime_cli_switch_back", "runtime_native_install"].includes(action)) return job(result);
      if (action === "runtime_update_cancel") return job(result);
      if (action === "runtime_update_remove" && result?.removed === true && result.installed_packages_preserved === true) return result;
      throw Error("Invalid runtime update result");
    }
  });
}

// A single cheap observer across workspaces. Polling reads saved state, never
// upstream servers. Hidden/closed pages stop it; independent requests coalesce.
export function createRuntimeUpdateMonitor({client, notify, storage = null, setTimer = setTimeout, clearTimer = clearTimeout}) {
  const key = "agent-rocko.runtime-notices.v1";
  let seen = {};
  try { seen = JSON.parse(storage?.getItem(key) ?? "{}"); } catch { /* Isolated storage may be unavailable. */ }
  if (!seen || typeof seen !== "object" || Array.isArray(seen) || Object.keys(seen).length > 64) seen = {};
  let timer = null, request = null, controller = null, enabled = false, stopped = false, value = null;
  const listeners = new Set();
  function schedule() {
    clearTimer(timer); timer = null;
    if (enabled && !stopped) timer = setTimer(() => { refresh(true).catch(() => {}); }, 15000);  // Source340a: a timed read.
  }
  function refresh(poll = false) {
    if (request) return request;
    if (stopped) return Promise.reject(Error("Runtime update observer is closed"));
    controller = new AbortController();
    request = client.read(controller.signal, poll === true).then(next => {
      if (stopped || controller.signal.aborted) return value;
      value = next;
      const updates = [];
      for (const entry of next.entries) {
        if (entry.installed_version && entry.upstream.newer === true && !entry.upstream.stale && !entry.upstream.error &&
            seen[`upstream:${entry.id}`] !== entry.upstream.ref) {
          seen[`upstream:${entry.id}`] = entry.upstream.ref;
          updates.push(entry.name);
        }
      }
      if (updates.length) notify(`Newer upstream releases available for ${updates.slice(0, 3).join(", ")}${updates.length > 3 ? ` and ${updates.length - 3} more` : ""}. Review them in Settings > System > Runtime updates. Nothing was installed.`);
      for (const row of next.jobs.jobs) {
        if (!row.active && !["queued", "running"].includes(row.state) && seen[row.job_id] !== row.state) {
          seen[row.job_id] = row.state;
          notify(`Runtime update ${row.state}: ${row.message} View Settings > System > Runtime updates. (${row.job_id})`);
        }
      }
      // Bound browser-only notice deduplication; it is not installation history.
      seen = Object.fromEntries(Object.entries(seen).slice(-64));
      try { storage?.setItem(key, JSON.stringify(seen)); } catch { /* No persistent storage required. */ }
      for (const listener of listeners) listener(value);
      return value;
    }).finally(() => { request = null; controller = null; schedule(); });
    return request;
  }
  return Object.freeze({
    refresh,
    subscribe(listener) { listeners.add(listener); if (value) listener(value); return () => listeners.delete(listener); },
    start() { if (stopped) return; enabled = true; refresh().catch(() => {}); },
    suspend() { enabled = false; clearTimer(timer); timer = null; controller?.abort(); },
    resume() { if (stopped) return; enabled = true; refresh().catch(() => {}); },
    stop() { stopped = true; enabled = false; clearTimer(timer); controller?.abort(); listeners.clear(); }
  });
}
