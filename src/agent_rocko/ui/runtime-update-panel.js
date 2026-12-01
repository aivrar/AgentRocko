"use strict";

import {accountUpdateRetry} from "./runtime-update-client.js";

function el(tag, text = null, className = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null) node.textContent = text;
  return node;
}

function commandId() {
  return `runtime-update-${crypto.randomUUID()}`;
}

export function createRuntimeUpdatePanel({client, monitor, navigate, onJobsChanged = null}) {
  const root = el("section", null, "panel creator-workspace-stack");
  root.dataset.runtimeUpdates = "true";
  let data = null, error = null, pending = null, busy = false, active = true, unsubscribe = null, inventoryOpen = false, jobsActive = false;
  const chosen = new Set();
  const licenseChoices = new Map();

  function action(label, run, disabled = false) {
    const node = el("button", label, "button secondary");
    node.type = "button"; node.disabled = disabled;
    node.addEventListener("click", run);
    return node;
  }
  async function submit(body) {
    if (busy) return;
    busy = true; error = null; pending = body; draw();
    try {
      const {action: operation, ...payload} = body;
      await client.request(operation, payload);
      pending = null;
      await monitor.refresh();
      onJobsChanged?.();
    } catch (failure) { error = failure?.message || "Update request outcome is unknown. Refresh before retrying."; }
    finally { busy = false; if (active) draw(); }
  }
  function draw() {
    const nodes = [el("h3", "Runtime updates"), el("p",
      "Check ComfyUI, SDK and engine releases without installing them. Updates use reviewed packages; a changed upstream revision may still need qualification or a runtime delivery. Existing calls keep their version. Other work can continue when resources permit.")];
    const controls = el("div", null, "creator-actions");
    controls.append(action("Check upstream updates", () => submit({action: "runtime_update_check", operation_id: commandId()}), busy),
      action("Refresh saved status", () => monitor.refresh().catch(failure => {error = failure.message; draw();}), busy));
    nodes.push(controls);
    if (busy) {
      const progress = el("progress"); progress.setAttribute("aria-label", "Submitting runtime update request"); nodes.push(progress);
    }
    if (error) nodes.push(el("p", error, "operations-inline-warning"));
    if (pending && !busy) nodes.push(action("Retry the same request", () => submit(pending)));
    if (!data) {
      nodes.push(el("p", "Reading saved runtime update status..."));
      root.replaceChildren(...nodes); return;
    }
    if (data.check_active) {
      const progress = el("progress"); progress.setAttribute("aria-label", "Checking runtime release metadata");
      nodes.push(progress, el("p", "Checking release metadata in the background. Other work can continue."));
    }
    const cli = el("fieldset", null, "creator-workspace-stack"); cli.append(el("legend", "Install or update CLI runtimes"));
    for (const [id, name] of [["cli.codex", "Codex SDK"], ["cli.grok", "Grok CLI"], ["cli.claude", "Claude SDK and bundled CLI"], ["cli.antigravity", "Antigravity CLI"]]) {
      const label = el("label");
      const box = el("input"); box.type = "checkbox"; box.checked = chosen.has(id); box.disabled = busy;
      box.addEventListener("change", () => {if (box.checked) chosen.add(id); else chosen.delete(id); draw();});
      const row = data.cli_updates?.components?.find(item => item.component_id === id);
      const offer = row?.status === "update_available" && row.latest_version ? ` (available: ${row.latest_version})` : "";
      label.append(box, el("span", name + offer)); cli.append(label);
    }
    cli.append(el("p", "Each one gets the current stable release. Downloads and checks can take several minutes (up to ten minutes per selected CLI). Busy activation is deferred; it does not stop a working call."),
      action("Install or update selected CLIs", () => submit({action: "runtime_cli_update", operation_id: commandId(), component_ids: [...chosen], confirmed: true}), busy || chosen.size === 0));
    for (const release of data.cli_releases ?? []) {
      if (!release.previous_version) continue;
      const name = {"cli.codex": "Codex SDK", "cli.grok": "Grok CLI", "cli.claude": "Claude SDK", "cli.antigravity": "Antigravity CLI"}[release.component_id] ?? release.component_id;
      cli.append(action(`Switch ${name} to ${release.previous_version}`, () => submit({action: "runtime_cli_switch_back", operation_id: commandId(),
        component_ids: [release.component_id], confirmed: true}), busy || data.jobs.jobs.some(job => job.active)));
    }
    nodes.push(cli);
    const jobs = el("div", null, "creator-workspace-stack");
    jobs.append(el("h4", "Background requests"));
    if (!data.jobs.jobs.length) jobs.append(el("p", "No saved runtime update requests."));
    for (const job of data.jobs.jobs) {
      const row = el("article", null, "settings-update-row"); row.dataset.runtimeUpdateJob = job.job_id;
      row.setAttribute("aria-live", "polite");
      const elapsed = Math.max(0, Math.floor((Date.now() - job.created_at_ns / 1e6) / 1000));
      row.append(el("strong", `${job.state}${job.active ? ` · ${elapsed}s elapsed` : ""}`), el("p", job.message), el("code", job.job_id));
      if (job.active) {
        const progress = el("progress"); progress.setAttribute("aria-label", `Runtime update ${job.state}`);
        row.append(progress, action("Cancel update", () => submit({action: "runtime_update_cancel", job_id: job.job_id}), busy));
      } else {
        const retry = accountUpdateRetry(job);
        if (retry) {
          row.append(action("Try again", () => submit({...retry, operation_id: commandId()}),
            busy || data.jobs.jobs.some(item => item.active)));
        }
        if (job.state === "deferred" && job.request?.action === "native_install" &&
            job.request.reviewed_bundle?.schema_version === 3 && job.result?.selected_release?.activated === false) {
          const prepared = job.result.prepared_pack_review;
          if (prepared) {
            const accepted = licenseChoices.get(job.job_id) ?? new Set();
            licenseChoices.set(job.job_id, accepted);
            const required = prepared.review.required_license_acceptances;
            row.append(el("p", "The runtime files are ready. Review these notices before installing offline. Agent Rocko’s own dependencies stay unchanged."));
            for (const notice of prepared.notices) {
              const details = el("details");
              details.append(el("summary", `Runtime notices: ${notice.license_id}`), el("pre", notice.text));
              row.append(details);
            }
            for (const [id, digest] of Object.entries(required)) {
              const label = el("label"), box = el("input");
              box.type = "checkbox"; box.checked = accepted.has(digest); box.disabled = busy || pending !== null;
              box.addEventListener("change", () => {if (box.checked) accepted.add(digest); else accepted.delete(digest); draw();});
              label.append(box, el("span", `Accept ${id}`)); row.append(label);
            }
            row.append(action("Approve and install prepared runtime", () => submit({action: "runtime_native_install",
              operation_id: commandId(), component_id: job.request.component_id, reviewed_bundle: job.request.reviewed_bundle,
              confirmed: true, timeout_seconds: Math.min(1800, job.request.timeout_seconds), prepared_review_sha256: prepared.review_sha256,
              accepted_license_sha256: {...required}}), busy || pending !== null || data.jobs.jobs.some(item => item.active) ||
                Object.values(required).some(digest => !accepted.has(digest))));
          } else row.append(action("Activate verified engine", () => submit({action: "runtime_native_install",
            operation_id: commandId(), component_id: job.request.component_id,
            reviewed_bundle: job.request.reviewed_bundle, confirmed: true,
            timeout_seconds: job.request.timeout_seconds}), busy || pending !== null || data.jobs.jobs.some(item => item.active)));
        }
        row.append(action("Remove request record", () => submit({action: "runtime_update_remove", job_id: job.job_id, revision: job.revision}), busy));
      }
      if (job.result) { const detail = el("details"); detail.append(el("summary", "Saved result"), el("pre", JSON.stringify(job.result, null, 2))); row.append(detail); }
      jobs.append(row);
    }
    nodes.push(jobs);
    const inventory = el("details");
    inventory.open = inventoryOpen;
    inventory.addEventListener("toggle", () => {inventoryOpen = inventory.open;});
    inventory.append(el("summary", `Engines, ComfyUI and SDKs (${data.entries.length})`), el("p", data.notice));
    for (const entry of data.entries) {
      const row = el("article", null, "settings-update-row");
      const upstream = entry.upstream;
      row.append(el("strong", entry.name),
        el("p", `Installed: ${entry.installed_version ?? "not installed"} · Agent Rocko offer: ${entry.offered_version}`),
        el("p", `Upstream: ${upstream.ref ?? "not checked"}${upstream.error ? " · check failed; last known result retained" : upstream.stale ? " · stale or unchecked" : ""}`));
      row.append(el("small", `Last confirmed: ${Number.isFinite(upstream.checked_at_ns) && upstream.checked_at_ns > 0 ? new Date(upstream.checked_at_ns / 1e6).toLocaleString() : "not checked"}`));
      if (entry.selected_release) row.append(el("p", `Selected upstream runtime: ${entry.selected_release.version}`, "operations-inline-note"));
      if (upstream.differs) row.append(el("p", "Upstream differs. This does not qualify it for installation.", "operations-inline-warning"));
      if (entry.qualified_update_available) row.append(el("p", "Agent Rocko offers a different qualified package. Review installation before changing the runtime."));
      if (entry.installation_path === "runtime_delivery") row.append(el("p", "Changing this dependency requires a reviewed runtime/source delivery."));
      else row.append(action(`Review ${entry.name} in Models`, () => navigate("models", "install")));
      const estimate = entry.estimate;
      if (estimate) row.append(el("small", `${estimate.download_bytes == null ? "Download size unknown" : `${(estimate.download_bytes / 1024 ** 2).toFixed(0)} MiB download`} · ${estimate.install_seconds == null ? "installation time unknown" : `about ${estimate.install_seconds}s installation`} · ${entry.requires_build ? "source build required" : "prepared package; no source build declared"}. Release this engine's active routes before replacing it.`));
      inventory.append(row);
    }
    nodes.push(inventory); root.replaceChildren(...nodes);
  }
  function connect() {
    unsubscribe?.();
    unsubscribe = monitor.subscribe(next => {
      data = next; if (!pending) error = null;
      const running = next.jobs.jobs.some(row => row.active);
      if (running !== jobsActive) { jobsActive = running; onJobsChanged?.(); }
      if (active) draw();
    });
    monitor.refresh().catch(failure => {error = failure.message; if (active) draw();});
  }
  draw(); connect();
  return Object.freeze({element: root,
    suspend() {active = false; unsubscribe?.(); unsubscribe = null;},
    resume() {active = true; connect(); draw();},
    dispose() {active = false; unsubscribe?.(); unsubscribe = null;}
  });
}
