"use strict";

import { ttsFieldContract } from "./tts-client.js";

function node(tag, text = "", className = "") {
  const element = document.createElement(tag); element.textContent = text; element.className = className; return element;
}
function field(label, control) {
  const row = node("label", label, "creator-field"); control.setAttribute("aria-label", label); row.append(control); return row;
}

export function creatorProductionPlan(getProduction, getName, state) {
  if (state.projectSource === "saved") {
    const saved = state.savedProject;
    if (!saved || saved.selector.kind !== "named" || saved.selector.name !== state.savedProjectName?.trim())
      throw new TypeError("Load the saved project's current revision before reviewing.");
    return { source_project: structuredClone(saved.selector), expected_revision: saved.revision,
      render: state.render !== false, timeout_seconds: Number(state.timeout || 1800),
      ...(state.sourceRenderId?.trim() ? { source_render_operation_id: state.sourceRenderId.trim() } : {}) };
  }
  const speech = JSON.parse(state.advanced || "{}");
  if (!speech || typeof speech !== "object" || Array.isArray(speech)) throw new TypeError("Speech overrides must be an object.");
  speech.model = state.model || speech.model;
  speech.request = { ...(speech.request ?? {}) };
  for (const [key, value] of Object.entries(state.values ?? {})) {
    if (value === "") continue;
    const spec = ttsFieldContract(state.catalog, speech.model, key);
    speech.request[key] = spec.type === "boolean" ? value === "true" : spec.type === "array" ? JSON.parse(value) :
      ["integer", "number"].includes(spec.type) ? Number(value) : value;
  }
  return { project_name: getName().trim(), production: getProduction(), speech,
    setup: { mode: state.mode || "existing", ...(state.mode === "dedicated" ? { device: state.device || null, precision: state.precision || "auto" } : {}) },
    captions: state.captions !== false, render: state.render !== false, timeout_seconds: Number(state.timeout || 1800),
    ...(state.normalizeNarration === true ? { normalize_narration: true } : {}) };
}

/** Saved server stages survive navigation; the UI owns only its observer. */
export function createCreatorProductionPanel({ client, speechClient, getProduction, getName, state, makeIdentity, openProject }) {
  const root = node("details", "", "vme-import-section"); root.open = state.open === true;
  root.addEventListener("toggle", () => { state.open = root.open; });
  root.append(node("summary", "Narration and render workflow"));
  const content = node("div"); root.append(content);
  let disposed = false, busy = false, timer = null, controller = null;
  state.values ??= {}; state.productions ??= [];
  const plan = () => creatorProductionPlan(getProduction, getName, state);
  let checkpointWatch = null;
  const schedule = () => {
    clearTimeout(timer);
    const result = state.result, delivery = result?.automatic_continuation?.delivery;
    const unresolved = delivery && !result.active && !result.automatic_continuation.stop_requested &&
      ["not_published", "pending", "deferred", "resume_requested"].includes(delivery.state);
    let watching = false;
    if (unresolved) {
      const identity = JSON.stringify([result.production_id, delivery.root_id, delivery.occurrence_id,
        delivery.project_revision, delivery.project_change_token]);
      if (!checkpointWatch) checkpointWatch = { identity, until: Date.now() + 30_000, reads: 0 };
      if (checkpointWatch.identity === identity && Date.now() < checkpointWatch.until && checkpointWatch.reads < 20) {
        checkpointWatch.reads += 1; watching = true;
      }
    }
    if (!disposed && !state.error && (result?.active || watching))
      timer = setTimeout(() => perform({ action: "status", production_id: result.production_id }), 1500);
  };
  async function run(task) {
    if (disposed || busy) return;
    busy = true; state.error = null; clearTimeout(timer); controller = new AbortController(); draw();
    try { await task(controller.signal); }
    catch (error) { if (!disposed) state.error = error.message; }
    finally { busy = false; if (!disposed) { draw(); schedule(); } }
  }
  function perform(request) {
    return run(async signal => {
      if (request.action !== "status" || state.result?.production_id !== request.production_id) checkpointWatch = null;
      const result = await client.productionAction(request, { signal });
      if (disposed) return;
      if (request.action === "preview") state.review = { plan: structuredClone(request.plan), warnings: result.warnings };
      else if (request.action === "list") {
        state.productions = result.productions;
        state.productionNextCursor = result.next_cursor ?? null;
      }
      else if (request.action === "forget") {
        state.result = state.pending = state.review = null;
        state.productions = state.productions.filter(row => row.production_id !== request.production_id);
      } else state.result = result;
    });
  }
  function button(label, callback, disabled = false) {
    const value = node("button", label, "button secondary"); value.type = "button"; value.disabled = busy || disabled;
    value.addEventListener("click", () => { try { callback(); } catch (error) { state.error = error.message; draw(); } }); return value;
  }
  function input(value, update, type = "text") {
    const control = node("input", "", "creator-input"); control.type = type; control.value = String(value);
    control.addEventListener("input", () => { update(control.value); state.review = null; }); return control;
  }
  function select(value, choices, update) {
    const control = node("select", "", "creator-input");
    for (const [key, label] of choices) { const option = node("option", label); option.value = key; control.append(option); }
    control.value = value; control.addEventListener("change", () => { update(control.value); state.review = null; draw(); }); return control;
  }
  function check(label, key, defaultValue = true) {
    const control = node("input", "", "creator-checkbox"); control.type = "checkbox"; control.checked = state[key] ?? defaultValue;
    control.setAttribute("aria-label", label); control.addEventListener("change", () => { state[key] = control.checked; state.review = null; });
    const row = node("label", "", "creator-check"); row.append(control, node("span", label)); return row;
  }
  function draw() {
    content.replaceChildren();
    content.append(field("Production source", select(state.projectSource || "new", [["new", "New narrated project"], ["saved", "Saved editor project"]], value => { state.projectSource = value; })));
    if (state.error) content.append(node("p", state.error, "inline-notice"));
    if (state.projectSource === "saved") {
      content.append(node("p", "Continue with a saved editor project and its media. Review its current version before rendering. You can reuse an existing render without running it again.", "creator-field-help"),
        field("Saved project name", input(state.savedProjectName || "", value => { state.savedProjectName = value; state.savedProject = null; })),
        button("Load saved project revision", () => run(async signal => {
          const saved = await client.loadProject({ kind: "named", name: (state.savedProjectName || "").trim() }, { signal });
          if (!disposed) { state.savedProject = saved; state.review = null; }
        })),
        field("Existing render ID (optional)", input(state.sourceRenderId || "", value => { state.sourceRenderId = value; })));
      if (state.savedProject) content.append(node("p", `Loaded revision ${state.savedProject.revision}. Later edits require another review.`, "creator-field-help"));
    } else {
    content.append(node("p", "Use the shots above and add narration to each. This workflow creates a new project, generates Speech, releases its extra worker, and waits for your review before rendering. Install the model in Speech first.", "creator-field-help"));
    const grid = node("div", "", "creator-form-grid two");
    grid.append(field("Narrator", select(state.model || "", [["", "Choose a Speech model"], ...Object.entries(state.catalog?.models ?? {}).map(([id, model]) => [id, model.name || id])], value => { state.model = value; state.values = {}; })),
      field("Speech capacity", select(state.mode || "existing", [["existing", "Use existing pool"], ["dedicated", "Start one extra worker"]], value => { state.mode = value; })));
    content.append(grid, button("Load Speech options", () => run(async signal => {
      const [catalog, devices] = await Promise.all([speechClient.readCatalog({ signal }), speechClient.readDevices({ signal })]);
      if (!disposed) { state.catalog = catalog.upstream; state.precisions = catalog.precision_options; state.devices = devices.upstream.devices; }
    })));
    if (state.mode === "dedicated") {
      const setup = node("div", "", "creator-form-grid two");
      const devices = Array.isArray(state.devices) ? state.devices : [];
      const precisions = state.precisions?.[state.model] ?? ["auto"];
      if (!precisions.includes(state.precision)) state.precision = "auto";
      setup.append(field("Narration device", select(state.device || "", [["", "Automatic"], ["cpu", "CPU"], ...devices.filter(row => String(row.id || row.device || "").startsWith("cuda:")).map(row => [row.id || row.device, row.name || row.id || row.device])], value => { state.device = value; })),
        field("Extra worker precision", select(state.precision, precisions.map(value => [value, {auto:"Automatic",fp32:"32-bit",fp16:"16-bit",bf16:"BFloat16"}[value]]), value => { state.precision = value; })));
      content.append(setup, node("p", "Choosing a GPU also sends narration there; conflicting voice settings are rejected before starting. Automatic lets Agent Rocko choose. Precision applies to the additional worker. Cleanup stops only the worker this task created.", "creator-field-help"));
    }
    const settings = node("details"); settings.open = state.settingsOpen === true;
    settings.addEventListener("toggle", () => { state.settingsOpen = settings.open; }); settings.append(node("summary", "Voice settings"));
    const voice = node("div", "", "creator-form-grid two");
    for (const key of state.catalog?.models?.[state.model]?.accepted_fields ?? []) {
      if (["text", "worker_id"].includes(key)) continue;
      const spec = ttsFieldContract(state.catalog, state.model, key), value = state.values[key] ?? "", update = value => { state.values[key] = value; };
      let control;
      if (spec.type === "boolean" || spec.enum) control = select(String(value), [["", "Default"], ...(spec.type === "boolean" ? [["true", "Yes"], ["false", "No"]] : spec.enum.map(item => [String(item), String(item)]))], update);
      else {
        control = input(value, update, ["integer", "number"].includes(spec.type) ? "number" : "text");
        if (spec.minimum !== undefined) control.min = spec.minimum;
        if (spec.maximum !== undefined) control.max = spec.maximum;
        if (spec.type === "number") control.step = "any";
      }
      voice.append(field(spec.label || key.replaceAll("_", " "), control));
    }
    const advanced = node("textarea", "", "creator-textarea"); advanced.value = state.advanced || "{}"; advanced.rows = 3;
    advanced.addEventListener("input", () => { state.advanced = advanced.value; state.review = null; });
    settings.append(voice, field("Additional Speech overrides (JSON)", advanced), node("p", "Use model, request and consent fields for advanced or reference-voice settings.", "creator-field-help"));
    content.append(settings);
    }
    const options = node("div", "", "creator-form-grid two");
    const timeout = input(state.timeout || 1800, value => { state.timeout = value; }, "number"); timeout.min = 30; timeout.max = 7200;
    if (state.projectSource !== "saved") options.append(check("Generate captions", "captions"), check("Normalize narration loudness", "normalizeNarration", false));
    options.append(check("Render after approval", "render"), field("Time limit (seconds)", timeout)); content.append(options);
    const actions = node("div", "", "creator-actions");
    actions.append(button("Review workflow", () => perform({ action: "preview", plan: plan() })), button("Saved productions", () => perform({ action: "list" })));
    if (state.review) {
      actions.append(button("Start production", () => {
        if (JSON.stringify(plan()) !== JSON.stringify(state.review.plan)) throw new TypeError("Shots or settings changed. Review again.");
        if (state.pending && JSON.stringify(state.pending.plan) !== JSON.stringify(state.review.plan)) throw new TypeError("Recover the previous start before starting another production.");
        state.pending ??= { action: "start", production_id: makeIdentity("production"), plan: state.review.plan };
        return perform(state.pending);
      }, state.result?.active));
      for (const warning of state.review.warnings) content.append(node("p", warning, "creator-field-help"));
    }
    if (state.pending && !state.result) actions.append(button("Recover start", () => perform(state.pending)));
    content.append(actions);
    for (const production of state.productions) content.append(button(`${production.project.name} · ${production.state}`, () => perform({ action: "status", production_id: production.production_id })));
    if (state.productionNextCursor) content.append(button("Next saved productions", () =>
      perform({ action: "list", after_document_id: state.productionNextCursor })));
    const result = state.result;
    if (result) {
      const status = node("p", `${result.stage}: ${result.state}`, "inline-notice"); status.setAttribute("role", "status"); status.setAttribute("aria-live", "polite"); content.append(status);
      if (result.failure) content.append(node("p", result.failure, "creator-field-help"));
      const delivery = result.automatic_continuation?.delivery;
      if (delivery) {
        const labels = { not_published: "Automatic continuation has not been queued yet.", pending: "Automatic continuation is queued.",
          deferred: "Automatic continuation is waiting for the existing session.", resume_requested: "Automatic continuation is waiting to resume.",
          waiting_approval: "Automatic continuation is waiting for approval.", delivered: "Automatic continuation was delivered.",
          blocked: "Automatic continuation is blocked.", indeterminate: "Automatic continuation outcome is unconfirmed.",
          cleanup_required: "Automatic continuation needs cleanup.", failed: "Automatic continuation failed.", cancelled: "Automatic continuation was cancelled.",
          stale: "The project changed; this continuation does not describe its current revision.", unconfirmed: "Current continuation evidence could not be confirmed." };
        const reasons = { continuation_expired: "The original task's continuation time expired.",
          authorization_or_control_unavailable: "Its saved authorization or controls are unavailable.",
          checkpoint_or_saved_evidence_unavailable: "Its checkpoint or saved evidence is unavailable.",
          continuation_budget_exhausted: "Its continuation allowance is exhausted.", deferrals_exhausted: "Automatic progress checks have stopped. Refresh to check again.",
          execution_outcome_unconfirmed: "A started turn has no terminal receipt.", notification_cleanup_required: "Notification cleanup is not confirmed.",
          host_interrupted: "The host stopped during this continuation; it was not marked as your Stop and was not rerun." };
        const message = node("p", [labels[delivery.state], reasons[delivery.reason]].filter(Boolean).join(" "), "creator-field-help");
        message.setAttribute("role", "status"); message.setAttribute("aria-live", "polite"); content.append(message);
      }
      if (result.receipts.adopted_render) content.append(node("p", "This production observes an existing render. Stop production ends its continuation; stop the original render separately if needed.", "creator-field-help"));
      const stages = node("details"); stages.append(node("summary", "Saved stages"));
      for (const name of Object.keys(result.receipts)) stages.append(node("p", name.replaceAll("_", " "), "creator-field-help"));
      if (result.receipts.speech_request) stages.append(node("p", `Speech batch: ${result.receipts.speech_request.batch_id}`, "creator-field-help"));
      content.append(stages);
      const controls = node("div", "", "creator-actions"), base = { production_id: result.production_id };
      controls.append(button("Refresh status", () => perform({ ...base, action: "status" })), button("Open project", () => openProject(result.project)));
      if (result.active) controls.append(button("Stop production", () => perform({ ...base, action: "cancel" })));
      else {
        if (result.state === "awaiting_review") {
          content.append(node("p", `Review project revision ${result.review.revision}: listen to the narration, inspect captions and shot timing, then approve. A project edit requires a refreshed review.`, "creator-field-help"));
          controls.append(button(result.review.render_requested ? "Approve and render" : "Approve production", () => perform({ ...base, action: "approve", expected_review_token: result.review_token })));
        }
        if (result.state !== "completed") controls.append(button(result.state === "awaiting_review" ? "Refresh review" : "Resume production", () => perform({ ...base, action: "resume" })),
          button("Retry failed Speech", () => perform({ ...base, action: "resume", retry_failed: true })), button("Stop saved work", () => perform({ ...base, action: "cancel" })));
        controls.append(button("Forget record", () => { if (globalThis.confirm?.("Forget this workflow and its Speech batch record? Saved media and projects are kept.")) perform({ ...base, action: "forget", confirmation: "forget:"+result.production_id }); }));
        if (result.state === "completed") controls.append(button("New production", () => { clearTimeout(timer); checkpointWatch = null; state.pending = state.result = state.review = null; draw(); }));
      }
      content.append(controls);
    }
    for (const control of content.querySelectorAll("input,select,textarea")) control.disabled = busy;
  }
  draw(); schedule();
  return { element: root, dispose() { disposed = true; clearTimeout(timer); controller?.abort(); } };
}
