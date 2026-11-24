"use strict";

import { ttsFieldContract } from "./tts-client.js";

function node(tag, text = "", className = "") {
  const result = document.createElement(tag); result.textContent = text; result.className = className; return result;
}
function field(label, control) {
  const result = node("label", label, "creator-field"); control.setAttribute("aria-label", label); result.append(control); return result;
}
function select(value, choices, change) {
  const control = node("select", "", "creator-input");
  for (const [key, label] of choices) { const option = node("option", label); option.value = key; control.append(option); }
  control.value = value; control.addEventListener("change", () => change(control.value)); return control;
}
function input(value, change, type = "text") {
  const control = node("input", "", "creator-input"); control.type = type; control.value = value;
  control.addEventListener("input", () => change(control.value)); return control;
}

export function timelineSpeechOptions(loaded, selectedIds, state) {
  const textIds = new Set(loaded.project.timeline.clips.filter(clip => clip.type === "text").map(clip => clip.id));
  const speech = JSON.parse(state.advanced || "{}");
  if (!speech || typeof speech !== "object" || Array.isArray(speech)) throw new TypeError("Speech overrides must be an object.");
  speech.request = { ...(speech.request ?? {}) };
  if (state.model) speech.model = state.model;
  const model = state.model || loaded.project.speech?.model;
  for (const [key, value] of Object.entries(state.values ?? {})) {
    if (value === "") continue;
    const contract = ttsFieldContract(state.catalog, model, key);
    speech.request[key] = contract.type === "boolean" ? value === "true" :
      contract.type === "array" ? JSON.parse(value) : ["integer", "number"].includes(contract.type) ? Number(value) : value;
  }
  const placement = { captions: state.captions === true, replace_source_text: state.replaceSource === true,
    replace_subtitles: state.replaceCaptions || "source" };
  for (const [key, value] of [["audio_track", state.audioTrack], ["subtitle_track", state.subtitleTrack]]) {
    if (value !== "" && value !== undefined) placement[key] = Number(value);
  }
  return { scope: state.scope || "selected", ...(state.scope === "track" ? { text_track: Number(state.textTrack) } :
    state.scope === "all" ? {} : { clip_ids: [...selectedIds].filter(id => textIds.has(id)) }),
  speech, placement, timeout_seconds: Number(state.timeout || 1800), continue_on_error: state.continueOnError === true };
}

/** One disposable observer; leaving the editor never cancels durable work. */
export function createTimelineSpeechPanel({ loaded, selectedIds, state, client, readCatalog, makeIdentity, onPlaced, onSaveDefaults }) {
  const panel = node("details", "", "vme-import-section"); panel.open = state.open === true;
  panel.addEventListener("toggle", () => { state.open = panel.open; });
  panel.append(node("summary", "Generate timeline Speech"));
  const content = node("div"); panel.append(content);
  let disposed = false, busy = false, timer = null, controller = null;
  state.values ??= {}; state.batches ??= [];
  const proof = () => loaded.selector.kind === "named" ? { expected_revision: loaded.revision } : { expected_change_token: loaded.change_token };
  const projectMatches = batch => JSON.stringify(batch.project) === JSON.stringify(loaded.selector);
  const schedule = () => {
    clearTimeout(timer);
    if (!disposed && !state.error && state.result?.active) timer = setTimeout(() => perform({ action: "status", batch_id: state.result.batch_id }), 1500);
  };
  async function perform(request) {
    if (disposed || busy) return;
    busy = true; state.error = null; clearTimeout(timer); draw();
    controller = new AbortController();
    try {
      const value = await client.speechAction(request, { signal: controller.signal });
      if (disposed) return;
      if (request.action === "list") state.batches = value.batches.filter(projectMatches);
      else if (request.action === "preview") state.review = { request: structuredClone(request), count: value.plan.items.length };
      else if (request.action === "forget") { state.result = null; state.pending = null; state.batches = state.batches.filter(row => row.batch_id !== request.batch_id); }
      else {
        state.result = value;
        if (value.state === "completed" && state.appliedBatch !== value.batch_id) {
          state.appliedBatch = value.batch_id;
          await onPlaced(value.placement_receipt);
        }
      }
    } catch (error) { if (!disposed) state.error = error.message; }
    finally { busy = false; if (!disposed) { draw(); schedule(); } }
  }
  function button(label, action, disabled = false) {
    const result = node("button", label, "button secondary"); result.type = "button"; result.disabled = busy || disabled;
    result.addEventListener("click", () => { try { action(); } catch (error) { state.error = error.message; draw(); } }); return result;
  }
  function draw() {
    content.replaceChildren();
    content.append(node("p", "Generate text clips, then place the saved audio in one undo step. Install and load the chosen model in Speech first. Closing this view keeps the batch running.", "creator-field-help"));
    if (state.error) content.append(node("p", state.error, "inline-notice"));
    const fields = node("div", "", "creator-form-grid two");
    fields.append(field("Text clips", select(state.scope || "selected", [["selected", "Selected text clips"], ["track", "One text layer"], ["all", "All text clips"]], value => { state.scope = value; state.review = null; draw(); })));
    const textTracks = loaded.project.timeline.tracks.filter(row => row.type === "text");
    if (state.scope === "track") {
      state.textTrack ??= String(textTracks[0]?.track ?? 2);
      fields.append(field("Text layer", select(state.textTrack, textTracks.map(row => [String(row.track), row.name || `Layer ${row.track}`]), value => { state.textTrack = value; })));
    }
    const choices = [["", "Use project / clip settings"], ...Object.entries(state.catalog?.models ?? {}).map(([key, model]) => [key, model.name || key])];
    fields.append(field("Speech model", select(state.model || "", choices, value => { state.model = value; state.values = {}; state.review = null; draw(); })));
    content.append(fields, button("Load model options", async () => {
      if (busy) return;
      busy = true; draw(); controller = new AbortController();
      try { const value = await readCatalog({ signal: controller.signal }); if (!disposed) state.catalog = value.upstream; }
      catch (error) { if (!disposed) state.error = error.message; }
      finally { busy = false; if (!disposed) { draw(); schedule(); } }
    }));
    const model = state.model || loaded.project.speech?.model;
    const settings = node("details"); settings.open = state.settingsOpen === true;
    settings.addEventListener("toggle", () => { state.settingsOpen = settings.open; }); settings.append(node("summary", "Voice and generation settings"));
    const settingsGrid = node("div", "", "creator-form-grid two");
    for (const key of state.catalog?.models?.[model]?.accepted_fields ?? []) {
      if (key === "text") continue;
      const spec = ttsFieldContract(state.catalog, model, key), value = state.values[key] ?? "";
      const update = value => { state.values[key] = value; state.review = null; };
      let control;
      if (spec.type === "boolean") control = select(value, [["", "Use saved / model default"], ["true", "On"], ["false", "Off"]], update);
      else if (spec.values || spec.formats) control = select(value, [["", "Use saved / model default"], ...(spec.values || spec.formats).map(value => [value, spec.value_labels?.[value] || value])], update);
      else {
        control = input(value, update, ["integer", "number"].includes(spec.type) ? "number" : "text");
        control.placeholder = spec.type === "array" ? '["value"]' : (spec.placeholder || "Use saved / model default");
        if (spec.minimum !== undefined) control.min = spec.minimum;
        if (spec.maximum !== undefined) control.max = spec.maximum;
        if (spec.type === "number") control.step = "any";
        if (spec.max_chars) control.maxLength = spec.max_chars;
      }
      settingsGrid.append(field(spec.label || key.replaceAll("_", " "), control));
    }
    settings.append(settingsGrid);
    const advanced = node("textarea", "", "creator-textarea"); advanced.value = state.advanced || "{}"; advanced.rows = 3;
    advanced.addEventListener("input", () => { state.advanced = advanced.value; state.review = null; });
    settings.append(field("Additional overrides (JSON)", advanced), node("p", "Optional model, request and reference consent values. Blank fields inherit project then clip settings; this batch's explicit values take precedence.", "creator-field-help"));
    settings.append(button("Save as project defaults", () => onSaveDefaults(timelineSpeechOptions(loaded, selectedIds, state).speech)));
    content.append(settings);
    const placement = node("div", "", "creator-form-grid two");
    for (const [key, label, kind] of [["audioTrack", "Audio layer", "audio"], ["subtitleTrack", "Caption layer", "text"]]) {
      placement.append(field(label, select(state[key] ?? "", [["", "Automatic"], ...loaded.project.timeline.tracks.filter(row => row.type === kind).map(row => [String(row.track), row.name || `Layer ${row.track}`])], value => { state[key] = value; })));
    }
    const check = (label, key) => { const control = node("input", "", "creator-checkbox"); control.type = "checkbox"; control.checked = state[key] === true;
      control.setAttribute("aria-label", label); control.addEventListener("change", () => { state[key] = control.checked; });
      const row = node("label", "", "creator-check"); row.append(control, node("span", label)); return row; };
    placement.append(check("Generate captions", "captions"), check("Replace source text with captions", "replaceSource"),
      field("Replace existing captions", select(state.replaceCaptions || "source", [["none", "Keep existing"], ["source", "For these text clips"], ["track", "On the caption layer"]], value => { state.replaceCaptions = value; })),
      field("Batch time limit (seconds)", input(state.timeout || 1800, value => { state.timeout = value; }, "number")), check("Continue after a failed item", "continueOnError"));
    content.append(placement);
    const request = () => ({ action: "preview", project: loaded.selector, ...proof(), options: timelineSpeechOptions(loaded, selectedIds, state) });
    const actions = node("div", "", "creator-actions");
    actions.append(button("Review batch", () => perform(request())), button("Saved batches", () => perform({ action: "list" })));
    if (state.review) {
      content.append(node("p", `${state.review.count} text clips reviewed. Generation starts only when you choose Start batch.`, "inline-notice"));
      actions.append(button("Start batch", () => {
        if (JSON.stringify(request()) !== JSON.stringify(state.review.request)) throw new TypeError("Settings or project changed. Review the batch again.");
        const { batch_id: _batchId, ...prior } = state.pending || {};
        if (state.pending && JSON.stringify({ ...prior, action: "preview" }) !== JSON.stringify(state.review.request)) {
          throw new TypeError("A previous start is pending. Recover it or open Saved batches before starting another batch.");
        }
        state.pending ??= { ...state.review.request, action: "start", batch_id: makeIdentity("timeline-speech") };
        return perform(state.pending);
      }, state.result?.active));
    }
    if (state.pending && !state.result) actions.append(button("Recover start", () => perform(state.pending)));
    content.append(actions);
    for (const batch of state.batches) content.append(button(`${batch.batch_id} (${batch.state})`, () => perform({ action: "status", batch_id: batch.batch_id })));
    const result = state.result;
    if (result) {
      const status = node("p", `${result.state}: ${result.completed_items}/${result.items.length} audio results saved`, "inline-notice"); status.setAttribute("role", "status"); content.append(status);
      if (result.failure) content.append(node("p", result.failure, "creator-field-help"));
      const details = node("details"); details.append(node("summary", "Item results"));
      for (const item of result.items) {
        details.append(node("p", `${item.clip_id}: ${item.state} (attempt ${item.attempt})`, "creator-field-help"));
        if (item.result) details.append(node("code", item.result.audio_artifact_id));
        if (item.failure) details.append(node("p", item.failure));
      }
      content.append(details);
      const controls = node("div", "", "creator-actions");
      controls.append(button("Refresh status", () => perform({ action: "status", batch_id: result.batch_id })));
      if (result.active) controls.append(button("Stop batch", () => perform({ action: "cancel", batch_id: result.batch_id })));
      else if (result.state !== "completed") {
        controls.append(button("Resume batch", () => perform({ action: "resume", batch_id: result.batch_id, ...proof() })),
          button("Retry failed", () => perform({ action: "resume", batch_id: result.batch_id, retry_failed: true, ...proof() })),
          button("Stop saved job", () => perform({ action: "cancel", batch_id: result.batch_id })));
      }
      if (!result.active) controls.append(button("Forget batch record", () => {
        if (globalThis.confirm?.("Forget this batch record? Saved media and timeline clips are kept.")) perform({ action: "forget", batch_id: result.batch_id, confirmation: "forget:"+result.batch_id });
      }));
      if (result.state === "completed") controls.append(button("New batch", () => { state.result = null; state.pending = null; state.review = null; draw(); }));
      content.append(controls);
    }
    for (const control of content.querySelectorAll("input, select, textarea")) control.disabled = busy;
  }
  draw(); schedule();
  return { element: panel, dispose() { disposed = true; clearTimeout(timer); controller?.abort(); } };
}
