"use strict";
import { validateASRRequest, restrictASRTaskOptions } from "./asr-validation.js";

import { ASR_SIZES, isASRChoice, isASRReceiptChoice } from "./asr-choices.js";
import {errorState,loadingState} from "./ui-states.js";

const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const OPERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$/;
const PROJECT_NAME = /^[A-Za-z0-9][A-Za-z0-9._ -]{0,95}$/;
const FINISH_PROFILES = Object.freeze([
  "balanced", "bass_forward", "melody_forward", "soft_bed", "punchy"
]);

function element(tagName, className = "", text = null) {
  const node = document.createElement(tagName);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

function button(label, className = "button") {
  const node = element("button", className, label);
  node.type = "button";
  return node;
}

function fieldShell(label, description = "") {
  const shell = element("label", "creator-field");
  shell.append(element("span", "creator-field-label", label));
  if (description) shell.append(element("small", "creator-field-help", description));
  return shell;
}

function statusChip(label, tone = "") {
  return element("span", `status-chip${tone ? ` ${tone}` : ""}`, label);
}

function header(title, description, chips = []) {
  const result = element("header", "creator-workspace-header");
  const copy = element("div", "creator-workspace-heading");
  copy.append(element("span", "panel-kicker", "AUDIO RECIPES"));
  copy.append(element("h2", "", title), element("p", "", description));
  const chipRow = element("div", "creator-chip-row");
  chips.forEach((chip) => chipRow.append(statusChip(chip.label, chip.tone)));
  result.append(copy, chipRow);
  return result;
}

function codeValue(value) {
  const serialized = JSON.stringify(value, null, 2);
  return serialized.length > 32_768 ? `${serialized.slice(0, 32_768)}\n… bounded display` : serialized;
}

function resultInspector(state, emptyText) {
  const inspector = element("aside", "panel creator-inspector");
  inspector.append(element("span", "panel-kicker", "RESULT"));
  if (state.error) inspector.append(element("p", "inline-error", state.error.message || String(state.error)));

  if (state.result || state.operation) {
    // Compose summary
    let summary = null;
    let metrics = null;
    let opState = null;
    let failure = null;
    let detailsValue = state.result ?? { operation: state.operation };
    let artifactReady = false;

    // State label mapping
    const stateMap = {
      queued: "Queued",
      running: "Running",
      completed: "Completed",
      failed: "Failed",
      cancelled: "Cancelled"
    };

    // Operation state and metrics
    const currentOperation = state.operation ?? state.result?.operation;
    if (currentOperation && typeof currentOperation === "object") {
      opState = currentOperation.state || null;
      failure = currentOperation.failure_code || null;
      if (currentOperation.result && typeof currentOperation.result === "object") {
        const r = currentOperation.result;
        if (r.analysis && typeof r.analysis === "object") {
          const a = r.analysis;
          const parts = [];
          if (Number.isFinite(a.beat_count)) parts.push(`${a.beat_count} beats`);
          if (Number.isFinite(a.estimated_bpm)) parts.push(`~${a.estimated_bpm.toFixed(1)} BPM`);
          if (Number.isFinite(a.duration)) parts.push(`${a.duration.toFixed(1)} s`);
          if (parts.length) metrics = parts.join(" \u00b7 ");
        }
        if (opState === "completed" && r.beat_map_artifact) artifactReady = "Beat map ready";
        if (opState === "completed" && r.artifact) artifactReady = "Audio ready";
      }
    } else if (state.result?.executes === false && state.result.plan) {
      summary = "Ready to review";
    }

    // Top-level artifact (audio generation shape)
    if (!artifactReady && state.result?.artifact) {
      artifactReady = "Audio ready";
    }

    // Compose status line
    let statusLine = null;
    if (opState) {
      const label = stateMap[opState] || opState;
      statusLine = element("div", "creator-result-status", label);
    }

    // Compose metrics line
    let metricsLine = null;
    if (metrics) {
      metricsLine = element("div", "creator-result-metrics", metrics);
    }

    // Compose artifact ready line
    let artifactLine = null;
    if (artifactReady) {
      artifactLine = element("div", "creator-result-artifact", artifactReady);
    }

    // Compose summary for preflight/unknown
    if (!metrics && !artifactReady && !summary && !statusLine) {
      summary = "Result available";
    }

    // Status region
    const statusRegion = element("div", "creator-result-summary");
    statusRegion.setAttribute("role", "status");
    statusRegion.setAttribute("aria-live", "polite");
    if (statusLine) statusRegion.append(statusLine);
    if (metricsLine) statusRegion.append(metricsLine);
    if (artifactLine) statusRegion.append(artifactLine);
    if (summary) statusRegion.append(element("div", "creator-result-generic", summary));
    inspector.append(statusRegion);

    if (failure) {
      inspector.append(element("p", "inline-error", `Failure: ${failure}`));
    }

    // Details
    const details = element("details", "creator-json-details");
    details.append(element("summary", "", "Details"));
    const pre = element("pre", "creator-json");
    pre.textContent = codeValue(detailsValue);
    details.append(pre);
    inspector.append(details);
  } else {
    inspector.append(element("p", "creator-empty-copy", emptyText));
  }
  return inspector;
}

function loadingPanel(message) {
  return loadingState(message,{element,className:"creator-loading-panel"});
}

function errorPanel(message, retry, fallback="Audio tools could not be loaded.") {
  return errorState(message,{element,className:"creator-error-panel",fallback,onRetry:retry});
}

function createLifecycle(reportError) {
  let active = true;
  let suspended = false;
  let epoch = 0;
  let controller = null;

  function run(context, operation, onSuccess, onFailure) {
    controller?.abort();
    controller = new AbortController();
    epoch += 1;
    const selectedEpoch = epoch;
    return Promise.resolve()
      .then(() => operation(controller.signal))
      .then((value) => {
        if (active && !suspended && selectedEpoch === epoch) onSuccess(value);
      })
      .catch((error) => {
        if (error?.name === "AbortError" || !active || suspended || selectedEpoch !== epoch) return;
        reportError(context, error);
        onFailure(error);
      });
  }

  return {
    run,
    active: () => active && !suspended,
    dispose() {
      active = false;
      epoch += 1;
      controller?.abort();
      controller = null;
    },
    suspend() {
      suspended = true;
      epoch += 1;
      controller?.abort();
      controller = null;
    },
    resume() {
      if (active) suspended = false;
    }
  };
}

function finiteNumber(raw, name, minimum, maximum, { optional = false } = {}) {
  if (optional && String(raw ?? "").trim() === "") return null;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be between ${minimum} and ${maximum}.`);
  }
  return value;
}

function wholeNumber(raw, name, minimum, maximum, { optional = false } = {}) {
  if (optional && String(raw ?? "").trim() === "") return null;
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be a whole number between ${minimum} and ${maximum}.`);
  }
  return value;
}

function boundedText(raw, name, maximum, { optional = false } = {}) {
  const value = String(raw ?? "").trim();
  if ((optional && value === "") || (value.length > 0 && value.length <= maximum && !/[\u0000-\u001f\u007f]/u.test(value))) {
    return value || null;
  }
  throw new TypeError(`${name} must be ${optional ? "empty or " : ""}1–${maximum} control-free characters.`);
}

function artifactId(raw, name) {
  const value = String(raw ?? "").trim();
  if (!ARTIFACT_ID.test(value)) throw new TypeError(`${name} must be an exact sha256 artifact ID.`);
  return value;
}

function operationId(raw, name) {
  const value = String(raw ?? "").trim();
  if (!OPERATION_ID.test(value)) throw new TypeError(`${name} is invalid.`);
  return value;
}

export function normalizeVMEAudioRequest(raw) {
  const styleId = raw?.randomMode ? "__random__" : boundedText(raw?.styleId, "Style", 128);
  const duration = finiteNumber(raw?.duration, "Duration", 1, 600);
  const key = boundedText(raw?.key, "Key", 16, { optional: true });
  const tempo = finiteNumber(raw?.tempo, "Tempo", 20, 320, { optional: true });
  const seed = wholeNumber(raw?.seed, "Seed", 0, 2 ** 32 - 1, { optional: true });
  const profile = String(raw?.finishProfile ?? "balanced");
  if (!FINISH_PROFILES.includes(profile)) throw new TypeError("Finish profile is unsupported.");
  const request = {
    style_id: styleId,
    duration_s: duration,
    finish: {
      profile,
      bass_presence: finiteNumber(raw?.bassPresence, "Bass presence", 0, 1),
      lead_focus: finiteNumber(raw?.leadFocus, "Lead focus", 0, 1),
      drum_punch: finiteNumber(raw?.drumPunch, "Drum punch", 0, 1),
      pad_space: finiteNumber(raw?.padSpace, "Pad space", 0, 1),
      master_gain_db: finiteNumber(raw?.masterGain, "Master gain", -6, 3)
    }
  };
  if (key !== null && !/^[A-G](?:#|b)?m?$/.test(key)) throw new TypeError("Use a key such as C, Cm, F# or Bbm.");
  if (raw?.randomMode) {
    const family = raw.family || null;
    if (![null, "electronic", "ambient", "cinematic", "acoustic", "world", "jazz", "classical"].includes(family)) throw new TypeError("Unsupported recipe family.");
    request.random = { family, ...Object.fromEntries(["mood", "energy", "brightness"].map(name => [name, finiteNumber(raw[name] ?? 0.5, name, 0, 1)])) };
  }
  if (key !== null) request.key = key;
  if (tempo !== null) request.tempo = tempo;
  if (seed !== null) request.seed = seed;
  return request;
}

export function normalizeVMEBeatRequest(raw) {
  const focus = String(raw?.frequencyFocus ?? "full");
  if (!["full", "low", "mid", "high"].includes(focus)) throw new TypeError("Frequency focus is unsupported.");
  return {
    sourceArtifactId: artifactId(raw?.sourceArtifactId, "Source audio"),
    settings: {
      algorithm: "onset_energy_v1",
      frequency_focus: focus,
      sensitivity: finiteNumber(raw?.sensitivity, "Sensitivity", 0, 1),
      min_interval: finiteNumber(raw?.minInterval, "Minimum interval", 0.05, 2),
      max_beats: wholeNumber(raw?.maxBeats, "Maximum beats", 1, 20_000)
    },
    maxDurationSeconds: finiteNumber(raw?.maxDuration, "Maximum duration", 0.1, 1800)
  };
}

export function normalizeVMETranscriptionRequest(raw) {
  const projectKind = raw?.projectKind === "named" ? "named" : "current";
  const project = projectKind === "named"
    ? { kind: "named", name: boundedText(raw?.projectName, "Project name", 96) }
    : { kind: "current" };
  if (project.kind === "named" && (!PROJECT_NAME.test(project.name) || [".", ".."].includes(project.name))) {
    throw new TypeError("Project name is invalid.");
  }
  const whisperSize = String(raw?.whisperSize ?? "base");
  if (!ASR_SIZES.includes(whisperSize)) throw new TypeError("Whisper size is unsupported.");
  const task = String(raw?.task ?? "transcribe");
  if (!["transcribe", "translate"].includes(task)) throw new TypeError("Transcription task is unsupported.");
  validateASRRequest(whisperSize, task, raw?.language);
  let textStyle = null;
  const styleText = String(raw?.textStyleText ?? "").trim();
  if (styleText) {
    textStyle = JSON.parse(styleText);
    if (!textStyle || typeof textStyle !== "object" || Array.isArray(textStyle)) throw new TypeError("Text style must be a JSON object.");
  }
  const request = {
    input_artifact_id: artifactId(raw?.inputArtifactId, "Input media"),
    whisper_size: whisperSize,
    task,
    project,
    track: wholeNumber(raw?.track, "Subtitle track", 0, 200),
    start_offset_seconds: finiteNumber(raw?.startOffset, "Start offset", -86_400, 86_400),
    replace_existing: Boolean(raw?.replaceExisting)
  };
  const language = boundedText(raw?.language, "Language", 32, { optional: true });
  if (language !== null) request.language = language;
  if (textStyle !== null) request.text_style = textStyle;
  if (project.kind === "current") {
    request.expected_change_token = boundedText(raw?.expectedChangeToken, "Current-project change token", 128);
    if (!request.expected_change_token.startsWith("current:")) throw new TypeError("Current-project change token must begin with current:.");
  } else {
    request.expected_revision = wholeNumber(raw?.expectedRevision, "Expected project revision", 1, Number.MAX_SAFE_INTEGER);
  }
  return request;
}

function bindTextInput(field, state, name, { type = "text", min = null, max = null, step = null, placeholder = "" } = {}) {
  const input = element("input", "creator-input");
  input.type = type;
  input.value = state[name];
  if (min !== null) input.min = String(min);
  if (max !== null) input.max = String(max);
  if (step !== null) input.step = String(step);
  if (placeholder) input.placeholder = placeholder;
  input.addEventListener("input", () => { state[name] = input.value; state.preview = null; });
  field.append(input);
  return input;
}

function createAudioComposerRenderer(deps) {
  return function renderAudioComposer() {
    const lifecycle = createLifecycle(deps.reportError);
    const statusLifecycle = createLifecycle(deps.reportError);
    let statusEpoch = 0;
    const state = {
      status: "loading", error: null, capabilities: null, styles: [], styleId: "",
      duration: "30", key: "", tempo: "", seed: "", randomMode: false, family: "", mood: "0.5", energy: "0.5", brightness: "0.5", finishProfile: "balanced",
      bassPresence: "0.62", leadFocus: "0.44", drumPunch: "0.56", padSpace: "0.52", masterGain: "-1",
      preview: null, previewSignature: null, result: null, operationId: null, busy: false,
      operation: null, statusBusy: false, statusError: null
    };

    function request() { return normalizeVMEAudioRequest(state); }
    function invalidate() { state.preview = null; state.previewSignature = null; }
    function run(context, operation, onSuccess = null) {
      if (state.busy) return;
      state.busy = true;
      state.error = null;
      draw();
      lifecycle.run(context, operation, (value) => {
        statusEpoch += 1;
        state.statusBusy = false; state.statusError = null;
        state.busy = false;
        state.result = value;
        if (value.operation?.operation_id === state.operationId) state.operation = value.operation;
        else if (value.artifact) state.operation = null;
        onSuccess?.(value);
        draw();
      }, (error) => {
        statusEpoch += 1;
        state.statusBusy = false;
        state.busy = false;
        state.error = error;
        draw();
      });
    }

    function draw() {
      if (!lifecycle.active()) return;
      const panel = deps.panel();
      panel.replaceChildren();
      const stack = element("div", "creator-workspace-stack");
      stack.append(header("Soundtrack Composer", "Compose music and sound effects, then listen in Media.", [
        { label: `${state.styles.length} styles` },
        { label: "CPU", tone: "ready" }
      ]));
      if (state.status === "loading") { stack.append(loadingPanel("Loading audio recipes…")); panel.append(stack); return; }
      if (state.status === "error") { stack.append(errorPanel(state.error, load, "Audio recipes could not be loaded.")); panel.append(stack); return; }

      const layout = element("div", "creator-editor-layout");
      const form = element("section", "panel creator-form-panel");
      form.append(element("span", "panel-kicker", "COMPOSITION REQUEST"));
      const grid = element("div", "creator-form-grid two");
      const methodField = fieldShell("Choose music");
      const method = element("select", "creator-input"); method.setAttribute("aria-label", "Choose music");
      method.append(new Option("Pick a style", "style"), new Option("Match a mood", "random")); method.value = state.randomMode ? "random" : "style";
      method.addEventListener("change", () => { state.randomMode = method.value === "random"; invalidate(); draw(); }); methodField.append(method); grid.append(methodField);
      const styleField = fieldShell("Style"); styleField.hidden = state.randomMode;
      const style = element("select", "creator-input");
      state.styles.forEach((item) => style.append(new Option(`${item.name} · ${item.kind === "sfx" ? "Sound effect" : "Music"}`, item.style_id)));
      style.value = state.styleId;
      style.addEventListener("change", () => { state.styleId = style.value; invalidate(); draw(); });
      styleField.append(style);
      const durationField = fieldShell("Duration (seconds)", "1–600 seconds.");
      bindTextInput(durationField, state, "duration", { type: "number", min: 1, max: 600, step: 0.1 });
      const keyField = fieldShell("Musical key", "Optional: C, Cm (C minor), F# or Bbm.");
      bindTextInput(keyField, state, "key", { placeholder: "Optional" });
      const tempoField = fieldShell("Tempo (BPM)", "Optional; 20–320 BPM.");
      bindTextInput(tempoField, state, "tempo", { type: "number", min: 20, max: 320, step: 0.1, placeholder: "Recipe default" });
      const seedField = fieldShell("Seed", "Blank uses 0. Keep the seed and settings to repeat a composition.");
      bindTextInput(seedField, state, "seed", { type: "number", min: 0, max: 2 ** 32 - 1, step: 1, placeholder: "0" });
      const roll = button("New seed", "button secondary"); roll.addEventListener("click", () => { state.seed = String(crypto.getRandomValues(new Uint32Array(1))[0]); invalidate(); draw(); }); seedField.append(roll);
      const finishField = fieldShell("Mix preset", "Fine-tune with the controls below.");
      const finish = element("select", "creator-input");
      FINISH_PROFILES.forEach((value) => finish.append(new Option(value.replaceAll("_", " "), value)));
      finish.value = state.finishProfile;
      finish.addEventListener("change", () => { state.finishProfile = finish.value; invalidate(); });
      finishField.append(finish);
      grid.append(styleField, durationField, keyField, tempoField, seedField, finishField);
      if (state.randomMode) {
        const familyField = fieldShell("Family"); const family = element("select", "creator-input"); family.setAttribute("aria-label", "Recipe family");
        family.append(new Option("All families", "")); for (const name of ["electronic", "ambient", "cinematic", "acoustic", "world", "jazz", "classical"]) family.append(new Option(name, name));
        family.value = state.family; family.addEventListener("change", () => { state.family = family.value; invalidate(); }); familyField.append(family); grid.append(familyField);
        for (const [name, help] of [["mood", "0 dark to 1 uplifting"], ["energy", "0 calm to 1 intense"], ["brightness", "0 warm to 1 crisp"]]) {
          const field = fieldShell(name[0].toUpperCase() + name.slice(1), help); bindTextInput(field, state, name, { type: "number", min: 0, max: 1, step: 0.05 }); grid.append(field);
        }
      }
      form.append(grid);

      const selected = state.styles.find((item) => item.style_id === state.styleId);
      if (selected && !state.randomMode) {
        form.append(element("p", "inline-notice", `${selected.description || selected.name} Tempo ${selected.tempo_range[0]}–${selected.tempo_range[1]} BPM.`));
      }
      const finishGrid = element("div", "creator-form-grid two");
      for (const [name, label, minimum, maximum, step] of [
        ["bassPresence", "Bass presence", 0, 1, 0.01], ["leadFocus", "Lead focus", 0, 1, 0.01],
        ["drumPunch", "Drum punch", 0, 1, 0.01], ["padSpace", "Pad space", 0, 1, 0.01],
        ["masterGain", "Master gain (dB)", -6, 3, 0.1]
      ]) {
        const field = fieldShell(label, `${minimum}–${maximum}`);
        bindTextInput(field, state, name, { type: "number", min: minimum, max: maximum, step });
        finishGrid.append(field);
      }
      form.append(element("h3", "creator-subheading", "Mix finishing"), finishGrid);

      const actions = element("div", "creator-actions");
      const preview = button("Check composition", "button secondary");
      const generate = button("Generate audio", "button primary");
      preview.disabled = state.busy;
      generate.disabled = state.busy || !state.preview;
      preview.addEventListener("click", () => {
        try {
          const value = request();
          const signature = JSON.stringify(value);
          run("VME audio preflight", (signal) => deps.client.previewAudio(value, { signal }), (result) => {
            state.preview = result;
            state.previewSignature = signature;
          });
        } catch (error) { state.error = error; draw(); }
      });
      generate.addEventListener("click", () => {
        try {
          const value = request();
          if (JSON.stringify(value) !== state.previewSignature) throw new TypeError("The composition changed. Check it again before generation.");
          const id = deps.makeIdentity("vme-audio-operation");
          state.operationId = id;
          statusEpoch += 1;
          state.operation = null; state.result = null;
          run("VME audio generation", (signal) => deps.client.audioAction({
            action: "generate", request: value, operation_id: id,
            idempotency_key: deps.makeIdentity("vme-audio-idempotency")
          }, { signal }), () => deps.notify("VME audio artifact generated."));
        } catch (error) { state.error = error; draw(); }
      });
      actions.append(preview, generate);
      form.append(actions);

      const inspector = resultInspector(state, state.busy ? "Working…" : "Choose a style, then check the composition.");
      if (state.preview?.plan?.selection) {
        const plan = state.preview.plan, choice = state.styles.find(item => item.style_id === plan.style_id);
        inspector.prepend(element("p", "inline-notice", `Selected: ${choice?.name || plan.style_id}. Seed ${plan.selection.master_seed}; render seed ${plan.seed}. Matched: ${plan.selection.matched_tags.join(", ") || "nearest available style"}.`));
      }
      if (state.busy) inspector.setAttribute("aria-busy", "true");
      if (state.statusError) inspector.append(element("p", "inline-error", state.statusError.message));
      const artifact = state.result?.artifact ?? state.operation?.result?.artifact;
      if (artifact?.artifact_id && typeof deps.navigate === "function") {
        const open = button("Open audio", "button primary");
        open.addEventListener("click", () => deps.navigate("media", "player", { artifactId: artifact.artifact_id }));
        inspector.append(open);
      }
      if (state.operationId) {
        const operationActions = element("div", "creator-actions");
        const status = button(state.statusBusy ? "Checking…" : "Refresh status", "button secondary");
        const recover = button("Recover", "button secondary");
        status.disabled = state.statusBusy;
        recover.disabled = state.busy || state.operation?.state !== "indeterminate";
        status.addEventListener("click", () => {
          if (state.statusBusy) return;
          const id = state.operationId, epoch = ++statusEpoch;
          state.statusBusy = true; state.statusError = null; draw();
          statusLifecycle.run("VME audio status", (signal) => deps.client.audioAction({ action: "operation", operation_id: id }, { signal }), (value) => {
            if (epoch !== statusEpoch || state.operationId !== id) return;
            state.statusBusy = false; state.operation = value?.operation ?? value;
            if (!state.busy) state.result = value;
            draw();
          }, (error) => {
            if (epoch !== statusEpoch || state.operationId !== id) return;
            state.statusBusy = false; state.statusError = error; draw();
          });
        });
        recover.addEventListener("click", () => run("VME audio recovery", (signal) => deps.client.audioAction({ action: "recover", operation_id: state.operationId }, { signal })));
        operationActions.append(status, recover);
        inspector.append(operationActions);
      }
      inspector.append(element("p", "inline-notice", "Generated audio is saved in Media."));
      layout.append(form, inspector);
      stack.append(layout);
      panel.append(stack);
    }

    function load() {
      state.status = "loading";
      state.error = null;
      draw();
      lifecycle.run("VME audio catalog", async (signal) => {
        // The first catalog read initializes the transferred recipe registry.
        // Keep that cold start singular; later reads use Python's loaded module.
        const capabilities = await deps.client.audioCapabilities({ signal });
        const styles = await deps.client.audioStyles({ signal });
        return [capabilities, styles];
      }, ([capabilities, styles]) => {
        state.capabilities = capabilities;
        state.styles = styles.styles;
        state.styleId = state.styles.some((item) => item.style_id === state.styleId) ? state.styleId : (state.styles[0]?.style_id || "");
        state.status = "ready";
        draw();
      }, (error) => { state.status = "error"; state.error = error; draw(); });
    }

    load();
    return {
      dispose: () => { lifecycle.dispose(); statusLifecycle.dispose(); },
      suspend: () => { statusEpoch += 1; state.statusBusy = false; state.busy = false; lifecycle.suspend(); statusLifecycle.suspend(); },
      resume: () => { lifecycle.resume(); statusLifecycle.resume(); load(); }, onProductState: null
    };
  };
}

function createBeatRenderer(deps) {
  return function renderBeatAnalysis() {
    const lifecycle = createLifecycle(deps.reportError);
    const state = {
      lookupOperationId: "", lookupOpen: false,
      status: "loading", error: null, capabilities: null,
      sourceArtifactId: deps.selectedArtifactId?.() || "", frequencyFocus: "full",
      sensitivity: "0.65", minInterval: "0.18", maxBeats: "20000", maxDuration: "1800",
      preview: null, previewSignature: null, result: null, operation: null, operationId: null, generation: null, busy: false
    };
    function request() { return normalizeVMEBeatRequest(state); }
    function run(context, operation, onSuccess = null) {
      if (state.busy) return;
      state.busy = true; state.error = null; draw();
      lifecycle.run(context, operation, (value) => {
        state.busy = false; state.result = value; onSuccess?.(value);
        if (value.operation?.operation_id === state.operationId) {
          state.operation = value.operation;
          state.generation = value.operation.generation ?? null;
        }
        draw();
      }, (error) => { state.busy = false; state.error = error; draw(); });
    }
    function draw() {
      if (!lifecycle.active()) return;
      const panel = deps.panel(); panel.replaceChildren();
      const stack = element("div", "creator-workspace-stack");
      stack.append(header("Beat Analysis", "Find beats and tempo for video edits.", [
        { label: state.capabilities?.available ? "Available" : "Blocked", tone: state.capabilities?.available ? "ready" : "warning" },
        { label: "CPU" }
      ]));
      if (state.status === "loading") { stack.append(loadingPanel("Loading beat analysis…")); panel.append(stack); return; }
      if (state.status === "error") { stack.append(errorPanel(state.error, load, "Beat analysis could not be loaded.")); panel.append(stack); return; }
      if (!state.capabilities.available) stack.append(element("p", "inline-error", `Unavailable: ${(state.capabilities.blockers || []).join(", ") || "capability blocker"}`));

      const lookup = element("details", "panel creator-form-panel");
      lookup.open = state.lookupOpen;
      lookup.addEventListener("toggle", () => {
        if (lookup.isConnected) state.lookupOpen = lookup.open;
      });
      lookup.append(element("summary", "", "Open saved analysis"));
      const lookupField = fieldShell("Analysis ID", "Enter the operation ID of a saved beat analysis.");
      bindTextInput(lookupField, state, "lookupOperationId", { placeholder: "vme-beat-operation-..." });
      const lookupActions = element("div", "creator-actions");
      const openAnalysis = button("Open analysis", "button secondary");
      openAnalysis.disabled = state.busy;
      openAnalysis.addEventListener("click", () => {
        if (state.busy) return;
        try {
          const id = state.lookupOperationId.trim();
          if (!OPERATION_ID.test(id)) throw new TypeError("Enter a valid analysis ID.");
          run("VME beat saved analysis", (signal) => deps.client.beatAction({ action: "operation", operation_id: id }, { signal }), (result) => {
            state.operationId = result.operation.operation_id;
            state.generation = result.operation?.generation ?? null;
          });
        } catch (error) { state.error = error; draw(); }
      });
      lookupActions.append(openAnalysis);
      lookup.append(lookupField, lookupActions);
      stack.append(lookup);

      const layout = element("div", "creator-editor-layout");
      const form = element("section", "panel creator-form-panel");
      form.append(element("span", "panel-kicker", "ANALYSIS REQUEST"));
      const grid = element("div", "creator-form-grid two");
      const sourceField = fieldShell("Audio source", "Select audio in Media or paste its ID.");
      bindTextInput(sourceField, state, "sourceArtifactId", { placeholder: "sha256:…" });
      const focusField = fieldShell("Frequency focus", "Analyze the full spectrum or emphasize a fixed band.");
      const focus = element("select", "creator-input");
      for (const value of ["full", "low", "mid", "high"]) focus.append(new Option(value, value));
      focus.value = state.frequencyFocus;
      focus.addEventListener("change", () => { state.frequencyFocus = focus.value; state.preview = null; });
      focusField.append(focus);
      const sensitivityField = fieldShell("Sensitivity", "0–1 onset sensitivity.");
      bindTextInput(sensitivityField, state, "sensitivity", { type: "number", min: 0, max: 1, step: 0.01 });
      const intervalField = fieldShell("Beat spacing (s)", "0.05–2 seconds between beats.");
      bindTextInput(intervalField, state, "minInterval", { type: "number", min: 0.05, max: 2, step: 0.01 });
      const beatsField = fieldShell("Maximum beats", "1–20,000 bounded results.");
      bindTextInput(beatsField, state, "maxBeats", { type: "number", min: 1, max: 20000, step: 1 });
      const durationField = fieldShell("Duration limit (s)", "0.1–1,800 seconds.");
      bindTextInput(durationField, state, "maxDuration", { type: "number", min: 0.1, max: 1800, step: 0.1 });
      grid.append(sourceField, focusField, sensitivityField, intervalField, beatsField, durationField);
      form.append(grid);
      const actions = element("div", "creator-actions");
      const preview = button("Check analysis", "button secondary");
      const analyze = button("Analyze beats", "button primary");
      preview.disabled = state.busy || !state.capabilities.available;
      analyze.disabled = state.busy || !state.preview || !state.capabilities.available;
      preview.addEventListener("click", () => {
        try {
          const value = request(); const signature = JSON.stringify(value);
          run("VME beat preflight", (signal) => deps.client.previewBeats({ ...value, signal }), (result) => {
            state.preview = result; state.previewSignature = signature;
          });
        } catch (error) { state.error = error; draw(); }
      });
      analyze.addEventListener("click", () => {
        try {
          const value = request();
          if (JSON.stringify(value) !== state.previewSignature) throw new TypeError("The analysis request changed. Check it again before execution.");
          const id = deps.makeIdentity("vme-beat-operation"); state.operationId = id;
          state.operation = null; state.result = null; state.generation = null;
          run("VME beat analysis", (signal) => deps.client.beatAction({
            action: "analyze", source_artifact_id: value.sourceArtifactId, settings: value.settings,
            max_duration_seconds: value.maxDurationSeconds, operation_id: id,
            idempotency_key: deps.makeIdentity("vme-beat-idempotency")
          }, { signal }), (result) => {
            state.generation = result.operation?.generation ?? null;
            const status = result.operation?.state;
            deps.notify(status === "completed" ? "Beat analysis complete." :
              status === "failed" ? "Beat analysis failed. See the result for details." :
                status === "cancelled" ? "Beat analysis cancelled." : "Beat analysis submitted.");
          });
        } catch (error) { state.error = error; draw(); }
      });
      actions.append(preview, analyze); form.append(actions);

      const inspector = resultInspector(state, "Choose an audio file and review the analysis settings before running.");
      if (state.operationId) {
        const operationActions = element("div", "creator-actions");
        for (const [label, className, context, operation] of [
          ["Status", "button secondary", "VME beat status", (signal) => deps.client.beatAction({ action: "operation", operation_id: state.operationId }, { signal })],
          ["Events", "button secondary", "VME beat events", (signal) => deps.client.beatEvents(state.operationId, { afterCursor: 0, limit: 200, generation: state.generation, signal })],
          ["Recover", "button secondary", "VME beat recovery", (signal) => deps.client.beatAction({ action: "recover", operation_id: state.operationId }, { signal })],
          ["Cancel", "button danger", "VME beat cancellation", (signal) => deps.client.beatAction({ action: "cancel", operation_id: state.operationId }, { signal })]
        ]) {
          const known = state.operation?.operation_id === state.operationId ? state.operation : null;
          const terminal = ["completed", "failed", "cancelled"].includes(known?.state);
          const control = button(label, className);
          control.disabled = state.busy || (label === "Cancel" && (!known || terminal)) ||
            (label === "Recover" && known?.state !== "indeterminate");
          control.addEventListener("click", () => run(context, operation)); operationActions.append(control);
        }
        inspector.append(operationActions);
      }
      inspector.append(element("p", "inline-notice", "Check settings, analyze, results are kept in Media."));
      layout.append(form, inspector); stack.append(layout); panel.append(stack);
    }
    function load() {
      state.status = "loading"; state.error = null; draw();
      lifecycle.run("VME beat capabilities", (signal) => deps.client.beatCapabilities({ signal }), (value) => {
        state.capabilities = value; state.status = "ready"; draw();
      }, (error) => { state.status = "error"; state.error = error; draw(); });
    }
    load();
    return { dispose: () => lifecycle.dispose(), suspend: () => { state.busy = false; lifecycle.suspend(); }, resume: () => { lifecycle.resume(); load(); }, onProductState: null };
  };
}

function createTranscriptionRenderer(deps) {
  return function renderProjectTranscription() {
    const lifecycle = createLifecycle(deps.reportError);
    const state = {
      error: null, result: null, busy: false, inputArtifactId: deps.selectedArtifactId?.() || "",
      whisperSize: "base", language: "", task: "transcribe", projectKind: "current", projectName: "",
      expectedChangeToken: "", expectedRevision: "1", track: "2", startOffset: "0",
      replaceExisting: false, textStyleText: "{}"
    };
    function run() {
      if (state.busy) return;
      try {
        const value = normalizeVMETranscriptionRequest(state);
        state.busy = true; state.error = null; draw();
        lifecycle.run("VME transcription to subtitles", (signal) => deps.client.transcriptionAction({
          action: "transcribe_to_subtitles", ...value,
          operation_id: deps.makeIdentity("vme-transcription-operation"),
          idempotency_key: deps.makeIdentity("vme-transcription-idempotency")
        }, { signal }), (result) => {
          state.busy = false; state.result = result; deps.notify("Transcription was committed to the project timeline."); draw();
        }, (error) => { state.busy = false; state.error = error; draw(); });
      } catch (error) { state.error = error; draw(); }
    }
    function draw() {
      if (!lifecycle.active()) return;
      const panel = deps.panel(); panel.replaceChildren();
      const stack = element("div", "creator-workspace-stack");
      stack.append(header("Transcribe into Project", "Transcribe the audio and add subtitles to the current video project. Agent Rocko checks for concurrent edits before saving.", [
        { label: "Shared transcription" }, { label: "Revision checked", tone: "ready" }, { label: "Artifact-native" }
      ]));
      const layout = element("div", "creator-editor-layout");
      const form = element("section", "panel creator-form-panel");
      form.append(element("span", "panel-kicker", "SUBTITLE COMPOSITION"));
      const grid = element("div", "creator-form-grid two");
      const source = fieldShell("Input media artifact", "Exact audio or video sha256 identity.");
      bindTextInput(source, state, "inputArtifactId", { placeholder: "sha256:…" });
      const sizeField = fieldShell("Whisper size", "Uses the optional shared transcription component.");
      const size = element("select", "creator-input");
      for (const value of ASR_SIZES) size.append(new Option(value, value));
      size.value = state.whisperSize; size.addEventListener("change", () => {
        state.whisperSize = size.value;
        restrictASRTaskOptions(task, size.value); state.task = task.value;
      }); sizeField.append(size);
      const taskField = fieldShell("Task", "Keep source language or translate speech to English.");
      const task = element("select", "creator-input"); task.append(new Option("Transcribe", "transcribe"), new Option("Translate", "translate"));
      task.value = state.task; restrictASRTaskOptions(task, state.whisperSize);
      task.addEventListener("change", () => { state.task = task.value; }); taskField.append(task);
      const language = fieldShell("Language hint", "Optional language code or name.");
      bindTextInput(language, state, "language", { placeholder: "Automatic detection" });
      const kindField = fieldShell("Project", "Current uses a change token; named uses a revision.");
      const kind = element("select", "creator-input"); kind.append(new Option("Current project", "current"), new Option("Named project", "named"));
      kind.value = state.projectKind; kind.addEventListener("change", () => { state.projectKind = kind.value; draw(); }); kindField.append(kind);
      grid.append(source, sizeField, taskField, language, kindField);
      if (state.projectKind === "current") {
        const token = fieldShell("Expected change token", "Use the project version token shown in Projects (starts with current:).");
        bindTextInput(token, state, "expectedChangeToken", { placeholder: "current:…" }); grid.append(token);
      } else {
        const name = fieldShell("Project name", "Exact portable named-project identity."); bindTextInput(name, state, "projectName");
        const revision = fieldShell("Expected revision", "Optimistic concurrency revision, at least 1.");
        bindTextInput(revision, state, "expectedRevision", { type: "number", min: 1, step: 1 }); grid.append(name, revision);
      }
      const track = fieldShell("Subtitle track", "Timeline text-track number, 0–200.");
      bindTextInput(track, state, "track", { type: "number", min: 0, max: 200, step: 1 });
      const offset = fieldShell("Start offset (seconds)", "May be negative or positive within one day.");
      bindTextInput(offset, state, "startOffset", { type: "number", min: -86400, max: 86400, step: 0.01 });
      const replace = fieldShell("Existing subtitles", "Replacement affects the selected subtitle track only.");
      const replaceSelect = element("select", "creator-input"); replaceSelect.append(new Option("Keep existing clips", "false"), new Option("Replace existing clips", "true"));
      replaceSelect.value = String(state.replaceExisting); replaceSelect.addEventListener("change", () => { state.replaceExisting = replaceSelect.value === "true"; }); replace.append(replaceSelect);
      grid.append(track, offset, replace); form.append(grid);
      const styleField = fieldShell("Text style JSON", "Optional video text-style settings (JSON). Use {} to keep the project defaults.");
      const style = element("textarea", "creator-input creator-code-editor compact"); style.rows = 7; style.spellcheck = false; style.value = state.textStyleText;
      style.addEventListener("input", () => { state.textStyleText = style.value; }); styleField.append(style); form.append(styleField);
      const actions = element("div", "creator-actions"); const submit = button(state.busy ? "Transcribing…" : "Transcribe and add subtitles", "button primary");
      submit.disabled = state.busy; submit.addEventListener("click", run); actions.append(submit); form.append(actions);
      const inspector = resultInspector(state, "Choose the audio file and current project version. Transcription and subtitle insertion are saved together, so concurrent edits cannot be overwritten.");
      inspector.append(element("p", "inline-notice", "No path is accepted. The result preserves the shared transcription operation, subtitle timing, timeline command, and composition receipt."));
      layout.append(form, inspector); stack.append(layout); panel.append(stack);
    }
    draw();
    return { dispose: () => lifecycle.dispose(), suspend: () => { state.busy = false; lifecycle.suspend(); }, resume: () => { lifecycle.resume(); draw(); }, onProductState: null };
  };
}

export function createVMECreatorWorkspaceRenderers(dependencies) {
  const required = ["panel", "client", "makeIdentity", "notify", "reportError"];
  for (const name of required) {
    if (dependencies?.[name] === null || dependencies?.[name] === undefined) throw new TypeError(`VME creator dependency ${name} is required`);
  }
  return Object.freeze({
    composer: createAudioComposerRenderer(dependencies),
    beats: createBeatRenderer(dependencies),
    transcription: createTranscriptionRenderer(dependencies)
  });
}
