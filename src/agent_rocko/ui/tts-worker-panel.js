"use strict";

import { createWhisperPanel } from "./tts-whisper-panel.js";
import { isSpeechWorkerId } from "./tts-client.js";

const READY_FOR_STOP = new Set(["ready", "idle", "dead", "maintenance_failed"]);

function node(tag, text = null, className = "") {
  const item = document.createElement(tag);
  if (text !== null) item.textContent = text;
  item.className = className;
  return item;
}

/** Exact, explicitly refreshed worker controls. No timer, hidden loads or effect retries. */
export function createSpeechWorkerPanel({ client, makeIdentity, onSelect = () => {}, modelLabel = model => model }) {
  const root = node("section", null, "panel");
  const whisper = createWhisperPanel({ client, makeIdentity });
  let workers = [], selected = new Set(), action = "worker_stop", plan = null, page = 0;
  let busy = false, disposed = false, controller = null, feedback = "Refresh to inspect owned Speech workers.";
  let logText = "", logLevel = "all", followLog = true, results = [], stopAfterCurrent = false;

  function button(label, callback, disabled = busy) {
    const value = node("button", label, "button secondary");
    value.type = "button"; value.disabled = disabled;
    value.addEventListener("click", callback);
    return value;
  }

  function invalidate() { plan = null; }

  function setWorkers(value) {
    workers = (Array.isArray(value) ? value : []).filter(row => isSpeechWorkerId(row?.worker_id));
    selected = new Set([...selected].filter(id => workers.some(row => row.worker_id === id)));
    page = Math.min(page, Math.max(0, Math.ceil(workers.length / 16) - 1));
    invalidate(); draw();
  }

  async function run(task) {
    if (busy || disposed) return;
    busy = true; controller = new AbortController(); draw();
    try { await task(controller.signal); }
    catch (error) {
      if (!disposed) feedback = error?.message || String(error);
    } finally {
      busy = false; controller = null;
      if (!disposed) draw();
    }
  }

  function logs(workerId = null) {
    run(async signal => {
      const value = await client.readSpeechLogs({ workerId, lines: 200, signal });
      if (disposed) return;
      logText = value.upstream.lines.join("\n") || "No log lines are available.";
      feedback = `${workerId ? "Worker" : "Gateway"} log${value.upstream.truncated ? " (bounded tail)" : ""}.`;
    });
  }

  async function apply(signal) {
    const reviewed = plan;
    if (!reviewed?.allowed) return;
    plan = null; results = []; stopAfterCurrent = false;
    for (const row of reviewed.plans) {
      if (disposed || signal.aborted || stopAfterCurrent) break;
      const operationId = makeIdentity("tts-worker");
      const record = { workerId: row.worker_id, operationId, state: "running" };
      results.push(record);
      feedback = `${reviewed.action.replace("worker_", "")} ${results.length} of ${reviewed.plans.length}...`; draw();
      try {
        await client.applyWorkerLifecycle({ action: reviewed.action, workerId: row.worker_id,
          operationId, idempotencyKey: makeIdentity("tts-worker-key"),
          confirmation: `${reviewed.action}:${row.worker_id}`, signal });
        record.state = "completed";
        selected.delete(row.worker_id);
      } catch (error) {
        // A lost response may follow a completed effect. Preserve the operation ID
        // and stop the batch; never resubmit it under a fresh identity.
        record.state = "not confirmed";
        feedback = `Stopped at ${row.worker_id}: ${error?.message || error}. Inspect the operation and refresh workers before another action.`;
        return;
      }
    }
    if (disposed) return;
    const complete = results.filter(row => row.state === "completed").length;
    feedback = `${complete} of ${reviewed.plans.length} worker actions completed${stopAfterCurrent ? "; remaining actions stopped" : ""}.`;
    const refreshed = await client.readWorkers({ signal });
    if (!disposed) setWorkers(refreshed.upstream?.workers);
  }

  function draw() {
    if (disposed) return;
    root.replaceChildren(node("h3", "Workers & diagnostics"),
      node("p", "Choose the workers to unload, stop or restart. Cancel their active jobs first. Actions run in order and stop if a result cannot be confirmed.", "creator-field-help"));
    const status = node("p", feedback, "creator-runtime-status"); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite");
    root.append(status);
    const actions = node("div", null, "creator-actions");
    actions.append(button("Refresh workers", () => run(async signal => {
      const value = await client.readWorkers({ signal });
      if (!disposed) { setWorkers(value.upstream?.workers); feedback = `${workers.length} registered workers.`; }
    })), button("Gateway log", () => logs()), button("Select idle", () => {
      selected = new Set(workers.filter(row => READY_FOR_STOP.has(row.status)).slice(0, 64).map(row => row.worker_id));
      invalidate(); draw();
    }, busy || !workers.length), button("Clear selection", () => { selected.clear(); invalidate(); draw(); }, busy || !selected.size));
    root.append(actions);
    const list = node("div");
    for (const worker of workers.slice(page * 16, (page + 1) * 16)) {
      const card = node("article", null, "creator-result-panel");
      const label = node("label", null, "creator-check");
      const check = node("input", null, "creator-checkbox"); check.type = "checkbox"; check.checked = selected.has(worker.worker_id);
      check.disabled = busy || (!check.checked && selected.size >= 64);
      check.addEventListener("change", () => {
        if (check.checked) selected.add(worker.worker_id); else selected.delete(worker.worker_id);
        invalidate(); draw();
      });
      label.append(check, node("strong", `${modelLabel(worker.model)} · ${worker.device} · ${worker.precision || "auto"} · ${worker.status}`));
      const identity = node("code", worker.worker_id); identity.style.overflowWrap = "anywhere"; identity.style.display = "block";
      card.append(label, identity, node("p", `${worker.vram_used_mb || 0} MiB GPU memory${worker.current_job ? ` · Job: ${worker.current_job}` : ""}`, "creator-field-help"));
      if (worker.placement && Object.keys(worker.placement).length) {
        const parts = Object.entries(worker.placement).map(([part, target]) =>
          `${part.replaceAll("_", " ")}: ${target === "cpu" ? "CPU" : `GPU ${String(target).split(":")[1]}`}`);
        card.append(node("p", `${worker.placement_source === "explicit" ? "Custom" : "Automatic"} placement · ${parts.join(" · ")}`, "creator-field-help"));
      }
      const rowActions = node("div", null, "creator-actions");
      rowActions.append(button("Worker log", () => logs(worker.worker_id)),
        button("Use in speech", () => onSelect(worker), busy || worker.status !== "ready" || worker.model === "whisper"));
      card.append(rowActions); list.append(card);
    }
    root.append(list);
    if (workers.length > 16) {
      const paging = node("div", null, "creator-actions");
      paging.append(button("Previous", () => { page--; draw(); }, busy || page === 0),
        node("span", `Page ${page + 1} of ${Math.ceil(workers.length / 16)}`),
        button("Next", () => { page++; draw(); }, busy || (page + 1) * 16 >= workers.length));
      root.append(paging);
    }
    const controls = node("div", null, "creator-actions");
    const select = node("select", null, "creator-input"); select.setAttribute("aria-label", "Selected worker action"); select.disabled = busy;
    for (const [value, label] of [["worker_stop", "Stop processes"], ["worker_unload", "Unload weights"], ["worker_restart", "Restart workers"]]) {
      select.append(new Option(label, value));
    }
    select.value = action; select.addEventListener("change", () => { action = select.value; invalidate(); draw(); });
    controls.append(select, node("span", `${selected.size} selected (up to 64)`), button("Review workers", () => run(async signal => {
      plan = await client.planWorkersLifecycle({ action, workerIds: [...selected], signal });
      if (!disposed) feedback = plan.allowed ? `Reviewed ${plan.plans.length} exact workers. Ready to apply.` : "Some workers are busy, changing state or missing. Refresh and adjust the selection.";
    }), busy || !selected.size), button("Apply to selected", () => run(apply), busy || !plan?.allowed));
    if (busy) controls.append(button("Stop remaining", () => { stopAfterCurrent = true; feedback = "Stopping after the current request; no further worker actions will start."; draw(); }, false));
    root.append(controls);
    if (plan) root.append(node("p", plan.plans.map(row => `${row.model || "Missing worker"}: ${row.device || "?"}, ${row.precision}, ${row.status}`).join("; "), "creator-field-help"));
    if (results.length) {
      const history = node("div");
      for (const result of results) { const line = node("p", `${result.state}: ${result.operationId}`); line.style.overflowWrap = "anywhere"; history.append(line); }
      root.append(history);
    }
    root.append(whisper.element);
    if (logText) {
      const logControls = node("div", null, "creator-actions");
      const filter = node("select", null, "creator-input"); filter.setAttribute("aria-label", "Log filter");
      for (const [value, label] of [["all", "All lines"], ["info", "Info"], ["success", "Success"], ["warning", "Warnings"], ["error", "Errors"]]) {
        filter.append(new Option(label, value));
      }
      filter.value = logLevel; filter.addEventListener("change", () => { logLevel = filter.value; draw(); });
      const follow = node("label", null, "creator-check"), toggle = node("input", null, "creator-checkbox");
      toggle.type = "checkbox"; toggle.checked = followLog;
      toggle.addEventListener("change", () => { followLog = toggle.checked; });
      follow.append(toggle, node("span", "Scroll to latest"));
      logControls.append(filter, follow, button("Clear log view", () => { logText = ""; draw(); }));
      const levels = { info: /\binfo\b/i, success: /\b(success|succeeded)\b/i, warning: /\b(warn|warning)\b/i, error: /\b(error|critical|failed)\b/i };
      const shown = logLevel === "all" ? logText : logText.split("\n").filter(line => levels[logLevel].test(line)).join("\n");
      const log = node("pre", shown || "No matching lines in this tail.", "creator-json"); log.style.maxHeight = "20rem"; log.style.overflow = "auto";
      root.append(logControls, log);
      if (followLog) log.scrollTop = log.scrollHeight;
    }
  }

  draw();
  return { element: root, setWorkers, cancel: () => { stopAfterCurrent = true; controller?.abort(); whisper.cancel(); },
    dispose: () => { disposed = true; stopAfterCurrent = true; controller?.abort(); whisper.dispose(); } };
}
