"use strict";

const ID = /^[a-z][a-z0-9._-]{0,191}$/;
const JOB = /^runtime-update-[0-9a-f]{40}$/;
const STATES = new Set(["queued", "running", "completed", "failed", "cancelled", "interrupted", "deferred"]);
const ACCOUNTS = new Map([["cli.codex", "Codex"], ["cli.grok", "Grok"], ["cli.claude", "Claude"], ["cli.antigravity", "Antigravity"]]);
const ACTION_STATES = new Set(["failed", "interrupted", "deferred"]);
const SUCCESS_STATES = new Set(["completed", "updated", "current"]);
const CLEANUP_PENDING = "Cleaning up the older copy did not finish; AR will try again at the next update.";

function accountUpdateAction(request) {
  if (!Array.isArray(request?.component_ids) || !request.component_ids.length ||
      !request.component_ids.every(id => ACCOUNTS.has(id))) return null;
  if (request?.action === "cli_update") return "runtime_cli_update";
  if (request?.action === "cli_switch_back") return "runtime_cli_switch_back";
  return null;
}

function accountResult(row, id) {
  const components = row.result?.components;
  return Array.isArray(components) ? components.find(item => item?.component_id === id) : undefined;
}

function blockedCodexProfile(component) {
  if (component?.component_id !== "cli.codex") return null;
  // Read the worker's saved reason so older receipts get the same recovery instructions.
  return /The (worker|reviewer) profile has a custom config\.toml that the Codex SDK cannot ignore\./
    .exec(component.detail)?.[1] ?? null;
}

export function accountUpdateRetry(row) {
  const action = accountUpdateAction(row.request);
  if (!action || (row.state === "interrupted" && action === "runtime_cli_switch_back")) return null;
  const componentIds = row.request.component_ids.filter(id => {
    const component = accountResult(row, id);
    return ACTION_STATES.has(component?.update_phase ?? row.state) && !blockedCodexProfile(component);
  });
  return componentIds.length ? {action, component_ids: componentIds, confirmed: true} : null;
}

// What a job's outcome is about: one action on each named component. A newer outcome that covers
// every subject of the action notice in the topbar resolves it (App notices, recordFeedback).
function noticeSubjects(row) {
  const action = row.request?.action, ids = row.request?.component_ids;
  if (typeof action !== "string" || !ID.test(action) || !Array.isArray(ids) || !ids.length ||
      ids.length > 64 || !ids.every(id => typeof id === "string" && ID.test(id))) return [];
  return ids.map(id => `${action}:${id}`);
}

function updateNotice(row) {
  const settings = "Settings > System > Runtime updates";
  const subjects = noticeSubjects(row);
  if (!accountUpdateAction(row.request)) {
    const needsAction = ACTION_STATES.has(row.state) || row.inspection_required === true;
    return [row.message + (needsAction ? ` View ${settings}.` : ""), {jobId: row.job_id, needsAction, subjects}];
  }
  const switched = row.request.action === "cli_switch_back";
  const retry = accountUpdateRetry(row);
  const inspect = switched && row.state === "interrupted";
  // A stop can arrive after the worker returns. The saved job records it in that case.
  const stopped = row.cancel_requested === true || row.message.includes("Stop arrived after selection.");
  let allSucceeded = row.state === "completed" && !stopped && !row.message.includes("The final job status could not be saved.");
  let blocked = false;
  const messages = row.request.component_ids.map(id => {
    const component = accountResult(row, id);
    const account = ACCOUNTS.get(id);
    const version = component?.installed_version ? ` (version ${component.installed_version})` : "";
    const phase = component?.update_phase ?? row.state;
    const detail = text(component?.detail) ? component.detail : "";
    const cleanup = detail.includes("Release cleanup did not finish.");
    const partial = /A final (update|switch) step failed\./.test(detail);
    allSucceeded &&= SUCCESS_STATES.has(phase) && !cleanup && !partial;
    if (phase === "updated" && stopped) {
      const outcome = switched ? "It is back on its previous software" : "It is installed";
      const pending = cleanup ? ` ${CLEANUP_PENDING}` : partial ? " The last step did not finish." : "";
      return `The stop came after ${account}'s software was already changed. ${outcome}${version}.${pending}`;
    }
    const profile = blockedCodexProfile(component);
    blocked ||= profile !== null;
    const savedNotice = text(component?.notice, 256) ? component.notice : "";
    if (profile) return savedNotice.includes("config.toml") ? savedNotice
      : `Codex's software could not be changed because its ${profile} profile has a custom config.toml. Move that file out of the profile's .codex folder.`;
    if (savedNotice) return savedNotice;
    // Older saved jobs still have the account, release and outcome in their receipts.
    switch (phase) {
      case "updated": return switched ? `${account} is back on its previous software${version}.`
        : `${account}'s software is installed${version}.${partial ? " The last update step did not finish." : ""}`;
      case "current": return `${account}'s software is already up to date${version}.`;
      case "completed": return `Finished checking ${account}'s software.`;
      case "cancelled": return `The software update for ${account} stopped.`;
      case "interrupted": return switched ? `The switch back for ${account} was interrupted.`
        : `The software update for ${account} was interrupted.`;
      default: return switched ? `Could not switch ${account} back to its previous software.`
        : `The software update for ${account} could not be finished.`;
    }
  });
  const retryAccounts = retry && messages.length > 1
    ? ` for ${retry.component_ids.map(id => ACCOUNTS.get(id)).join(", ")}` : "";
  const next = retry ? `Open ${settings} and choose Try again${retryAccounts}.`
    : inspect ? `Check the installed version in ${settings}.` : allSucceeded ? "Nothing else is needed." : "";
  const message = messages.join("\n") + (next ? (messages.length > 1 ? "\n" : " ") + next : "");
  return [message, {jobId: row.job_id, needsAction: Boolean(retry || inspect || blocked), subjects}];
}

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
      // The server lists jobs in no time order; the newest outcome is told last, so it is the one the bar keeps.
      for (const row of [...next.jobs.jobs].sort((a, b) => a.created_at_ns - b.created_at_ns)) {
        if (!row.active && !["queued", "running"].includes(row.state) && seen[row.job_id] !== row.state) {
          seen[row.job_id] = row.state;
          notify(...updateNotice(row));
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
