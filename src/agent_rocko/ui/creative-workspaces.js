"use strict";
import {errorState,loadingState} from "./ui-states.js";
import {createMediaPicker} from "./media-picker.js";

import { normalizeComfyLaunchConfiguration } from "./comfy-client.js";
import { renderComfyPlacement } from "./comfy-placement.js";
import { createComfyPreviewPanel } from "./comfy-preview-panel.js";
import { createComfyExtensionsPanel } from "./comfy-extensions-panel.js";
import { createComfyModelSearch } from "./comfy-model-search.js";
import { applyRequirementBinding, renderComfyRequirements } from "./comfy-requirements-panel.js";
import { createVMECreatorWorkspaceRenderers } from "./vme-creator-workspaces.js";
import { ttsFieldContract } from "./tts-client.js";
import { ASR_CHOICES } from "./asr-choices.js";
import { speechFieldCopy, speechFieldState, speechUsesLanguage, labelCreatorFields, OMNI_MODE_LABELS, omniFieldLabel, omniOptionLabel, omniFieldEnabled, guidanceInterval } from "./creator-field-copy.js";
import { readSetupHardware } from "./setup-hardware.js";
import { createSpeechWorkerPanel } from "./tts-worker-panel.js";
import { MAX_VOICE_BATCH, voiceFiles, uploadVoiceFile, runVoiceBatch, createVoiceAudition } from "./tts-voice-batch.js";

const VISUAL_MODALITIES = new Set(["image", "video"]);
const AUDIO_MODALITIES = new Set(["audio", "music", "speech"]);
const EMPTY_WORKFLOW = Object.freeze({
  "1": { class_type: "SaveImage", inputs: {} }
});
const OMNI_DEVICE_ID = /^(?:cuda:[0-9]{1,2}|(?:GPU|MIG)-[A-Za-z0-9._:-]{4,120}|cpu)$/;
const OMNI_OPTION_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/;
const OMNI_GENERATE_CAPABILITY_ID = "omni.generate";
const RECENT_SPEECH_OPERATION_KEY = "agent-rocko.speech.last-operation.v1";
const RECENT_TRANSCRIPTION_KEY = "agent-rocko.speech.last-transcription.v1";
const SPEECH_OPERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$/;
const SPEECH_TERMINAL_STATUSES = new Set(["completed", "failed", "error", "interrupted", "cancelled"]);
const OMNI_DISABLED_DISCOVERY_REASON = "Omni generation runtimes are disabled";
const OMNI_INSTALLED_DISCOVERY_REASON = "MiniMax Music 3 content is installed but not loaded";
const OMNI_NO_WORKER_DISCOVERY_REASON = "No Omni generation worker is loaded";
const OMNI_IDLE_DISCOVERY_REASON =
  "No generation worker is loaded. Schemas, saved operations and retained-result recovery remain available.";
const OMNI_LOADED_DISCOVERY_REASON = "MiniMax Music 3 is loaded behind the AR operation and artifact boundary";
const OMNI_GENERIC_LOADED_DISCOVERY_REASON =
  "Transferred generic Omni workers accept typed artifact-mediated requests, but representative weighted qualification remains pending";
const TTS_MANAGE_CAPABILITY_ID = "tts.manage";
const TTS_DISABLED_DISCOVERY_REASON =
  "The versioned synthesis contract catalog is locally ready; runtime-backed management actions validate the private TTS gateway separately when invoked";
const TTS_STYLE_CUES = Object.freeze({
  bark: Object.freeze([
    ["Laugh", "[laughs] "], ["Sigh", "[sighs] "], ["Gasp", "[gasps] "],
    ["Clear throat", "[clears throat] "], ["Music", "[music] "]
  ]),
  dia: Object.freeze([
    ["Laugh", "(laughs) "], ["Sigh", "(sighs) "], ["Clear throat", "(clears throat) "],
    ["Cough", "(coughs) "], ["Gasp", "(gasps) "]
  ]),
  fish: Object.freeze([
    ["Excited", "(excited) "], ["Sad", "(sad) "], ["Angry", "(angry) "],
    ["Whispering", "(whispering) "], ["Shouting", "(shouting) "],
    ["Laughing", "(laughing) "], ["Sighing", "(sighing) "]
  ]),
  voxcpm2: Object.freeze([
    ["Warm calm woman", "(young woman, warm and calm) "],
    ["Deep steady man", "(mature man, deep and steady) "],
    ["Soft intimate", "(soft intimate voice, gentle) "],
    ["Bright energetic", "(young energetic speaker, bright and excited) "]
  ]),
  orpheus: Object.freeze([
    ["Laugh", "<laugh> "], ["Sigh", "<sigh> "], ["Chuckle", "<chuckle> "],
    ["Cough", "<cough> "], ["Sniffle", "<sniffle> "], ["Groan", "<groan> "],
    ["Yawn", "<yawn> "], ["Gasp", "<gasp> "]
  ]),
  chatterbox_turbo: Object.freeze([
    ["Laugh", "[laugh] "], ["Chuckle", "[chuckle] "], ["Sigh", "[sigh] "],
    ["Cough", "[cough] "], ["Gasp", "[gasp] "], ["Clear throat", "[clear throat] "],
    ["Whispering", "[whispering] "]
  ]),
  drama3: Object.freeze([
    ["Speaker 1", "<|speaker:0|> "], ["Speaker 2", "<|speaker:1|> "],
    ["Laugh", "[笑] "], ["Sigh", "[叹气] "]
  ]),
  breeze: Object.freeze([
    ["Laugh", "(laugh) "], ["Sigh", "(sigh) "], ["Cough", "(cough) "],
    ["Clear throat", "(clears throat) "]
  ])
});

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

function codeValue(value) {
  const serialized = JSON.stringify(value, null, 2);
  return serialized.length > 32_768 ? `${serialized.slice(0, 32_768)}\n… bounded display` : serialized;
}

function speechManageCapability(value) {
  if (!value || typeof value !== "object" || Array.isArray(value) || !Array.isArray(value.capabilities)) {
    throw new TypeError("Speech capability discovery is invalid.");
  }
  const capability = value.capabilities.find((item) => item?.capability_id === TTS_MANAGE_CAPABILITY_ID);
  if (!capability || typeof capability.authorized !== "boolean" || !capability.status ||
      typeof capability.status !== "object" || Array.isArray(capability.status)) {
    throw new TypeError("The tts.manage discovery entry is unavailable or invalid.");
  }
  const status = capability.status;
  if (!["available", "degraded", "unavailable"].includes(status.availability) ||
      typeof status.lifecycle_state !== "string" || typeof status.accepts_requests !== "boolean" ||
      (status.reason !== null && typeof status.reason !== "string")) {
    throw new TypeError("The tts.manage discovery status is invalid.");
  }
  return capability;
}

export function speechManageAvailability(value, runtimeControl = null) {
  const capability = speechManageCapability(value);
  const status = capability.status;
  if (capability.authorized === true && status.availability === "degraded" &&
      status.lifecycle_state === "stopped" && status.accepts_requests === true &&
      runtimeControl?.managed_start_on_load === true && runtimeControl?.state === "stopped") {
    return Object.freeze({
      available: false,
      state: "idle",
      reason: "Speech is idle. Load an installed model to start the speech service.",
      discoveryReason: status.reason
    });
  }
  const disabled = capability.authorized === true && status.availability === "degraded" &&
    status.lifecycle_state === "stopped" && status.accepts_requests === true &&
    status.reason === TTS_DISABLED_DISCOVERY_REASON;
  if (disabled) {
    return Object.freeze({
      available: false,
      state: "disabled",
      reason: "The private TTS runtime is disabled for this Agent Rocko session.",
      discoveryReason: status.reason
    });
  }
  if (capability.authorized === true && status.accepts_requests === true &&
      status.availability !== "unavailable" && status.lifecycle_state !== "stopped") {
    return Object.freeze({
      available: true,
      state: status.lifecycle_state,
      reason: status.reason,
      discoveryReason: status.reason
    });
  }
  throw new Error(status.reason || "The tts.manage capability does not accept requests.");
}

export async function loadSpeechWorkspaceData(apiClient, ttsClient, signal = null) {
  const discovery = await apiClient.discover({
    includeUnavailable: true,
    signal
  });
  const capability = speechManageCapability(discovery);
  const status = capability.status;
  if (capability.authorized === true && status.availability === "degraded" &&
      status.lifecycle_state === "stopped" && status.accepts_requests === true) {
    const catalogEnvelope = await ttsClient.readCatalog({ signal });
    return Object.freeze({
      availability: speechManageAvailability(discovery, catalogEnvelope?.runtime_control),
      catalogEnvelope,
      voices: null,
      jobs: null,
      projects: null
    });
  }
  const availability = speechManageAvailability(discovery);
  const [catalogEnvelope, voices, jobs, projects] = await Promise.all([
    ttsClient.readCatalog({ signal }),
    ttsClient.readVoices({ signal }),
    ttsClient.readJobs({ limit: 50, offset: 0, signal }),
    ttsClient.readProjects({ signal })
  ]);
  return Object.freeze({ availability, catalogEnvelope, voices, jobs, projects });
}

export function speechFailureMessage(reason) {
  if (typeof reason !== "string") return "Speech could not complete. Open the operation details.";
  if (/insufficient_resources|host_pressure_[a-z_]+/.test(reason)) {
    return "This speech model cannot fit alongside the work already loaded. Open Models & engine, review the idle workers under Workers & diagnostics, and stop the ones you no longer need before loading again. Busy workers must finish or be cancelled first.";
  }
  return reason;
}

export function speechCaptionReviewNotice(operation) {
  const srt = operation?.srt;
  if (typeof srt?.error === "string" && srt.error) {
    return "Audio completed, but captions could not be generated. Open the operation details for the error.";
  }
  const alignment = srt?.alignment;
  if (alignment?.timing_available === false) return "Captions need review: no speech timing was available.";
  const similarity = alignment?.similarity;
  if (alignment?.mode === "source_guided" && Number.isFinite(similarity) && similarity >= 0 && similarity < 0.8) {
    return `Captions need review: the speech check reported a ${Math.round(similarity * 100)}% script match. Review the audio and timing; a larger transcription model may help.`;
  }
  return null;
}

export function speechImportedArtifactPresentation(result) {
  const artifact = result?.artifact ?? result?.transcript_artifact;
  if (typeof artifact?.artifact_id !== "string" || typeof artifact.media_type !== "string") return null;
  if (artifact.media_type.startsWith("audio/")) return { heading: "Audio ready in Media", button: "Open audio" };
  const kind = result.artifact_kind ?? artifact.metadata?.artifact_kind;
  if (kind === "captions") return { heading: "Captions ready in Media", button: "Open captions" };
  if (kind === "timing") return { heading: "Timing file ready in Media", button: "Open timing file" };
  if (result.transcription) return { heading: "Transcript ready in Media", button: "Open transcript" };
  return { heading: "File ready in Media", button: "Open file" };
}

export function speechModelStatus(statusEnvelope, model, device = "", precision = null, placement = null, displayName = null) {
  const name = displayName || readableName(model);
  const selected = statusEnvelope?.upstream?.models?.[model];
  const matches = entry => (!device || entry.device === device) &&
    (precision === null || (entry.precision ?? "auto") === precision) &&
    (placement === null || (Object.keys(entry.placement ?? {}).length === Object.keys(placement).length &&
      Object.entries(placement).every(([part, target]) => entry.placement?.[part] === target)));
  const workers = (selected?.workers ?? []).filter(matches);
  const loads = (selected?.loads ?? []).filter(matches);
  const ready = workers.some((worker) => ["ready", "busy"].includes(worker.status)) ||
    (!device && precision === null && placement === null && selected?.loaded === true);
  if (ready) return `${name} is ready.`;
  if (loads.some((entry) => entry.status === "loading")) return `${name} is loading. Refresh status to check progress.`;
  const failure = loads.find((entry) => entry.status === "error");
  if (failure) return `${name} failed to load: ${failure.error || "No error details were reported."}`;
  if (loads.some((entry) => entry.status === "cancelled")) return `${name} load was cancelled.`;
  return `${name} is not loaded${device ? ` on ${device}` : ""}.`;
}

export function omniGenerationAvailability(value) {
  if (!value || typeof value !== "object" || Array.isArray(value) || !Array.isArray(value.capabilities)) {
    throw new TypeError("Omni capability discovery is invalid.");
  }
  const capability = value.capabilities.find((item) => item?.capability_id === OMNI_GENERATE_CAPABILITY_ID);
  if (!capability || typeof capability.authorized !== "boolean" || !capability.status ||
      typeof capability.status !== "object" || Array.isArray(capability.status)) {
    throw new TypeError("The omni.generate discovery entry is unavailable or invalid.");
  }
  const status = capability.status;
  if (!["available", "degraded", "unavailable"].includes(status.availability) ||
      typeof status.lifecycle_state !== "string" || typeof status.accepts_requests !== "boolean" ||
      (status.reason !== null && typeof status.reason !== "string")) {
    throw new TypeError("The omni.generate discovery status is invalid.");
  }
  const disabled = capability.authorized === true && status.availability === "degraded" &&
    status.lifecycle_state === "not_installed" && status.accepts_requests === false &&
    status.reason === OMNI_DISABLED_DISCOVERY_REASON;
  if (disabled) {
    return Object.freeze({
      available: false,
      state: "disabled",
      reason: "Omni generation runtimes are disabled for this Agent Rocko session.",
      discoveryReason: status.reason
    });
  }
  const remediable = capability.authorized === true && (
    (status.availability === "available" && status.lifecycle_state === "loaded" &&
      status.accepts_requests === true && status.reason === OMNI_LOADED_DISCOVERY_REASON) ||
    (status.availability === "degraded" && status.lifecycle_state === "loaded" &&
      status.accepts_requests === true && status.reason === OMNI_GENERIC_LOADED_DISCOVERY_REASON) ||
    (status.availability === "degraded" && status.lifecycle_state === "installed" &&
      status.accepts_requests === false && status.reason === OMNI_INSTALLED_DISCOVERY_REASON) ||
    (status.availability === "degraded" && ["ready", "not_installed"].includes(status.lifecycle_state) &&
      status.accepts_requests === false && status.reason === OMNI_NO_WORKER_DISCOVERY_REASON)
    || (status.availability === "degraded" && ["ready", "installed", "not_installed"].includes(status.lifecycle_state) &&
      status.accepts_requests === true)
  );
  if (remediable) {
    return Object.freeze({
      available: true,
      state: status.lifecycle_state,
      reason: status.reason,
      discoveryReason: status.reason
    });
  }
  throw new Error(status.reason || "The omni.generate capability does not accept requests.");
}

export async function loadOmniWorkspaceData(apiClient, omniClient, signal = null) {
  const availability = omniGenerationAvailability(await apiClient.discover({
    includeUnavailable: true,
    signal
  }));
  if (!availability.available) {
    return Object.freeze({ availability, catalog: null });
  }
  const catalog = await omniClient.catalog({ signal });
  return Object.freeze({ availability, catalog });
}

function readableName(value) {
  const labels={auto:"Automatic",cpu:"CPU only",normal:"Balanced",highvram:"Keep models on GPU",lowvram:"Low VRAM (more offload)",novram:"Minimum VRAM (heavy offload)",
    fp16:"FP16 (16-bit)",bf16:"BF16 (16-bit)",fp32:"FP32 (32-bit)",float16:"FP16 (16-bit)",bfloat16:"BF16 (16-bit)",float32:"FP32 (32-bit)",
    latent2rgb:"Fast latent preview",taesd:"TAESD decoder preview"};
  if (labels[value]) return labels[value];
  return String(value)
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function statusChip(label, tone = "") {
  const chip = element("span", `status-chip${tone ? ` ${tone}` : ""}`, label);
  if (["Working", "Loading", "Connecting"].includes(label)) chip.setAttribute("aria-busy", "true");
  return chip;
}

let creatorFieldIdentity = 0;
function fieldShell(label, description = "", tag = "label") {
  const shell = element(tag, "creator-field");
  const caption = element("span", "creator-field-label", label);caption.id = `creator-label-${++creatorFieldIdentity}`;shell.append(caption);
  if (description) {const help = element("small", "creator-field-help", description);help.id = `creator-help-${creatorFieldIdentity}`;shell.append(help);}
  return shell;
}

function header(title, description, chips = []) {
  const result = element("header", "creator-workspace-header");
  const copy = element("div", "creator-workspace-heading");
  copy.append(element("h2", "", title), element("p", "", description));
  const chipRow = element("div", "creator-chip-row");
  chips.forEach((chip) => chipRow.append(statusChip(chip.label, chip.tone)));
  result.append(copy, chipRow);
  return result;
}

function readRecentSpeechOperation(storage) {
  try {
    const value = JSON.parse(storage?.getItem(RECENT_SPEECH_OPERATION_KEY) ?? "null");
    if (value?.schema_version !== 1 || typeof value.operation_id !== "string" ||
        !SPEECH_OPERATION_ID.test(value.operation_id) ||
        (value.status !== null && !SPEECH_TERMINAL_STATUSES.has(value.status))) return null;
    return { operationId: value.operation_id, status: value.status };
  } catch {
    return null;
  }
}

function readRecentTranscription(storage) {
  try {
    const raw = storage?.getItem(RECENT_TRANSCRIPTION_KEY);
    if (!raw || raw.length > 1024) return null;
    const value = JSON.parse(raw);
    return value?.schema_version === 1 && typeof value.operation_id === "string" &&
      typeof value.input_artifact_id === "string" && SPEECH_OPERATION_ID.test(value.operation_id) &&
      /^sha256:[0-9a-f]{64}$/.test(value.input_artifact_id || "") ? value : null;
  } catch { return null; }
}

function rememberTranscription(storage, operation, artifact) {
  if (!SPEECH_OPERATION_ID.test(operation) || !/^sha256:[0-9a-f]{64}$/.test(artifact)) return;
  try { storage?.setItem(RECENT_TRANSCRIPTION_KEY, JSON.stringify({
    schema_version: 1, operation_id: operation, input_artifact_id: artifact
  })); } catch { /* Live controls still work when browser storage is disabled. */ }
}

function rememberSpeechOperation(storage, operationId, status = null) {
  if (!SPEECH_OPERATION_ID.test(operationId) ||
      (status !== null && !SPEECH_TERMINAL_STATUSES.has(status))) return;
  try {
    storage?.setItem(RECENT_SPEECH_OPERATION_KEY, JSON.stringify({
      schema_version: 1, operation_id: operationId, status
    }));
  } catch {
    // Browser storage can be disabled; live operation controls still work.
  }
}

function errorPanel(message, retry = null, fallback="Creative tools could not be loaded.") {
  return errorState(message,{element,className:"creator-error-panel",fallback,onRetry:retry});
}

function loadingPanel(message) {
  return loadingState(message,{element,className:"creator-loading-panel"});
}

function resultPanel(label, value) {
  const panel = element("section", "panel creator-result-panel");
  panel.append(element("span", "panel-kicker", label));
  const pre = element("pre", "creator-json");
  pre.textContent = codeValue(value);
  panel.append(pre);
  return panel;
}

function localTabs(items, selected, onSelect) {
  const tabs = element("div", "creator-local-tabs");
  tabs.setAttribute("role", "tablist");
  const buttons = [];
  items.forEach(({ id, label }, index) => {
    const control = button(label, "creator-local-tab");
    control.setAttribute("role", "tab");
    control.setAttribute("aria-selected", String(selected === id));
    control.tabIndex = selected === id ? 0 : -1;
    control.addEventListener("click", () => onSelect(id));
    control.addEventListener("keydown", (event) => {
      if (!buttons.length) return;
      let nextIndex = -1;
      if (event.key === "ArrowRight") nextIndex = (index + 1) % buttons.length;
      else if (event.key === "ArrowLeft") nextIndex = (index - 1 + buttons.length) % buttons.length;
      else if (event.key === "Home") nextIndex = 0;
      else if (event.key === "End") nextIndex = buttons.length - 1;
      else return;
      event.preventDefault();
      const targetItem = items[nextIndex];
      onSelect(targetItem.id);
      requestAnimationFrame(() => {
        const activeBtn = tabs.querySelector('[role="tab"][aria-selected="true"]');
        activeBtn?.focus();
      });
    });
    buttons.push(control);
    tabs.append(control);
  });
  return tabs;
}

function createLifecycle(reportError) {
  let active = true;
  let suspended = false;
  let epoch = 0;
  let controller = null;

  function nextController() {
    controller?.abort();
    controller = new AbortController();
    epoch += 1;
    return { signal: controller.signal, epoch };
  }

  function current(value) {
    return active && !suspended && value === epoch;
  }

  function run(context, operation, onSuccess, onFailure) {
    const request = nextController();
    return Promise.resolve()
      .then(() => operation(request.signal))
      .then((value) => {
        if (current(request.epoch)) onSuccess(value);
      })
      .catch((error) => {
        if (error?.name === "AbortError" || !current(request.epoch)) return;
        reportError(context, error);
        onFailure(error);
      });
  }

  return {
    run,
    isActive: () => active && !suspended,
    cancel() { epoch += 1; controller?.abort(); controller = null; },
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
      if (!active) return;
      suspended = false;
    }
  };
}

export function contractInitialValue(contract) {
  if (Object.hasOwn(contract, "default")) return contract.default;
  if (contract.type === "boolean") return false;
  if (contract.type === "array") return [];
  return "";
}

export function contractInputValue(contract, rawValue) {
  if (contract.type === "boolean") return Boolean(rawValue);
  if (contract.type === "array") {
    if (Array.isArray(rawValue)) return rawValue;
    return String(rawValue ?? "").split(/\r?\n/u).map((item) => item.trim()).filter(Boolean);
  }
  if (contract.type === "integer") {
    if (rawValue === "" || rawValue === null) return null;
    const value = Number(rawValue);
    if (!Number.isSafeInteger(value)) throw new TypeError("Enter a whole number.");
    return value;
  }
  if (contract.type === "number") {
    if (rawValue === "" || rawValue === null) return null;
    const value = Number(rawValue);
    if (!Number.isFinite(value)) throw new TypeError("Enter a finite number.");
    return value;
  }
  return rawValue === null || rawValue === undefined ? "" : String(rawValue);
}

export function ttsStyleCues(model) {
  return TTS_STYLE_CUES[String(model)] ?? Object.freeze([]);
}

export function applyTtsStyleCue(model, text, cue, start = text.length, end = start) {
  if (model === "voxcpm2") {
    return { text: cue + text.replace(/^\s*\([^\r\n)]{1,500}\)\s*/, ""), cursor: cue.length };
  }
  return { text: text.slice(0, start) + cue + text.slice(end), cursor: start + cue.length };
}

function boundedOmniOption(value, field, { optional = false } = {}) {
  const selected = String(value ?? "").trim();
  if (!selected && optional) return null;
  if (!OMNI_OPTION_ID.test(selected) && !/^custom:[a-z0-9][a-z0-9._-]{0,63}$/.test(selected) && !(field === "Language-model device" && /^cuda:[0-9]{1,2}$/.test(selected))) throw new TypeError(`${field} must be a bounded path-free identifier.`);
  return selected;
}

function boundedWhole(value, field, minimum, maximum) {
  const selected = Number(value);
  if (!Number.isSafeInteger(selected) || selected < minimum || selected > maximum) {
    throw new TypeError(`${field} must be a whole number from ${minimum} through ${maximum}.`);
  }
  return selected;
}

function parsedObject(value, field) {
  const selected = typeof value === "string" ? JSON.parse(value) : value;
  if (selected === null || typeof selected !== "object" || Array.isArray(selected)) throw new TypeError(`${field} must be a JSON object.`);
  const encoded = JSON.stringify(selected);
  if (encoded === undefined || new TextEncoder().encode(encoded).byteLength > 32 * 1024) throw new TypeError(`${field} exceeds its 32 KiB bound.`);
  return selected;
}

export function normalizeOmniPlacementControls(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Placement controls must be an object.");
  if (value.enabled !== true) return null;
  if (value.expert === true) return parsedObject(value.expertText, "Expert placement");
  if (!["single", "auto"].includes(value.mode)) throw new TypeError("Manual placement requires Expert JSON.");
  const primary = String(value.primaryDevice ?? "").trim();
  if (primary && !OMNI_DEVICE_ID.test(primary)) throw new TypeError("Primary device must be cpu, cuda:N, or a stable GPU/MIG identity.");
  const eligible = String(value.eligibleDevices ?? "").split(/[\s,]+/u).map((item) => item.trim()).filter(Boolean);
  if (eligible.length > 16 || new Set(eligible).size !== eligible.length || eligible.some((item) => !OMNI_DEVICE_ID.test(item) || item === "cpu")) {
    throw new TypeError("Eligible devices must contain at most 16 unique GPU identities.");
  }
  if (primary !== "cpu" && primary && eligible.length && !eligible.includes(primary)) {
    throw new TypeError("Primary device must also be listed as eligible.");
  }
  const allowCpu = value.allowCpu === true || primary === "cpu";
  const result = {
    mode: value.mode,
    reserve_mb: boundedWhole(value.reserveMb, "VRAM reserve", 0, 1_048_576),
    allow_cpu: allowCpu,
    cpu_memory_mb: allowCpu ? boundedWhole(value.cpuMemoryMb, "CPU memory budget", 1, 1_048_576) : 0,
    require_all: value.requireAll === true
  };
  if (primary) result.primary_device = primary;
  if (eligible.length) result.eligible_devices = eligible;
  return result;
}

export function normalizeMiniMaxLoadOptions(value) {
  const request = value.expert ? parsedObject(value.expertText, "MiniMax load options") : {
    bf16: value.bf16, cpu_offload: value.cpuOffload,
    ...(String(value.cpuMemoryMb ?? "").trim() === "" ? {} : {cpu_memory_mb: boundedWhole(value.cpuMemoryMb, "CPU memory estimate", 0, 1048576)}),
    reserve_mb: boundedWhole(value.reserveMb, "GPU reserve", 0, 65536),
    ...(value.deviceMode === "index" ? {device: `cuda:${boundedWhole(value.gpuIndex, "GPU index", 0, 63)}`} :
        value.deviceMode === "uuid" ? {device: String(value.gpuUuid || "").trim()} : {})
  };
  if (Object.keys(request).some(key => !["device", "bf16", "cpu_offload", "cpu_memory_mb", "reserve_mb"].includes(key))) throw new TypeError("MiniMax load options contain an unsupported field.");
  if (request.device !== undefined && (typeof request.device !== "string" || !/^(cuda:[0-9]+|GPU-[A-Za-z0-9-]+)$/.test(request.device))) throw new TypeError("Select a CUDA index or a GPU UUID. MiniMax requires NVIDIA CUDA.");
  for (const key of ["bf16", "cpu_offload"]) if (request[key] !== undefined && typeof request[key] !== "boolean") throw new TypeError(`${key} must be true or false.`);
  for (const [key, maximum] of [["cpu_memory_mb",1048576],["reserve_mb",65536]]) {
    if (request[key] !== undefined && (!Number.isSafeInteger(request[key]) || request[key] < 0 || request[key] > maximum)) throw new TypeError(`${key} must be a whole number between 0 and ${maximum}.`);
  }
  return request;
}

export function normalizeOmniWorkerLoadOptions(engineId, value) {
  const engine = String(engineId ?? "");
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Worker load controls must be an object.");
  if (value.expert === true) return parsedObject(value.expertText, "Expert worker load request");
  if (engine === "yue2") {
    const options = { ar_adapter: value.arAdapter ?? "none", nar_adapter: value.narAdapter ?? "none",
      ar_scale: Number(value.arScale ?? 1), nar_scale: Number(value.narScale ?? 1), cache_stages: value.cacheStages !== false };
    if (!["none", "instrumental"].includes(options.ar_adapter) || !["none", "real-audio-v9"].includes(options.nar_adapter)
        || ![options.ar_scale, options.nar_scale].every(number => Number.isFinite(number) && number >= 0 && number <= 2)) {
      throw new TypeError("Choose a YuE2 adapter and a strength between 0 and 2.");
    }
    return options;
  }
  if (engine !== "ace_step" && engine !== "audio_lab") return {};
  const vaeVariant = boundedOmniOption(value.vaeVariant, "VAE variant", { optional: true });
  if (engine === "audio_lab") {
    const loadClap = value.loadClap === true;
    const clapVariant = boundedOmniOption(value.clapVariant, "CLAP variant", { optional: true });
    if (loadClap && clapVariant === null) throw new TypeError("Loading CLAP requires a CLAP variant.");
    return {
      ...(vaeVariant === null ? {} : { vae_variant: vaeVariant }),
      load_clap: loadClap,
      ...(loadClap ? { clap_variant: clapVariant } : {})
    };
  }
  const loadLm = value.loadLm === true;
  const lmVariant = boundedOmniOption(value.lmVariant, "Language-model variant", { optional: true });
  const lmDevice = boundedOmniOption(value.lmDevice, "Language-model device", { optional: true });
  const lmBackend = value.lmBackend ?? "pt";
  if (loadLm && lmVariant === null) throw new TypeError("Loading the language model requires its variant.");
  if (!["pt", "vllm"].includes(lmBackend)) throw new TypeError("Language-model backend must be pt or vllm.");
  return {
    ...(vaeVariant === null ? {} : { vae_variant: vaeVariant }),
    bf16: value.bf16 === true,
    cpu_offload: value.cpuOffload === true,
    int8: value.int8 === true,
    torch_compile: value.torchCompile === true,
    load_lm: loadLm,
    ...(loadLm ? {
      lm_variant: lmVariant,
      ...(lmDevice === null ? {} : { lm_device: lmDevice }),
      lm_backend: lmBackend
    } : {})
  };
}

export function filterOmniEngines(records, family) {
  if (family === "text") {
    return records.filter((record) =>
      Array.isArray(record?.definition?.modalities) &&
      record.definition.modalities.length === 1 &&
      record.definition.modalities[0] === "text" &&
      record.definition.operation_modes?.includes("chat")
    );
  }
  const modalities = family === "visual" ? VISUAL_MODALITIES : AUDIO_MODALITIES;
  return records.filter((record) =>
    Array.isArray(record?.definition?.modalities) &&
    record.definition.modalities.some((modality) => modalities.has(modality))
  );
}

export function omniCatalogWorkers(record, checkedStatus = null) {
  const expectedCapability = record?.definition?.runtime_capability_id;
  const workers = Array.isArray(record?.workers) ? record.workers : [];
  return workers
    .filter((worker) => worker?.definition?.capability_id === expectedCapability)
    .map((worker) => ({
      workerId: worker.definition.worker_id,
      state: checkedStatus?.worker_id === worker.definition.worker_id ? checkedStatus.state ?? worker.state : worker.state,
      supportsLoad: worker.definition.supports_load === true,
      supportsUnload: worker.definition.supports_unload === true,
      supportsStop: worker.definition.supports_hard_release === true
    }))
    .filter((worker, index, all) => worker.workerId && all.findIndex((item) => item.workerId === worker.workerId) === index)
    .sort((left, right) => left.workerId.localeCompare(right.workerId));
}

export function schemaInitialValue(schema) {
  if (Object.hasOwn(schema, "default")) return schema.default;
  if (schema.enum?.length === 1) return schema.enum[0];
  if (schema.minimum !== undefined && schema.minimum === schema.maximum) return schema.minimum;
  if (schema.type === "boolean") return "";
  if (schema.type === "array") return [];
  if (schema.type === "object") return {};
  return "";
}

export function schemaInputValue(schema, rawValue) {
  if (schema.type === "boolean") {
    if (rawValue === "" || rawValue === null || rawValue === undefined) return null;
    if (rawValue === true || rawValue === "true") return true;
    if (rawValue === false || rawValue === "false") return false;
    throw new TypeError("Choose On, Off or the engine default.");
  }
  if (["integer", "number"].includes(schema.type)) {
    if (rawValue === "" || rawValue === null) return null;
    const value = Number(rawValue);
    if (!Number.isFinite(value) || (schema.type === "integer" && !Number.isSafeInteger(value))) {
      throw new TypeError(schema.type === "integer" ? "Enter a whole number." : "Enter a finite number.");
    }
    return value;
  }
  if (["array", "object"].includes(schema.type)) {
    const value = typeof rawValue === "string" ? JSON.parse(rawValue) : rawValue;
    if (schema.type === "array" && !Array.isArray(value)) throw new TypeError("Enter a JSON array.");
    if (schema.type === "object" && (value === null || typeof value !== "object" || Array.isArray(value))) {
      throw new TypeError("Enter a JSON object.");
    }
    if (schema.type === "object" && schema.properties) {
      if (schema.additionalProperties === false && Object.keys(value).some(key => !Object.hasOwn(schema.properties, key))) throw new TypeError("Model options contain an unsupported field.");
      const result = {};
      for (const [key, raw] of Object.entries(value)) {
        const normalized = schemaInputValue(schema.properties[key] || {}, raw);
        if (normalized !== null && normalized !== "") result[key] = normalized;
      }
      return result;
    }
    return value;
  }
  return rawValue === null || rawValue === undefined ? "" : String(rawValue);
}

function comfyInputField(node) {
  switch (node?.class_type) {
    case "LoadImage": case "LoadImageMask": return "image";
    case "LoadAudio": return "audio";
    case "LoadVideo": return "file";
    default: return null;
  }
}

// Exact graph values are also the immutable submit selectors; no parallel binding state.
export function comfyInputArtifacts(workflow) {
  const bindings = [];
  for (const [nodeId, node] of Object.entries(workflow)) {
    const inputName = comfyInputField(node);
    if (inputName === null) continue;
    const image = node.inputs?.[inputName];
    if (typeof image !== "string" || !image.startsWith("sha256:")) continue;
    if (!/^sha256:[0-9a-f]{64}$/.test(image)) throw new TypeError(`Node ${nodeId}: enter a complete Media Library artifact ID.`);
    if (node.class_type === "LoadImageMask" && !["alpha", "red", "green", "blue"].includes(node.inputs.channel)) throw new TypeError(`Node ${nodeId}: choose a mask channel.`);
    bindings.push({artifact_id: image, node_id: nodeId, input_name: inputName});
  }
  return bindings;
}

export function projectComfyGraph(workflow, { maximumNodes = 200, maximumEdges = 800 } = {}) {
  if (!workflow || typeof workflow !== "object" || Array.isArray(workflow)) throw new TypeError("Workflow must be a JSON object.");
  if (!Number.isSafeInteger(maximumNodes) || maximumNodes < 1 || maximumNodes > 1000) throw new RangeError("maximumNodes is invalid.");
  if (!Number.isSafeInteger(maximumEdges) || maximumEdges < 1 || maximumEdges > 4000) throw new RangeError("maximumEdges is invalid.");
  const entries = Object.entries(workflow).slice(0, maximumNodes);
  const known = new Set(entries.map(([nodeId]) => nodeId));
  const edges = [];
  const nodes = entries.map(([nodeId, raw]) => {
    const node = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    const inputs = node.inputs && typeof node.inputs === "object" && !Array.isArray(node.inputs) ? node.inputs : {};
    for (const [inputName, value] of Object.entries(inputs)) {
      if (edges.length >= maximumEdges) break;
      if (Array.isArray(value) && value.length === 2 && typeof value[0] === "string" && Number.isSafeInteger(value[1]) && known.has(value[0])) {
        edges.push(Object.freeze({ from: value[0], output: value[1], to: nodeId, input: inputName }));
      }
    }
    const title = node._meta && typeof node._meta === "object" && !Array.isArray(node._meta) && typeof node._meta.title === "string"
      ? node._meta.title
      : null;
    return Object.freeze({
      nodeId,
      classType: typeof node.class_type === "string" ? node.class_type : "Unknown",
      title,
      inputCount: Object.keys(inputs).length
    });
  });
  return Object.freeze({
    nodes: Object.freeze(nodes),
    edges: Object.freeze(edges),
    omittedNodes: Math.max(0, Object.keys(workflow).length - nodes.length),
    edgesTruncated: edges.length === maximumEdges
  });
}

function comfyLaunchRecordFromDraft(draft) {
  if (!draft || typeof draft !== "object" || Array.isArray(draft)) throw new TypeError("Comfy launch draft must be an object.");
  if (!Array.isArray(draft.gpus) || draft.gpus.length > 16) throw new RangeError("Comfy launch GPUs must contain at most 16 entries.");
  const gpuUuids = [];
  const budgets = {};
  draft.gpus.forEach((raw, index) => {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new TypeError(`Comfy launch GPU ${index + 1} must be an object.`);
    const uuid = String(raw.uuid ?? "").trim();
    gpuUuids.push(uuid);
    budgets[uuid] = Number(raw.vramBudgetMb);
  });
  return {
    instance_id: String(draft.instanceId ?? "").trim(),
    port: Number(draft.port),
    gpu_uuids: gpuUuids,
    vram_budget_mb_by_gpu: budgets,
    cpu_memory_mb: Number(draft.cpuMemoryMb),
    vram_mode: String(draft.vramMode ?? ""),
    precision: String(draft.precision ?? ""),
    preview_method: String(draft.previewMethod ?? ""),
    disable_pinned_memory: Boolean(draft.disablePinnedMemory),
    ...(draft.startupOptions && Object.keys(draft.startupOptions).length ? { startup_options: { ...draft.startupOptions } } : {})
  };
}

export function comfyLaunchConfigurationFromDraft(draft) {
  return normalizeComfyLaunchConfiguration(comfyLaunchRecordFromDraft(draft));
}

function comfyLaunchDraftFromConfiguration(configuration) {
  const normalized = normalizeComfyLaunchConfiguration(configuration);
  return {
    instanceId: normalized.instance_id,
    port: normalized.port,
    cpuMemoryMb: normalized.cpu_memory_mb,
    vramMode: normalized.vram_mode,
    precision: normalized.precision,
    previewMethod: normalized.preview_method,
    disablePinnedMemory: normalized.disable_pinned_memory,
    startupOptions: { ...(normalized.startup_options || {}) },
    gpus: normalized.gpu_uuids.map((uuid) => ({
      uuid,
      vramBudgetMb: normalized.vram_budget_mb_by_gpu[uuid]
    }))
  };
}

function renderContractControl(name, contract, value, onChange, { required = false } = {}) {
  const shell = fieldShell(
    `${contract.label || readableName(name)}${required ? " *" : ""}`,
    [
      contract.description || "",
      contract.display_default !== undefined ? `Default: ${contract.display_default}` : "",
      contract.minimum !== undefined ? `Min ${contract.minimum}` : "",
      contract.exclusive_minimum !== undefined ? `Greater than ${contract.exclusive_minimum}` : "",
      contract.maximum !== undefined ? `Max ${contract.maximum}` : "",
      contract.max_chars !== undefined ? `${contract.max_chars} characters max` : ""
    ].filter(Boolean).join(" · ")
  );
  let control;
  const choices = contract.values || contract.formats;
  if (contract.type === "boolean") {
    control = element("input", "creator-checkbox");
    control.type = "checkbox";
    control.checked = Boolean(value);
    control.addEventListener("change", () => onChange(control.checked));
  } else if (Array.isArray(choices)) {
    control = element("select", "creator-input");
    if (!required) control.append(new Option("Use engine default", ""));
    choices.forEach((choice) => control.append(new Option(contract.value_labels?.[choice] || readableName(choice), choice)));
    control.value = value ?? "";
    control.addEventListener("change", () => onChange(control.value));
  } else if (contract.type === "array" || name === "reference_text") {
    control = element("textarea", "creator-input creator-textarea compact");
    control.rows = name === "reference_text" ? 4 : 3;
    control.placeholder = contract.type === "array" ? "One artifact ID per line" : "Exact transcript of the reference audio";
    control.value = Array.isArray(value) ? value.join("\n") : value ?? "";
    control.addEventListener("input", () => onChange(control.value));
  } else {
    control = element("input", "creator-input");
    control.type = ["integer", "number"].includes(contract.type) ? "number" : "text";
    if (control.type === "number") control.step = contract.type === "integer" ? "1" : "any";
    if (contract.minimum !== undefined) control.min = String(contract.minimum);
    if (contract.maximum !== undefined) control.max = String(contract.maximum);
    control.value = value ?? "";
    control.addEventListener("input", () => onChange(control.value));
  }
  control.name = name;
  if (contract.display_default !== undefined && control.tagName === "INPUT" && control.type !== "checkbox") control.placeholder = String(contract.display_default);
  if (contract.placeholder) control.placeholder = contract.placeholder;
  control.required = required;
  shell.append(control);
  return shell;
}

function renderSchemaControl(name, schema, value, onChange, required, mediaPicker = null) {
  if (name === "guidance_interval" && schema.type === "array") {
    const group=element("fieldset","creator-settings-group");group.append(element("legend","creator-field-label","Guidance interval"),element("p","creator-field-help","Fraction of the generation schedule that uses guidance. Leave both blank for the engine default."));
    let values=Array.isArray(value)?value:["",""];
    for (const [index,title] of ["Guidance start","Guidance end"].entries()) {
      const shell=fieldShell(title,"0 to 1; start must not exceed end.");const input=element("input","creator-input");
      input.type="number";input.min="0";input.max="1";input.step="any";input.value=values[index]??"";
      input.addEventListener("input",()=>{values=[...values];values[index]=input.value;onChange(values);});shell.append(input);group.append(shell);
    }
    return group;
  }
  if (schema.type === "object" && schema.properties) {
    const group = element("section", "creator-settings-group");
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", schema.title || "Generation settings");
    group.append(element("strong", "", schema.title || "Generation settings"));
    if (schema.description) group.append(element("p", "creator-empty-copy", schema.description));
    let draft = value;
    if (typeof draft === "string") { try { draft = JSON.parse(draft); } catch { draft = {}; } }
    if (!draft || typeof draft !== "object" || Array.isArray(draft)) draft = {};
    const grid = element("div", "creator-form-grid two");
    const expert = element("details", "creator-advanced");
    expert.append(element("summary", "", "Expert JSON"));
    const json = element("textarea", "creator-input creator-code-editor compact");
    json.name = name; json.rows = 5; json.spellcheck = false;
    json.value = typeof value === "string" ? value : JSON.stringify(draft, null, 2);
    json.addEventListener("input", () => { onChange(json.value); grid.hidden = true; });
    for (const [key, definition] of Object.entries(schema.properties)) {
      if (definition["x-agent-rocko-expert-only"] === true) continue;
      grid.append(renderSchemaControl(`${name}.${key}`, {...definition, title: definition.title || readableName(key)},
        Object.hasOwn(draft,key) ? draft[key] : schemaInitialValue(definition), raw => {
          draft = {...draft, [key]: raw}; json.value = JSON.stringify(draft, null, 2); onChange(draft);
        }, (schema.required || []).includes(key)));
    }
    expert.append(json); group.append(grid, expert);
    return group;
  }
  const mediaInput = schema.type === "string" && name.endsWith("_artifact_id");
  const plainLabel = {
    bpm: "Tempo (BPM)", cfg_scale: "Guidance scale",
    batch_size: "Takes", query: "Describe the song", reference_audio_artifact_id: "Reference from Media",
    enable_normalization: "Normalize loudness", normalization_db: "Peak level (dB)",
    fade_in_s: "Fade in (seconds)", fade_out_s: "Fade out (seconds)",
    duration_s: "Duration (seconds)", keyscale: "Musical key",
    timesignature: "Time signature", infer_method: "Inference method",
    use_adg: "Adaptive guidance (ADG)", dcw_enabled: "Wavelet conditioning (DCW)",
    dcw_mode: "DCW mode", dcw_wavelet: "DCW wavelet", dcw_scaler: "DCW low strength",
    dcw_high_scaler: "DCW high strength", thinking: "Language model planning",
    use_cot_caption: "Plan caption", use_cot_metas: "Plan music metadata",
    use_cot_language: "Plan language", use_cot_lyrics: "Plan lyrics",
    lm_temperature: "LM temperature", lm_cfg_scale: "LM guidance", lm_top_k: "LM top K", lm_top_p: "LM top P",
    use_constrained_decoding: "Constrained decoding", overlapped_decode: "Overlapped audio decoding"
  }[name];
  const fieldHelp = {
    query: "Simple Mode uses the loaded ACE language model to plan lyrics and music, then generates audio. Your explicit settings take priority.",
    batch_size: "Sequential takes keep one worker's VRAM footprint. Ranked generation uses Candidates instead.",
    audio_codes: "Optional ACE semantic codes. Leave blank to let the loaded model produce them.",
    track_names: 'Enter a JSON list of official track names, for example ["drums", "bass"].',
    timesteps: "Optional custom timestep array, at most 64 finite numbers. Leave [] for the engine schedule.",
    reference_sample_rate: "Optional reference sample rate, 8000 to 192000 Hz. Requires reference audio.",
    sampler: "Native Stable Audio only. Choices depend on the model; select a loaded worker to see its supported samplers.",
    infer_method: "ODE uses a deterministic solver; SDE adds stochastic sampling. Engine default: ODE.",
    use_adg: "Adaptive guidance is an ACE advanced inference option. Leave the engine default unless needed.",
    dcw_enabled: "ACE selects the default for the loaded variant: on for Turbo, off for SFT/base.",
    dcw_scaler: "Low-frequency conditioning strength, 0 to 1.", dcw_high_scaler: "High-frequency conditioning strength, 0 to 1.",
    thinking: "Uses the loaded ACE language model when available. Does not load one automatically.",
    use_cot_caption: "Allow the loaded language model to plan a caption.",
    use_cot_metas: "Allow the loaded language model to plan tempo, key and related metadata.",
    use_cot_language: "Allow the loaded language model to infer the vocal language.",
    use_cot_lyrics: "Allow the loaded language model to plan lyrics.",
    vocal_language: "Language code for vocals, for example en or es; up to 16 characters.",
    overlapped_decode: "Use the engine default to preserve ACE's enabled decode setting. Off is an explicit override."
  }[name];
  const label = name === "model_params" && schema.type === "object"
    ? "Model options (JSON)"
    : schema.title || omniFieldLabel(name) || plainLabel || (mediaInput
      ? `${readableName(name.slice(0, -"_artifact_id".length))} from Media`
      : name === "max_new_tokens" ? "Max tokens" : readableName(name));
  const help = name === "model_params" && schema.type === "object"
    ? "Optional engine settings. Leave {} to use defaults."
    : mediaInput
      ? [schema.description, "Choose a saved item from Media. You can also enter its ID under Advanced."].filter(Boolean).join(" ")
      : schema.description || fieldHelp || "";
  const shell = fieldShell(
    `${label}${required ? " *" : ""}`,
    help, mediaInput && mediaPicker ? "div" : "label"
  );
  let control;
  if (schema.type === "boolean") {
    control = element("select", "creator-input");
    if (!required) control.append(new Option("Use engine default", ""));
    control.append(new Option("On", "true"), new Option("Off", "false"));
    control.value = value === true || value === "true" ? "true" : value === false || value === "false" ? "false" : "";
    control.addEventListener("change", () => onChange(control.value));
  } else if (Array.isArray(schema.enum)) {
    control = element("select", "creator-input");
    if (!required) control.append(new Option("Use engine default", ""));
    schema.enum.forEach((choice) => control.append(new Option(omniOptionLabel(choice), String(choice))));
    control.value = value ?? "";
    control.addEventListener("change", () => onChange(control.value));
  } else if (["object", "array"].includes(schema.type)) {
    control = element("textarea", "creator-input creator-textarea compact");
    control.rows = 5;
    control.spellcheck = false;
    control.value = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    control.addEventListener("input", () => onChange(control.value));
  } else if (schema.type === "string" && (name.includes("prompt") || schema.maxLength > 512)) {
    control = element("textarea", "creator-input creator-textarea");
    control.rows = 5;
    control.value = value ?? "";
    control.addEventListener("input", () => onChange(control.value));
  } else {
    control = element("input", "creator-input");
    control.type = ["integer", "number"].includes(schema.type) ? "number" : "text";
    if (schema.type === "number") control.step = "any";
    else if (schema.type === "integer") control.step = "1";
    if (schema.minimum !== undefined) control.min = String(schema.minimum);
    if (schema.maximum !== undefined) control.max = String(schema.maximum);
    if (schema.step !== undefined) control.step = String(schema.step);
    if (mediaInput) control.placeholder = "Paste copied ID";
    control.value = value ?? "";
    control.addEventListener("input", () => onChange(control.value));
  }
  control.name = name;
  control.required = required;
  if (schema.minLength !== undefined) control.minLength = schema.minLength;
  if (schema.maxLength !== undefined) control.maxLength = schema.maxLength;
  if(mediaInput && mediaPicker) {
    control.setAttribute("aria-label",`${label} ID`);
    const picker=mediaPicker(name,label,control);
    const advanced=element("details","creator-advanced");
    advanced.append(element("summary","","Advanced: enter a Media ID"),control);
    control.addEventListener("input",()=>picker.setSelectedName(control.value?"Using an entered Media ID":""));
    shell.append(picker.element,advanced);
  } else shell.append(control);
  return shell;
}

function createSpeechRenderer(deps) {
  return function renderSpeech() {
    const lifecycle = createLifecycle(deps.reportError);
    const runtimeStatusLifecycle = createLifecycle(deps.reportError);
    const operationStatusLifecycle = createLifecycle(deps.reportError);
    let operationStatusTimer = null;
    let operationWatchGeneration = 0;
    const recentSpeech = readRecentSpeechOperation(deps.storage);
    const recentTranscription = readRecentTranscription(deps.storage);
    let recentSubmittedId = recentSpeech?.operationId ?? null;
    const state = {
      status: "loading",
      error: null,
      availability: null,
      view: "synthesis",
      catalogEnvelope: null,
      voices: null,
      modelVoices: null,
      modelVoicesFor: null,
      modelVoicesError: null,
      jobs: null,
      projects: null,
      model: null,
      values: {},
      consentConfirmed: false,
      consentBasis: "self",
      plan: null,
      planSignature: null,
      result: null,
      selectedDetail: null,
      voiceImportArtifactId: "",
      voiceImportConsent: false,
      voiceImportBasis: "self",
      selectedVoice: null,
      voiceNewName: "",
      voiceDeleteConfirmation: "",
      voiceFiles: [],
      voiceBatchSelected: new Set(),
      voiceBatchReview: null,
      voiceBatchResults: null,
      voiceBatchStop: false,
      voicePreviewMessage: "",
      selectedJob: null,
      jobDeleteConfirmation: "",
      jobChunkIndex: 0,
      selectedProject: null,
      projectDeleteConfirmation: "",
      jobFilters: { model: "", status: "", since: "", until: "", offset: 0 },
      operationId: recentSpeech?.operationId ?? "",
      operationStatus: recentSpeech?.status ? { status: recentSpeech.status } : null,
      operationStatusId: recentSpeech?.operationId ?? "",
      operationStatusError: null,
      runtimeModel: null,
      runtimeAction: "load",
      runtimeDevice: "",
      runtimePrecision: "auto",
      runtimePlacementCustom: false,
      runtimePartDevices: {},
      runtimeDeviceListId: deps.makeIdentity("speech-device-list"),
      runtimeCount: 1,
      runtimeWait: false,
      runtimeWaitTimeoutSeconds: 55,
      runtimeConfirmation: "",
      speechStopRefusal: null,
      speechStopConfirmation: "",
      runtimePlan: null,
      runtimePlanSignature: null,
      runtimeSnapshot: null,
      runtimeFeedback: null,
      runtimeStatusBusy: false,
      runtimeStatusError: null,
      runtimeStatusEpoch: 0,
      speechDetailsOpen: {},
      activeAction: null,
      operationChunkIndex: 0,
      operationChunkText: "",
      srtWordsPerLine: 3,
      srtWhisperSize: "base",
      srtSourceGuided: true,
      transcribeArtifactId: recentTranscription?.input_artifact_id ?? "",
      transcribeOperationId: recentTranscription?.operation_id ?? "",
      transcribeObservation: null,
      transcription: { whisperSize: "base", wordTimestamps: false, language: "", task: "transcribe" },
      busy: false
    };

    const catalog = () => state.catalogEnvelope?.upstream ?? null;

    function stopOperationWatch() {
      operationWatchGeneration += 1;
      if (operationStatusTimer !== null) clearTimeout(operationStatusTimer);
      operationStatusTimer = null;
      operationStatusLifecycle.suspend();
    }

    function watchOperation(operationId) {
      stopOperationWatch();
      if (!operationId || !lifecycle.isActive() || state.status === "unavailable") return;
      operationStatusLifecycle.resume();
      const generation = operationWatchGeneration;
      const poll = () => {
        operationStatusTimer = null;
        if (generation !== operationWatchGeneration || !lifecycle.isActive() || state.operationId !== operationId) return;
        operationStatusLifecycle.run("speech operation status", (signal) =>
          deps.ttsClient.readSynthesisStatus(operationId, { signal }), (value) => {
          if (generation !== operationWatchGeneration || state.operationId !== operationId) return;
          state.operationStatusId = operationId;
          state.operationStatus = value.upstream ?? null;
          state.operationStatusError = null;
          const status = state.operationStatus?.status;
          if (SPEECH_TERMINAL_STATUSES.has(status)) {
            if (operationId === recentSubmittedId) rememberSpeechOperation(deps.storage, operationId, status);
            stopOperationWatch();
            if (status === "completed") deps.notify("Speech completed. Open the operation to import its audio.");
            else if (status === "cancelled") deps.notify("Speech operation cancelled.");
            else deps.notify("Speech failed. Open the operation for details.");
          } else {
            operationStatusTimer = setTimeout(poll, 5_000);
          }
          draw();
        }, (error) => {
          if (generation !== operationWatchGeneration) return;
          state.operationStatusError = error;
          stopOperationWatch();
          draw();
        });
      };
      operationStatusTimer = setTimeout(poll, 0);
    }

    const modelContract = () => catalog()?.models?.[state.model] ?? null;
    const runtimeModels = () => [
      ...Object.keys(catalog()?.models ?? {}), ...Object.keys(catalog()?.auxiliaries ?? {})
    ];

    function invalidatePlan() {
      state.plan = null;
      state.planSignature = null;
      if (state.result?.upstream?.planning_authority) state.result = null;
    }

    function selectModel(model) {
      const oldText = state.values?.text;
      state.model = model;
      state.values = {};
      state.modelVoices = null;
      state.modelVoicesFor = null;
      state.modelVoicesError = null;
      const contract = modelContract();
      for (const field of contract?.accepted_fields ?? []) {
        state.values[field] = contractInitialValue(ttsFieldContract(catalog(), model, field));
      }
      if (oldText !== undefined) {
        state.values.text = oldText;
      }
      invalidatePlan();
      state.result = null;
    }

    function loadModelVoices() {
      const requestedModel = state.model;
      if (state.status === "unavailable") { draw(); return; }
      if (!requestedModel || state.busy) return;
      state.busy = true;
      state.modelVoices = null;
      state.modelVoicesFor = requestedModel;
      state.modelVoicesError = null;
      draw();
      lifecycle.run("speech engine voice choices", (signal) => deps.ttsClient.readModelVoices(requestedModel, { signal }), (value) => {
        state.busy = false;
        if (state.model === requestedModel) state.modelVoices = value;
        draw();
      }, (error) => {
        state.busy = false;
        if (state.model === requestedModel) state.modelVoicesError = error;
        draw();
      });
    }

    function synthesisRequest() {
      const contract = modelContract();
      if (!contract) throw new TypeError("Choose a speech engine.");
      const request = {};
      for (const field of contract.accepted_fields) {
        const fieldState = speechFieldState(field,state.model,state.values,contract);
        if (!fieldState.visible || !fieldState.enabled) continue;
        const fieldContract = ttsFieldContract(catalog(), state.model, field);
        const value = contractInputValue(fieldContract, state.values[field]);
        const required = contract.required_fields.includes(field);
        const empty = value === null || value === "" || (Array.isArray(value) && value.length === 0);
        if (required || !empty) request[field] = value;
      }
      return request;
    }

    function requestSignature(request) {
      return JSON.stringify({ model: state.model, request, consent: consent() });
    }

    function consent() {
      const references = contractInputValue(
        { type: "array" },
        state.values.reference_artifact_ids ?? []
      );
      if (!references.length) return null;
      if (!state.consentConfirmed) throw new TypeError("Confirm your authority to use every reference voice artifact.");
      return { confirmed: true, basis: state.consentBasis };
    }

    function runAction(context, operation, successMessage = null, onSuccess = null) {
      if (state.busy) return;
      state.busy = true;
      state.activeAction = context;
      state.error = null;
      draw();
      lifecycle.run(context, operation, (value) => {
        state.busy = false;
        state.activeAction = null;
        state.result = value;
        onSuccess?.(value);
        if (successMessage) deps.notify(successMessage);
        draw();
      }, (error) => {
        state.busy = false;
        state.activeAction = null;
        state.error = context === "artifact transcription" && (error?.code === "ui.request_timeout"
          || (error?.code === "tts.private_failed" && error.status >= 500))
          ? Object.assign(new Error(`${error.message} The original request may still finish. Check transcription, then recover its saved transcript before starting again.`, { cause: error }),
            { code: error.code, requestId: error.requestId, status: error.status })
          : context === "speech SRT generation" && ["ui.request_timeout", "tts.private_failed"].includes(error?.code)
          ? Object.assign(new Error(`${error.message} Captions may still finish. Refresh this operation before generating again.`, { cause: error }),
            { code: error.code, requestId: error.requestId, status: error.status })
          : error;
        state.runtimeFeedback = null;
        state.runtimeStatusEpoch += 1;
        draw();
      });
    }

    function renderSynthesis() {
      const layout = element("div", "creator-editor-layout");
      const form = element("section", "panel creator-form-panel");
      form.append(element("span", "panel-kicker", "SPEECH REQUEST"));
      const modelField = fieldShell("Speech engine", "Select a speech engine and configure its options.");
      const modelSelect = element("select", "creator-input");
      Object.keys(catalog().models).forEach((model) => {
        modelSelect.append(new Option(catalog().models[model].display_name || readableName(model), model));
      });
      modelSelect.value = state.model;
      modelSelect.disabled = state.busy;
      modelSelect.addEventListener("change", () => {
        selectModel(modelSelect.value);
        loadModelVoices();
      });
      modelField.append(modelSelect);
      form.append(modelField);

      const contract = modelContract();
      const primaryFields = ["text","voice",...(state.model === "xtts" ? ["mode"] : []),
        ...(speechUsesLanguage(state.model,contract) ? ["language"] : []),"speed","output_format","generate_srt"]
        .filter(field=>contract.accepted_fields.includes(field));
      const modelParamSet = new Set([...(contract.model_parameter_names || []), ...Object.keys(contract.field_overrides || {})]);
      const requiredSet = new Set(contract.required_fields || []);
      // Engine settings: all model_parameter_names and required non-primary fields, always excluding text/voice
      const engineFields = contract.accepted_fields.filter((field) => speechFieldState(field,state.model,state.values,contract).visible && (modelParamSet.has(field) || (requiredSet.has(field) && !primaryFields.includes(field))) && !primaryFields.includes(field));
      // Common audio/output/reference: accepted fields not in engineFields or primaryFields, and not exclusive to other engines
      const allModelParamNames = new Set([].concat(...Object.values(catalog().models).map(m => m.model_parameter_names || [])));
      const otherModelParamNames = new Set([...allModelParamNames].filter(f => !modelParamSet.has(f)));
      const audioFields = contract.accepted_fields.filter((field) => speechFieldState(field,state.model,state.values,contract).visible && !primaryFields.includes(field) && !engineFields.includes(field) && !otherModelParamNames.has(field));
      const fields = element("div", "creator-form-grid");
      let speechTextInput = null;
      primaryFields.forEach((field) => {
        const fieldContract = speechFieldCopy(field,state.model,ttsFieldContract(catalog(),state.model,field),contract);
        let control;
        if (field === "text") {
          control = fieldShell("Text to speak *", `Up to ${catalog().global_limits.max_synthesis_text_chars.toLocaleString()} characters.`);
          const input = element("textarea", "creator-input creator-textarea");
          input.rows = 6;
          input.maxLength = catalog().global_limits.max_synthesis_text_chars;
          input.value = state.values.text ?? "";
          input.placeholder = "What should Rocko say?";
          input.disabled = state.busy;
          input.addEventListener("input", () => {
            state.values.text = input.value;
            invalidatePlan();
          });
          speechTextInput = input;
          control.append(input);
        } else if (field === "voice") {
          const voiceRequired = contract.required_fields.includes(field);
          control = fieldShell(voiceRequired ? "Reference voice *" : "Voice", voiceRequired
            ? "Choose a saved reference voice. Import audio on the Voices tab."
            : "Pick a voice for your chosen engine.", "div");
          const picker = element("select", "creator-input");
          picker.append(new Option(voiceRequired ? "Choose a reference voice" : "Use engine default / no voice", ""));
          const seen = new Set();
          const appendChoices = (label, rawVoices, saved = false) => {
            const group = element("optgroup");
            group.label = label;
            for (const raw of rawVoices) {
              const identity = typeof raw === "string" ? raw : raw?.filename ?? raw?.name ?? raw?.voice ?? raw?.id;
              if (typeof identity !== "string" || !identity || seen.has(identity)) continue;
              const display = typeof raw === "object" && raw !== null && typeof raw.name === "string" ? raw.name : identity;
              group.append(new Option(saved ? `${display} (saved)` : display, identity));
              seen.add(identity);
            }
            if (group.children.length) picker.append(group);
          };
          appendChoices("Built-in engine voices", state.modelVoicesFor === state.model ? state.modelVoices?.upstream?.voices ?? [] : []);
          if (contract.supports_reference_voice !== false) {
            appendChoices("Saved managed voices", state.voices?.upstream?.voices ?? [], true);
          }
          const currentVoice = String(state.values.voice ?? "");
          if (currentVoice && !seen.has(currentVoice)) picker.append(new Option(`${currentVoice} (manual)`, currentVoice));
          picker.value = currentVoice;
          picker.disabled = state.busy;
          const manual = element("input", "creator-input");
          manual.setAttribute("aria-label", voiceRequired ? "Reference voice filename" : "Custom voice");
          manual.value = currentVoice;
          manual.placeholder = voiceRequired ? "Saved reference voice filename"
            : Array.isArray(fieldContract.values) ? "Built-in voice name"
              : "Public voice identifier or supported voice description";
          manual.required = voiceRequired;
          manual.maxLength = fieldContract.max_chars ?? 4096;
          manual.disabled = state.busy;
          picker.addEventListener("change", () => {
            state.values.voice = picker.value;
            manual.value = picker.value;
            invalidatePlan();
          });
          manual.addEventListener("input", () => {
            state.values.voice = manual.value;
            picker.value = seen.has(manual.value) ? manual.value : "";
            invalidatePlan();
          });
          const customVoice=element("details","creator-advanced");customVoice.append(element("summary","","Custom voice"),manual);
          customVoice.open=Boolean(currentVoice && !seen.has(currentVoice));
          control.append(picker,customVoice);
          if (state.modelVoicesError) control.append(element("small", "inline-error", `Engine voice choices unavailable: ${state.modelVoicesError.message || state.modelVoicesError}`));
        } else {
          control = renderContractControl(field, fieldContract, state.values[field], (value) => {
            state.values[field] = value;
            invalidatePlan();
            if (["generate_srt","mode"].includes(field)) draw();
          }, { required: contract.required_fields.includes(field) });
          control.querySelector("input,select,textarea").disabled = state.busy || !speechFieldState(field,state.model,state.values,contract).enabled;
        }
        fields.append(control);
      });
      form.append(fields);

      const styleCues = ttsStyleCues(state.model);
      if (styleCues.length && speechTextInput) {
        const isDesign = state.model === "voxcpm2";
        const stylePanel = fieldShell(`${catalog().models[state.model]?.display_name || readableName(state.model)} ${isDesign ? "voice design" : "inline style"}`, isDesign
          ? "Replaces an existing leading voice description and keeps the new design at the start."
          : "These cues use the engine’s supported format and are inserted at the cursor.");
        const styleControls = element("div", "creator-actions");
        const style = element("select", "creator-input");
        style.append(new Option("Choose a style cue", ""));
        styleCues.forEach(([label, cue]) => style.append(new Option(label, cue)));
        const insert = button(isDesign ? "Apply voice design" : "Insert style", "button secondary");
        insert.disabled = state.busy;
        insert.addEventListener("click", () => {
          if (!style.value) return;
          const current = String(state.values.text ?? "");
          const start = Number.isSafeInteger(speechTextInput.selectionStart) ? speechTextInput.selectionStart : current.length;
          const end = Number.isSafeInteger(speechTextInput.selectionEnd) ? speechTextInput.selectionEnd : start;
          const { text: next, cursor } = applyTtsStyleCue(state.model, current, style.value, start, end);
          state.values.text = next;
          speechTextInput.value = next;
          invalidatePlan();
          style.value = "";
          speechTextInput.focus();
          speechTextInput.setSelectionRange?.(cursor, cursor);
        });
        styleControls.append(style, insert);
        stylePanel.append(styleControls);
        form.append(stylePanel);
      }

      // Engine and audio/output/reference settings sections
      [
        {
          fields: engineFields,
          key:"engine-settings",
          label: `Engine settings (${engineFields.length})`,
          open: engineFields.some(f => contract.required_fields.includes(f)),
        },
        {
          fields: audioFields,
          key:"audio-settings",
          label: `Audio, output & reference options (${audioFields.length})`,
          open: false,
        }
      ].forEach(({fields, label, open, key}) => {
        if (fields.length === 0) return;
        const details = element("details", "creator-advanced");
        details.open = state.speechDetailsOpen[key] ?? open;
        details.addEventListener("toggle",()=>{if(details.isConnected !== false) state.speechDetailsOpen[key]=details.open;});
        details.append(element("summary", "", label));
        const grid = element("div", "creator-form-grid");
        fields.forEach((field) => {
          const control = renderContractControl(
            field,
            speechFieldCopy(field,state.model,ttsFieldContract(catalog(), state.model, field),contract),
            state.values[field],
            (value) => {
              state.values[field] = value;
              invalidatePlan();
              if (["verify_whisper","generate_srt","skip_post_process","mode"].includes(field)) draw();
            },
            { required: contract.required_fields.includes(field) }
          );
          control.querySelector("input,select,textarea").disabled = state.busy || !speechFieldState(field,state.model,state.values,contract).enabled;
          grid.append(control);
        });
        details.append(grid);
        form.append(details);
      });


      if (contract.accepted_fields.includes("reference_artifact_ids")) {
        const consentPanel = element("section", "creator-consent-panel");
        const confirmation = fieldShell("Reference voice consent", "Required only when reference artifacts are supplied.");
        const check = element("input", "creator-checkbox");
        check.type = "checkbox";
        check.checked = state.consentConfirmed;
        check.disabled = state.busy;
        check.addEventListener("change", () => {
          state.consentConfirmed = check.checked;
          invalidatePlan();
        });
        confirmation.append(check, document.createTextNode(" I confirm I am authorized to use these voices."));
        const basis = element("select", "creator-input");
        deps.ttsLimits.consentBases.forEach((value) => basis.append(new Option(readableName(value), value)));
        basis.value = state.consentBasis;
        basis.disabled = state.busy;
        basis.addEventListener("change", () => {
          state.consentBasis = basis.value;
          invalidatePlan();
        });
        consentPanel.append(confirmation, basis);
        form.append(consentPanel);
      }

      const actions = element("div", "creator-actions");
      const preflight = button(state.busy ? "Working…" : "Check request", "button secondary");
      const generate = button("Generate speech", "button primary");
      preflight.disabled = state.busy || state.status === "unavailable";
      generate.disabled = state.busy || state.plan === null || state.status === "unavailable";
      preflight.addEventListener("click", () => {
        try {
          const request = synthesisRequest();
          const selectedConsent = consent();
          const signature = requestSignature(request);
          runAction("speech dry run", (signal) => deps.ttsClient.dryRun({
            model: state.model,
            request,
            catalog: state.catalogEnvelope,
            consent: selectedConsent,
            signal
          }), null, (value) => {
            state.plan = value;
            state.planSignature = signature;
          });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      generate.addEventListener("click", () => {
        try {
          if (state.status === "unavailable") throw new TypeError('Install and enable a speech engine before generating audio.');
          const request = synthesisRequest();
          if (state.planSignature !== requestSignature(request)) {
            throw new TypeError("The request changed. Check it again before generation.");
          }
          const selectedConsent = consent();
          const operationId = deps.makeIdentity("tts-ui-operation");
          stopOperationWatch();
          state.operationId = operationId;
          state.operationStatus = null;
          state.operationStatusId = operationId;
          state.operationStatusError = null;
          recentSubmittedId = operationId;
          rememberSpeechOperation(deps.storage, operationId);
          runAction("speech generation", (signal) => deps.ttsClient.submit({
            model: state.model,
            request,
            catalog: state.catalogEnvelope,
            operationId,
            idempotencyKey: deps.makeIdentity("tts-ui-idempotency"),
            consent: selectedConsent,
            signal
          }), "Speech operation submitted. Check its status below.", (value) => {
            if (state.operationId === operationId) {
              state.operationStatus = value.upstream ?? null;
              watchOperation(operationId);
            }
          });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      actions.append(preflight, generate);
      const engineVoices = button("Refresh voice choices", "button secondary");
      const engineCapabilities = button("Engine capabilities", "button secondary");
      engineVoices.disabled = state.busy || state.status === "unavailable";
      engineCapabilities.disabled = state.busy || state.status === "unavailable";
      engineVoices.addEventListener("click", loadModelVoices);
      engineCapabilities.addEventListener("click", () => runAction("speech engine capabilities", (signal) => deps.ttsClient.readModelCapabilities(state.model, { signal })));
      actions.append(engineVoices, engineCapabilities);
      form.append(actions);

      const inspector = element("aside", "panel creator-inspector");
      inspector.append(element("span", "panel-kicker", "CHECK & RESULT"));
      if (state.error) inspector.append(element("p", "inline-error", state.error.message || String(state.error)));
      if (!state.result) {
        inspector.append(element("p", "creator-empty-copy", "Validate your request before generating audio."));
      } else {
        if (state.result.upstream?.planning_authority) {
          inspector.append(
            statusChip("Request checked", "ready"),
            element("p", "", `${state.result.upstream.chunk_count} chunk(s) · ${state.result.upstream.text_chars} characters`)
          );
        } else {
          const operationState = state.result.upstream?.status;
          inspector.append(statusChip(
            typeof operationState === "string" ? readableName(operationState) : "Operation accepted",
            operationState === "completed" ? "ready" : ""
          ));
        }
        const pre = element("pre", "creator-json");
        pre.textContent = codeValue(state.result);
        inspector.append(pre);
      }
      if (state.operationId) {
        const operation = element("section", "creator-result-panel");
        operation.append(
          element("h3", "", "Latest speech operation"),
          element("code", "", state.operationId)
        );
        if (state.status === "unavailable") operation.append(element(
          "p", "creator-runtime-status",
          state.availability?.state === "idle"
            ? "Open the job and connect the speech service to check its status without loading a model."
            : "Speech is unavailable. Manage engines before checking its status."
        ));
        const observed = state.operationStatusId === state.operationId ? state.operationStatus : null;
        if (typeof observed?.status === "string") {
          const status = element("p", ["failed", "error", "interrupted"].includes(observed.status)
            ? "inline-error" : "creator-runtime-status", readableName(observed.status));
          status.setAttribute("role", "status");
          status.setAttribute("aria-busy", String(["submitted", "running"].includes(observed.status)));
          operation.append(status);
        }
        if (typeof observed?.progress?.message === "string" && observed.progress.message && observed.progress.message !== observed.failure_reason) {
          operation.append(element("p", "creator-field-help", observed.progress.message));
        }
        if (Number.isFinite(observed?.progress?.current) && Number.isFinite(observed?.progress?.total) && observed.progress.total > 0) {
          operation.append(element("p", "creator-field-help", `${observed.progress.current} of ${observed.progress.total} completed`));
        }
        if (typeof observed?.failure_reason === "string" && observed.failure_reason) {
          operation.append(element("p", "inline-error", speechFailureMessage(observed.failure_reason)));
        }
        if (state.operationStatusError) {
          operation.append(element("p", "inline-error", `Status check failed: ${state.operationStatusError.message || String(state.operationStatusError)}`));
        }
        const captionNotice = speechCaptionReviewNotice(observed);
        if (captionNotice) operation.append(element("p", "inline-notice", captionNotice));
        const actions = element("div", "creator-actions");
        const check = button("Check status", "button secondary");
        check.disabled = state.busy || state.status === "unavailable";
        check.addEventListener("click", () => {
          const operationId = state.operationId;
          runAction("speech operation status", (signal) =>
            deps.ttsClient.readSynthesisStatus(operationId, { signal }), null, (value) => {
              if (state.operationId !== operationId) return;
              state.operationStatusId = operationId;
              state.operationStatus = value.upstream ?? null;
              state.operationStatusError = null;
              const status = state.operationStatus?.status;
              if (SPEECH_TERMINAL_STATUSES.has(status)) {
                stopOperationWatch();
                if (operationId === recentSubmittedId) rememberSpeechOperation(deps.storage, operationId, status);
              }
              if (status === "completed") deps.notify("Speech completed. Open the operation to import its audio.");
              else if (["failed", "error", "interrupted"].includes(status)) deps.notify("Speech failed. Open the operation for details.");
              else if (status === "cancelled") deps.notify("Speech operation cancelled.");
            });
        });
        const open = button("Open operation", "button secondary");
        open.addEventListener("click", () => { state.view = "operations"; draw(); });
        actions.append(check, open);
        operation.append(actions);
        inspector.append(operation);
      }
      layout.append(form, inspector);
      return layout;
    }

    let voiceAudition = null;
    function audition() {
      if (!voiceAudition) voiceAudition = createVoiceAudition({
        client: deps.ttsClient, makeIdentity: deps.makeIdentity,
        onChange: message => { state.voicePreviewMessage = message; draw(); }
      });
      return voiceAudition;
    }

    function voiceBatch(items, perform) {
      state.voiceBatchStop = false;
      state.voiceBatchReview = null;
      state.voiceBatchResults = null;
      runAction("voice batch", async signal => {
        const result = await runVoiceBatch(items, perform, {
          signal, shouldStop: () => state.voiceBatchStop,
          onProgress: results => { state.voiceBatchResults = { requested: items.length, results }; draw(); }
        });
        if (!signal.aborted) {
          try { state.voices = await deps.ttsClient.readVoices({ signal }); }
          catch { result.refresh_required = true; }
        }
        return result;
      }, null, value => {
        state.voiceBatchResults = value;
        if (value.results.some(row => row.status === "not confirmed")) {
          state.error = new Error("Batch stopped on an unconfirmed result. Inspect the recorded operation before retrying.");
        }
        // Completed entries leave the pending selection; uncertain entries retain their operation IDs.
        value.results.filter(row => row.status === "completed").forEach(row => state.voiceBatchSelected.delete(row.label));
        const imported = new Set(value.results.filter(row => row.status === "completed").map(row => row.label));
        state.voiceImportArtifactId = state.voiceImportArtifactId.split(/\s+/).filter(id => id && !imported.has(id)).join("\n");
        state.voiceFiles = [];
      });
    }

    function renderVoices() {
      const stack = element("div", "creator-workspace-stack");
      const importPanel = element("section", "panel creator-form-panel");
      importPanel.append(
        element("span", "panel-kicker", "VOICE LIBRARY"),
        element("h3", "", "Import voices"),
        element("p", "", "Choose audio files or paste Media IDs. Confirm your authority for every voice. Up to 32 items per batch; imports run one at a time.")
      );
      const importGrid = element("div", "creator-form-grid");
      const artifactField = fieldShell("Audio from Media", "One audio artifact ID per line. Use either files or IDs for each batch.");
      const artifactInput = element("textarea", "creator-input creator-textarea compact");
      artifactInput.rows = 3;
      artifactInput.value = state.voiceImportArtifactId;
      artifactInput.placeholder = `sha256:${"0".repeat(64)}`;
      artifactInput.disabled = state.busy;
      artifactInput.addEventListener("input", () => { state.voiceImportArtifactId = artifactInput.value.trim(); });
      artifactField.append(artifactInput);
      const filesField = fieldShell("Audio files", "WAV, MP3, FLAC, OGG or M4A. Up to 50 MiB each and 200 MiB per batch.");
      const files = element("input", "creator-input"); files.type = "file"; files.multiple = true; files.accept = ".wav,.mp3,.flac,.ogg,.m4a";
      files.disabled = state.busy || !deps.applicationClient;
      files.addEventListener("change", () => {
        try { voiceFiles([...files.files]); state.voiceFiles = [...files.files]; state.error = null; }
        catch (error) { state.voiceFiles = []; state.error = error; }
        draw();
      });
      filesField.append(files, element("p", "creator-field-help", state.voiceFiles.map(file => file.name).join(", ") || "No files selected."));
      const basisField = fieldShell("Consent basis", "Choose how you have permission to use this reference voice.");
      const basis = element("select", "creator-input");
      deps.ttsLimits.consentBases.forEach((value) => basis.append(new Option(readableName(value), value)));
      basis.value = state.voiceImportBasis;
      basis.disabled = state.busy;
      basis.addEventListener("change", () => { state.voiceImportBasis = basis.value; });
      basisField.append(basis);
      const consentField = fieldShell("Consent confirmation", "Required; the server records a consent receipt.");
      const consent = element("input", "creator-checkbox");
      consent.type = "checkbox";
      consent.checked = state.voiceImportConsent;
      consent.disabled = state.busy;
      consent.addEventListener("change", () => { state.voiceImportConsent = consent.checked; importVoice.disabled = state.busy || !consent.checked; });
      consentField.append(consent, document.createTextNode(" I am authorized to use all selected voices."));
      importGrid.append(filesField, artifactField, basisField, consentField);
      const importVoice = button("Import voices", "button primary");
      importVoice.disabled = state.busy || !state.voiceImportConsent;
      importVoice.addEventListener("click", () => {
        try {
          const ids = state.voiceImportArtifactId.split(/\s+/).filter(Boolean);
          if (ids.length && state.voiceFiles.length) throw new TypeError("Choose files or Media IDs for this batch.");
          if (ids.some(id => !/^sha256:[a-f0-9]{64}$/.test(id)) || new Set(ids).size !== ids.length) throw new TypeError("Use unique audio artifact IDs.");
          const sources = state.voiceFiles.length ? voiceFiles(state.voiceFiles) : ids.map(artifactId => ({ artifactId }));
          if (!sources.length || sources.length > MAX_VOICE_BATCH) throw new TypeError("Select 1 to 32 voices.");
          const basis = state.voiceImportBasis;
          voiceBatch(sources.map(source => ({ ...source, label: source.file?.name || source.artifactId,
            operationId: deps.makeIdentity("tts-voice-import"), key: deps.makeIdentity("tts-voice-import-key") })), async (item, signal) => {
            const artifactId = item.artifactId || await uploadVoiceFile(deps.applicationClient, item, { signal });
            await deps.ttsClient.importVoice({ artifactId, consent: { confirmed: true, basis }, operationId: item.operationId, idempotencyKey: item.key, signal });
          });
        } catch (error) { state.error = error; draw(); }
      });
      importPanel.append(importGrid, element("div", "creator-actions"));
      importPanel.lastElementChild.append(importVoice);

      const panel = element("section", "panel creator-list-panel");
      const heading = element("div", "creator-section-heading");
      heading.append(element("div", "", "Saved voices"));
      const refresh = button("Refresh", "button secondary");
      refresh.disabled = state.busy;
      refresh.addEventListener("click", load);
      heading.append(refresh);
      panel.append(heading);
      const voices = state.voices?.upstream?.voices ?? [];
      const identities = voices.map(voice => typeof voice === "string" ? voice : voice.filename || voice.name).filter(Boolean);
      state.voiceBatchSelected = new Set([...state.voiceBatchSelected].filter(name => identities.includes(name)));
      const selectionActions = element("div", "creator-actions");
      const selectAll = button("Select all", "button secondary"), clear = button("Clear selection", "button secondary"), review = button("Review deletion", "button secondary");
      selectAll.disabled = state.busy || !identities.length; clear.disabled = state.busy;
      selectAll.addEventListener("click", () => { state.voiceBatchSelected = new Set(identities.slice(0, MAX_VOICE_BATCH)); state.voiceBatchReview = null; draw(); });
      clear.addEventListener("click", () => { state.voiceBatchSelected.clear(); state.voiceBatchReview = null; draw(); });
      review.disabled = state.busy || !state.voiceBatchSelected.size;
      review.addEventListener("click", () => { state.voiceBatchReview = [...state.voiceBatchSelected]; draw(); });
      selectionActions.append(selectAll, clear, element("span", "", `${state.voiceBatchSelected.size} selected (up to 32)`), review);
      panel.append(selectionActions);
      if (state.voiceBatchReview) {
        const confirm = button(`Delete ${state.voiceBatchReview.length} voices`, "button danger"); confirm.disabled = state.busy;
        confirm.addEventListener("click", () => {
          audition().stop();
          voiceBatch(state.voiceBatchReview.map(filename => ({ label: filename, operationId: deps.makeIdentity("tts-voice-delete"), key: deps.makeIdentity("tts-voice-delete-key") })),
            (item, signal) => deps.ttsClient.deleteVoice({ filename: item.label, confirmation: `delete-voice:${item.label}`, operationId: item.operationId, idempotencyKey: item.key, signal }));
        });
        panel.append(element("p", "creator-field-help", `Remove saved voices: ${state.voiceBatchReview.join(", ")}. Original Media artifacts are retained.`), confirm);
      }
      if (state.voiceBatchResults) {
        const result = state.voiceBatchResults;
        panel.append(element("p", "creator-runtime-status", `${result.results.filter(row => row.status === "completed").length} of ${result.requested} completed.${state.busy || result.refresh_required ? " Refresh to update saved voices." : " Saved voices refreshed."}`));
        if (state.busy && state.activeAction === "voice batch") {
          const stop = button("Stop remaining", "button secondary"); stop.addEventListener("click", () => { state.voiceBatchStop = true; stop.disabled = true; }); panel.append(stop);
        }
        for (const row of result.results) panel.append(element("p", "creator-field-help", `${row.label}: ${row.status} (${row.operation_id})${row.message ? " - " + row.message : ""}`));
      }
      if (state.voicePreviewMessage) panel.append(element("p", "creator-runtime-status", state.voicePreviewMessage), audition().audio);
      if (!voices.length) {
        panel.append(element("p", "creator-empty-copy", "No saved voices are currently reported."));
      } else {
        const list = element("div", "creator-card-list");
        voices.forEach((voice, index) => {
          const card = element("article", "creator-record-card");
          const identity = typeof voice === "string"
            ? voice
            : voice.filename || voice.name || `Voice ${index + 1}`;
          const selection = element("label", "creator-check"), checkbox = element("input", "creator-checkbox"); checkbox.type = "checkbox";
          checkbox.checked = state.voiceBatchSelected.has(identity); checkbox.disabled = state.busy || (!checkbox.checked && state.voiceBatchSelected.size >= MAX_VOICE_BATCH);
          checkbox.addEventListener("change", () => { if (checkbox.checked) state.voiceBatchSelected.add(identity); else state.voiceBatchSelected.delete(identity); state.voiceBatchReview = null; draw(); });
          selection.append(checkbox, element("strong", "", identity)); card.append(selection);
          const pre = element("pre", "creator-json compact");
          pre.textContent = codeValue(voice);
          const inspect = button("Inspect", "button secondary");
          const select = button(state.selectedVoice === identity ? "Selected" : "Manage", "button secondary");
          const importAudio = button("Import audio artifact", "button secondary");
          const transcribe = button("Transcribe", "button secondary");
          inspect.disabled = state.busy;
          select.disabled = state.busy;
          importAudio.disabled = state.busy;
          transcribe.disabled = state.busy;
          inspect.addEventListener("click", () => runAction("voice detail", (signal) => deps.ttsClient.readVoice(identity, { signal })));
          select.addEventListener("click", () => {
            state.selectedVoice = state.selectedVoice === identity ? null : identity;
            state.voiceNewName = "";
            state.voiceDeleteConfirmation = "";
            draw();
          });
          importAudio.addEventListener("click", () => runAction("voice audio artifact import", (signal) => deps.ttsClient.importVoiceAudio({
            filename: identity,
            operationId: deps.makeIdentity("tts-voice-audio-import"),
            signal
          }), "Voice audio imported into Media."));
          transcribe.addEventListener("click", () => runAction("saved voice transcription", (signal) => deps.ttsClient.transcribeVoice({
            filename: identity,
            operationId: deps.makeIdentity("tts-voice-transcribe"),
            idempotencyKey: deps.makeIdentity("tts-voice-transcribe-idempotency"),
            ...state.transcription,
            language: state.transcription.language || null,
            signal
          }), "Saved voice transcription submitted."));
          const cardActions = element("div", "creator-actions");
          const play = button("Play", "button secondary"), stop = button("Stop", "button secondary");
          play.disabled = state.busy;
          play.addEventListener("click", () => audition().play(identity));
          stop.addEventListener("click", () => { audition().stop(); state.voicePreviewMessage = "Preview stopped."; draw(); });
          cardActions.append(play, stop, inspect, select, importAudio, transcribe);
          card.append(pre, cardActions);
          if (state.selectedVoice === identity) {
            const manage = element("div", "creator-inline-editor");
            const renameField = fieldShell("New voice name", "A path-free portable voice filename.");
            const renameInput = element("input", "creator-input");
            renameInput.value = state.voiceNewName;
            renameInput.disabled = state.busy;
            renameInput.addEventListener("input", () => { state.voiceNewName = renameInput.value.trim(); });
            renameField.append(renameInput);
            const rename = button("Rename voice", "button secondary");
            rename.disabled = state.busy;
            rename.addEventListener("click", () => runAction("voice rename", (signal) => deps.ttsClient.renameVoice({
              filename: identity,
              newName: state.voiceNewName,
              operationId: deps.makeIdentity("tts-voice-rename"),
              idempotencyKey: deps.makeIdentity("tts-voice-rename-idempotency"),
              signal
            }), "Voice renamed.", () => load()));
            const deleteField = fieldShell("Delete confirmation", `Type delete-voice:${identity}`);
            const deleteInput = element("input", "creator-input");
            deleteInput.value = state.voiceDeleteConfirmation;
            deleteInput.disabled = state.busy;
            deleteInput.addEventListener("input", () => {
              state.voiceDeleteConfirmation = deleteInput.value;
              remove.disabled = state.busy || state.voiceDeleteConfirmation !== `delete-voice:${identity}`;
            });
            deleteField.append(deleteInput);
            const remove = button("Delete voice", "button danger");
            remove.disabled = state.busy || state.voiceDeleteConfirmation !== `delete-voice:${identity}`;
            remove.addEventListener("click", () => runAction("voice deletion", (signal) => deps.ttsClient.deleteVoice({
              filename: identity,
              confirmation: state.voiceDeleteConfirmation,
              operationId: deps.makeIdentity("tts-voice-delete"),
              idempotencyKey: deps.makeIdentity("tts-voice-delete-idempotency"),
              signal
            }), "Voice deleted.", () => { state.selectedVoice = null; load(); }));
            const manageActions = element("div", "creator-actions");
            manageActions.append(rename, remove);
            manage.append(renameField, deleteField, manageActions);
            card.append(manage);
          }
          list.append(card);
        });
        panel.append(list);
      }
      if (state.result) panel.append(resultPanel("LATEST VOICE ACTION", state.result));
      stack.append(importPanel, panel);
      return stack;
    }

    function loadJobPage(offset = state.jobFilters.offset) {
      const boundedOffset = Math.max(0, Number.isSafeInteger(offset) ? offset : 0);
      runAction("speech jobs filter", (signal) => deps.ttsClient.readJobs({
        model: state.jobFilters.model || null,
        status: state.jobFilters.status || null,
        since: state.jobFilters.since || null,
        until: state.jobFilters.until || null,
        limit: 50,
        offset: boundedOffset,
        signal
      }), null, (value) => {
        state.jobFilters.offset = boundedOffset;
        state.jobs = value;
        state.result = null;
      });
    }

    function renderJobs() {
      const panel = element("section", "panel creator-list-panel");
      const heading = element("div", "creator-section-heading");
      heading.append(element("div", "", "Speech jobs"));
      const refresh = button("Refresh", "button secondary");
      refresh.disabled = state.busy;
      refresh.addEventListener("click", load);
      heading.append(refresh);
      panel.append(heading);
      const filters = element("div", "creator-form-grid");
      const modelFilter = fieldShell("Engine filter", "Leave blank for every engine.");
      const modelInput = element("input", "creator-input");
      modelInput.value = state.jobFilters.model;
      modelInput.disabled = state.busy;
      modelInput.addEventListener("input", () => { state.jobFilters.model = modelInput.value.trim(); });
      modelFilter.append(modelInput);
      const statusFilter = fieldShell("Status", "Exact normalized speech-job state.");
      const statusSelect = element("select", "creator-input");
      statusSelect.append(new Option("All statuses", ""));
      deps.ttsLimits.jobStatuses.forEach((value) => statusSelect.append(new Option(readableName(value), value)));
      statusSelect.value = state.jobFilters.status;
      statusSelect.disabled = state.busy;
      statusSelect.addEventListener("change", () => { state.jobFilters.status = statusSelect.value; });
      statusFilter.append(statusSelect);
      const sinceField = fieldShell("Since", "Optional server-supported timestamp string.");
      const sinceInput = element("input", "creator-input");
      sinceInput.value = state.jobFilters.since;
      sinceInput.disabled = state.busy;
      sinceInput.addEventListener("input", () => { state.jobFilters.since = sinceInput.value.trim(); });
      sinceField.append(sinceInput);
      const untilField = fieldShell("Until", "Optional server-supported timestamp string.");
      const untilInput = element("input", "creator-input");
      untilInput.value = state.jobFilters.until;
      untilInput.disabled = state.busy;
      untilInput.addEventListener("input", () => { state.jobFilters.until = untilInput.value.trim(); });
      untilField.append(untilInput);
      filters.append(modelFilter, statusFilter, sinceField, untilField);
      const filterActions = element("div", "creator-actions");
      const applyFilters = button("Apply filters", "button secondary");
      applyFilters.disabled = state.busy;
      applyFilters.addEventListener("click", () => loadJobPage(0));
      filterActions.append(applyFilters);
      panel.append(filters, filterActions);
      const jobs = state.jobs?.upstream?.jobs ?? [];
      if (!jobs.length) {
        panel.append(element("p", "creator-empty-copy", "No speech jobs are currently reported."));
      } else {
        const list = element("div", "creator-card-list");
        jobs.forEach((job, index) => {
          const jobId = job.job_id || job.id || `Job ${index + 1}`;
          const card = element("article", "creator-record-card");
          card.append(
            element("strong", "", jobId),
            statusChip(job.status || "unknown", job.status === "completed" ? "ready" : "")
          );
          const actions = element("div", "creator-actions");
          const detail = button("Details", "button secondary");
          const manifest = button("Manifest", "button secondary");
          const verification = button("Verification", "button secondary");
          const outputInfo = button("Output info", "button secondary");
          const manage = button(state.selectedJob === jobId ? "Selected" : "Manage", "button secondary");
          detail.disabled = state.busy;
          manifest.disabled = state.busy;
          verification.disabled = state.busy;
          outputInfo.disabled = state.busy;
          manage.disabled = state.busy;
          detail.addEventListener("click", () => runAction("speech job detail", (signal) => deps.ttsClient.readJob(jobId, { signal })));
          manifest.addEventListener("click", () => runAction("speech job manifest", (signal) => deps.ttsClient.readJobManifest(jobId, { signal })));
          verification.addEventListener("click", () => runAction("speech job verification", (signal) => deps.ttsClient.readJobVerification(jobId, { signal })));
          outputInfo.addEventListener("click", () => runAction("speech job output info", (signal) => deps.ttsClient.readJobOutputInfo(jobId, { signal })));
          manage.addEventListener("click", () => {
            state.selectedJob = state.selectedJob === jobId ? null : jobId;
            state.jobDeleteConfirmation = "";
            state.jobChunkIndex = 0;
            draw();
          });
          actions.append(detail, manifest, verification, outputInfo, manage);
          card.append(actions);
          if (state.selectedJob === jobId) {
            const editor = element("div", "creator-inline-editor");
            const chunkField = fieldShell("Chunk index", "Save this generated audio section to Media.");
            const chunkInput = element("input", "creator-input");
            chunkInput.type = "number";
            chunkInput.min = "0";
            chunkInput.max = "100000";
            chunkInput.step = "1";
            chunkInput.value = String(state.jobChunkIndex);
            chunkInput.disabled = state.busy;
            chunkInput.addEventListener("input", () => { state.jobChunkIndex = Number(chunkInput.value); });
            chunkField.append(chunkInput);
            const jobActions = element("div", "creator-actions");
            const importChunk = button("Import chunk", "button secondary");
            const importArchive = button("Import job archive", "button secondary");
            const recover = button("Recover job", "button secondary");
            importChunk.disabled = state.busy;
            importArchive.disabled = state.busy;
            recover.disabled = state.busy;
            importChunk.addEventListener("click", () => runAction("speech chunk artifact import", (signal) => deps.ttsClient.importChunkAudio({
              jobId,
              chunkIndex: state.jobChunkIndex,
              operationId: deps.makeIdentity("tts-chunk-import"),
              signal
            }), "Speech chunk imported into Media."));
            importArchive.addEventListener("click", () => runAction("speech job archive import", (signal) => deps.ttsClient.importJobArchive({
              jobId,
              operationId: deps.makeIdentity("tts-job-archive-import"),
              signal
            }), "Speech job archive imported into Media."));
            recover.addEventListener("click", () => runAction("speech job recovery", (signal) => deps.ttsClient.recoverJob({
              jobId,
              operationId: deps.makeIdentity("tts-job-recover"),
              idempotencyKey: deps.makeIdentity("tts-job-recover-idempotency"),
              signal
            }), "Speech job recovery submitted."));
            jobActions.append(importChunk, importArchive, recover);
            const deleteField = fieldShell("Delete confirmation", `Type delete-job:${jobId}`);
            const deleteInput = element("input", "creator-input");
            deleteInput.value = state.jobDeleteConfirmation;
            deleteInput.disabled = state.busy;
            deleteField.append(deleteInput);
            const remove = button("Delete job", "button danger");
            remove.disabled = state.busy || state.jobDeleteConfirmation !== `delete-job:${jobId}`;
            deleteInput.addEventListener("input", () => {
              state.jobDeleteConfirmation = deleteInput.value;
              remove.disabled = state.busy || state.jobDeleteConfirmation !== `delete-job:${jobId}`;
            });
            remove.addEventListener("click", () => runAction("speech job deletion", (signal) => deps.ttsClient.deleteJob({
              jobId,
              confirmation: state.jobDeleteConfirmation,
              operationId: deps.makeIdentity("tts-job-delete"),
              idempotencyKey: deps.makeIdentity("tts-job-delete-idempotency"),
              signal
            }), "Speech job deleted.", () => { state.selectedJob = null; load(); }));
            jobActions.append(remove);
            editor.append(chunkField, deleteField, jobActions);
            card.append(editor);
          }
          list.append(card);
        });
        panel.append(list);
      }
      const pageTruth = state.jobs?.upstream;
      const total = Number.isSafeInteger(pageTruth?.total) ? pageTruth.total : jobs.length;
      const offset = Number.isSafeInteger(pageTruth?.offset) ? pageTruth.offset : state.jobFilters.offset;
      const limit = Number.isSafeInteger(pageTruth?.limit) ? pageTruth.limit : 50;
      const pagination = element("div", "creator-actions");
      const previous = button("Previous 50", "button secondary");
      const next = button("Next 50", "button secondary");
      previous.disabled = state.busy || offset === 0;
      next.disabled = state.busy || offset + jobs.length >= total;
      previous.addEventListener("click", () => loadJobPage(Math.max(0, offset - limit)));
      next.addEventListener("click", () => loadJobPage(offset + limit));
      const firstVisible = total === 0 ? 0 : offset + 1;
      pagination.append(previous, element("span", "status-chip", `${firstVisible}-${offset + jobs.length} of ${total}`), next);
      panel.append(pagination);
      if (state.result) panel.append(resultPanel("LATEST JOB ACTION", state.result));
      return panel;
    }

    function renderProjects() {
      const panel = element("section", "panel creator-list-panel");
      const heading = element("div", "creator-section-heading");
      heading.append(
        element("div", "", "Speech compatibility projects"),
        element("p", "creator-empty-copy", "These groups organize speech results. Job records and saved Media files are managed separately.")
      );
      const refresh = button("Refresh", "button secondary");
      refresh.disabled = state.busy;
      refresh.addEventListener("click", load);
      heading.append(refresh);
      panel.append(heading);
      const projects = state.projects?.upstream?.projects ?? [];
      if (!projects.length) {
        panel.append(element("p", "creator-empty-copy", "No TTS compatibility projects are currently reported."));
      } else {
        const list = element("div", "creator-card-list");
        projects.forEach((project) => {
          const projectName = project.name;
          const card = element("article", "creator-record-card");
          card.append(element("strong", "", projectName));
          const facts = element("pre", "creator-json compact");
          facts.textContent = codeValue(project);
          const actions = element("div", "creator-actions");
          const inspect = button("Details", "button secondary");
          const archive = button("Import ZIP to Media", "button secondary");
          const manage = button(state.selectedProject === projectName ? "Selected" : "Manage", "button secondary");
          [inspect, archive, manage].forEach((control) => { control.disabled = state.busy; });
          inspect.addEventListener("click", () => runAction("speech project detail", (signal) => deps.ttsClient.readProject(projectName, { signal })));
          archive.addEventListener("click", () => runAction("speech project ZIP import", (signal) => deps.ttsClient.importProjectArchive({
            projectName,
            operationId: deps.makeIdentity("tts-project-archive-import"),
            signal
          }), "Speech project ZIP imported into Media."));
          manage.addEventListener("click", () => {
            state.selectedProject = state.selectedProject === projectName ? null : projectName;
            state.projectDeleteConfirmation = "";
            draw();
          });
          actions.append(inspect, archive, manage);
          card.append(facts, actions);
          if (state.selectedProject === projectName) {
            const editor = element("div", "creator-inline-editor");
            const expected = `delete-project:${projectName}`;
            const confirmationField = fieldShell("Delete confirmation", `Type ${expected}`);
            const confirmation = element("input", "creator-input");
            confirmation.value = state.projectDeleteConfirmation;
            confirmation.disabled = state.busy;
            const remove = button("Delete compatibility project", "button danger");
            remove.disabled = state.busy || confirmation.value !== expected;
            confirmation.addEventListener("input", () => {
              state.projectDeleteConfirmation = confirmation.value;
              remove.disabled = state.busy || confirmation.value !== expected;
            });
            remove.addEventListener("click", () => runAction("speech project deletion", (signal) => deps.ttsClient.deleteProject({
              projectName,
              confirmation: state.projectDeleteConfirmation,
              operationId: deps.makeIdentity("tts-project-delete"),
              idempotencyKey: deps.makeIdentity("tts-project-delete-idempotency"),
              signal
            }), "Speech compatibility project deleted.", () => {
              state.selectedProject = null;
              load();
            }));
            confirmationField.append(confirmation);
            editor.append(confirmationField, remove);
            card.append(editor);
          }
          list.append(card);
        });
        panel.append(list);
      }
      if (state.result) panel.append(resultPanel("LATEST PROJECT ACTION", state.result));
      return panel;
    }

    function runtimeOptions() {
      const options = {
        action: state.runtimeAction,
        model: state.runtimeModel,
        device: state.runtimeDevice.trim() || null
      };
      if (state.runtimeAction === "load") {
        if (state.runtimePlacementCustom) {
          const parts = state.catalogEnvelope?.placement_options?.[state.runtimeModel]?.parts ?? {};
          if (!Object.keys(parts).length || Object.keys(parts).some(part => !state.runtimePartDevices[part])) {
            throw new TypeError("Choose a device for every model part before reviewing the load.");
          }
          options.placement = Object.fromEntries(Object.keys(parts).map(part => [part, state.runtimePartDevices[part]]));
          options.device = options.placement[state.catalogEnvelope.placement_options[state.runtimeModel].primary_part];
        }
        options.precision = state.runtimePrecision;
        options.wait = state.runtimeWait;
        options.waitTimeoutSeconds = state.runtimeWaitTimeoutSeconds;
      } else if (state.runtimeAction === "scale") {
        options.count = state.runtimeCount;
      } else {
        options.confirmation = state.runtimeConfirmation;
      }
      return options;
    }

    let speechWorkerPanel = null;
    function workerPanel() {
      if (!speechWorkerPanel) speechWorkerPanel = createSpeechWorkerPanel({
        client: deps.ttsClient, makeIdentity: deps.makeIdentity,
        modelLabel: model => catalog()?.models?.[model]?.display_name || readableName(model),
        onSelect: worker => {
          if (!catalog()?.models?.[worker.model]) return;
          selectModel(worker.model);
          state.values.worker_id = worker.worker_id;
          state.values.device = worker.device;
          state.view = "synthesis";
          loadModelVoices(); draw();
        }
      });
      return speechWorkerPanel;
    }

    function invalidateRuntimePlan() {
      state.runtimeStatusEpoch += 1;
      state.runtimeStatusError = null;
      state.runtimePlan = null;
      state.runtimePlanSignature = null;
      state.runtimeFeedback = null;
    }

    function speechDetails(key, label, value) {
      const details = element("details", "creator-speech-details");
      details.open = state.speechDetailsOpen[key] === true;
      details.addEventListener("toggle", () => {
        if (details.isConnected) state.speechDetailsOpen[key] = details.open;
      });
      const pre = element("pre", "creator-json");
      pre.textContent = codeValue(value);
      details.append(element("summary", "", label), pre);
      return details;
    }

    function renderRuntime() {
      const stack = element("div", "creator-workspace-stack");
      const panel = element("section", "panel creator-form-panel");
      panel.append(
        element("span", "panel-kicker", "MODEL RUNTIME"),
        element("h3", "", "Speech models"),
        element("p", "", "Load an installed model, adjust its workers, or unload it. Review checks GPU headroom even while Speech is idle; Load checks again.")
      );
      if (state.availability?.state === "idle") {
        const connect = button("Connect to find devices", "button secondary");
        connect.disabled = state.busy;
        connect.addEventListener("click", () => runAction("speech gateway connection",
          signal => deps.ttsClient.connectGateway({
            operationId: deps.makeIdentity("tts-gateway-connect"),
            idempotencyKey: deps.makeIdentity("tts-gateway-connect-idempotency"), signal
          }), null, () => load()));
        panel.append(element("p", "creator-field-help",
          "Start the speech service, then Refresh status to choose GPUs for individual model parts. This does not load model weights."), connect);
      }
      if (state.availability?.available === true) {
        // sw23b: a person can stop the speech service as Rocko can. The service decides and its refusal is shown;
        // only after a refusal is the forced stop offered, with a typed confirmation. The help states only what the
        // last Refresh status showed.
        const workers = state.runtimeSnapshot?.workers?.upstream?.workers;
        const known = Array.isArray(workers) ? workers.map((worker) => worker?.worker_id).filter(Boolean) : null;
        const runStop = (force) => runAction(force ? "speech gateway forced stop" : "speech gateway stop",
          signal => deps.ttsClient.stopGateway({
            operationId: deps.makeIdentity(force ? "tts-gateway-force-stop" : "tts-gateway-stop"),
            idempotencyKey: deps.makeIdentity(force ? "tts-gateway-force-stop-idempotency" : "tts-gateway-stop-idempotency"),
            force, confirmation: force ? state.speechStopConfirmation : null, signal
          }).then((value) => { state.speechStopRefusal = null; state.speechStopConfirmation = ""; return value; },
            (error) => {
              state.speechStopRefusal = ["tts.workers_loaded", "tts.gateway_not_answering", "tts.speech_action_in_progress"]
                .includes(error?.code) ? error.code : null;
              throw error;
            }), null, () => load());
        const stop = button("Stop speech", "button secondary");
        stop.disabled = state.busy;
        stop.addEventListener("click", () => runStop(false));
        panel.append(element("p", "creator-field-help", known === null
          ? "Stop ends the speech service. It is refused while a model is loaded; voices and saved work are kept. Connect starts it again."
          : known.length > 0
            ? `Loaded at the last refresh: ${known.slice(0, 6).join(", ")}${known.length > 6 ? ", and more" : ""}. Stop is refused while a model is loaded; voices and saved work are kept.`
            : "No model was loaded at the last refresh. Stop ends the speech service; voices and saved work are kept. Connect starts it again."), stop);
        if (state.speechStopRefusal) {
          const expected = "stop:force";
          const field = fieldShell("Stop anyway", `Ends the speech gateway, its loaded models and any job they are running. Type ${expected}`);
          const typed = element("input", "creator-input"); typed.value = state.speechStopConfirmation; typed.disabled = state.busy;
          const anyway = button("Stop anyway", "button danger");
          anyway.disabled = state.busy || state.speechStopConfirmation !== expected;
          typed.addEventListener("input", () => {
            state.speechStopConfirmation = typed.value;
            anyway.disabled = state.busy || typed.value !== expected;
          });
          anyway.addEventListener("click", () => runStop(true));
          field.append(typed);
          panel.append(field, anyway);
        }
      }
      if (state.runtimeStatusBusy) panel.append(element("p", "creator-runtime-status", "Checking model status…"));
      if (state.runtimeStatusError) panel.append(element("p", "inline-error",
        state.runtimeStatusError.code === "tts.runtime_unavailable"
          ? "Speech is not running yet. Choose an installed model, then select Review action and Load model. After loading, Refresh status shows its devices and workers."
          : state.runtimeStatusError.message || String(state.runtimeStatusError)));
      if (state.runtimeFeedback) {
        const feedback = element("p", "creator-runtime-status", state.runtimeFeedback);
        feedback.setAttribute("role", "status");
        feedback.setAttribute("aria-live", "polite");
        panel.append(feedback);
      }
      if (state.error) panel.append(element("p", "inline-error", state.error.message || String(state.error)));
      const selectors = element("div", "creator-form-grid two");
      const modelField = fieldShell("Model", "A speech or transcription model from the Agent Rocko catalog.");
      const model = element("select", "creator-input");
      runtimeModels().forEach((name) => model.append(new Option(catalog()?.models?.[name]?.display_name || readableName(name), name)));
      model.value = state.runtimeModel;
      model.disabled = state.busy;
      model.addEventListener("change", () => { state.runtimeModel = model.value; state.runtimePrecision = "auto";
        state.runtimePlacementCustom = false; state.runtimePartDevices = {};
        state.runtimeConfirmation = ""; invalidateRuntimePlan(); draw(); });
      modelField.append(model);
      const actionField = fieldShell("Action", "Unload stops every worker for this model.");
      const action = element("select", "creator-input");
      ["load", "scale", "unload"].forEach((name) => action.append(new Option(readableName(name), name)));
      action.value = state.runtimeAction;
      action.disabled = state.busy;
      action.addEventListener("change", () => { state.runtimeAction = action.value; state.runtimeConfirmation = ""; invalidateRuntimePlan(); draw(); });
      actionField.append(action);
      selectors.append(modelField, actionField);

      if (state.runtimeAction !== "unload") {
        const deviceField = fieldShell("Device", "Blank selects automatically. Choose CPU or a listed device; Refresh status finds available GPUs.");
        const device = element("input", "creator-input");
        const firstPart = state.catalogEnvelope?.placement_options?.[state.runtimeModel]?.primary_part;
        device.value = state.runtimeAction === "load" && state.runtimePlacementCustom ? state.runtimePartDevices[firstPart] || "" : state.runtimeDevice;
        device.placeholder = "Automatic";
        device.setAttribute("list", state.runtimeDeviceListId);
        device.maxLength = 128;
        device.disabled = state.busy || (state.runtimeAction === "load" && state.runtimePlacementCustom);
        device.addEventListener("input", () => { state.runtimeDevice = device.value; invalidateRuntimePlan(); });
        const suggestions = element("datalist");
        suggestions.id = state.runtimeDeviceListId;
        const choices = new Map([["cpu", "CPU"]]);
        const devices = state.runtimeSnapshot?.devices?.upstream?.devices;
        for (const row of Array.isArray(devices) ? devices : []) {
          if (typeof row?.id === "string" && row.id && row.id.length <= 128) {
            choices.set(row.id, row.name ? `${row.id} · ${row.name}` : row.id);
          }
        }
        for (const [value, label] of choices) suggestions.append(new Option(label, value));
        deviceField.append(device, suggestions);
        selectors.append(deviceField);
      }
      if (state.runtimeAction === "scale") {
        const countField = fieldShell("Automatic worker count", "0 to 16. Workers with custom part placement stay loaded; stop those from Workers & diagnostics.");
        const count = element("input", "creator-input");
        count.type = "number"; count.min = "0"; count.max = "16"; count.step = "1"; count.value = String(state.runtimeCount);
        count.disabled = state.busy;
        count.addEventListener("input", () => { state.runtimeCount = Number(count.value); invalidateRuntimePlan(); });
        countField.append(count); selectors.append(countField);
      } else if (state.runtimeAction === "load") {
        const partOptions = state.catalogEnvelope?.placement_options?.[state.runtimeModel];
        if (Object.keys(partOptions?.parts ?? {}).length > 1) {
          const placementField = fieldShell("Model part devices", "Automatic keeps the model together when it fits and splits supported parts when needed. Custom lets you choose each part. Use the Device field with automatic placement for a whole-CPU load.");
          const custom = element("input", "creator-checkbox"); custom.type = "checkbox";
          custom.setAttribute("aria-label", "Choose devices for individual model parts");
          custom.checked = state.runtimePlacementCustom; custom.disabled = state.busy;
          custom.addEventListener("change", () => { state.runtimePlacementCustom = custom.checked; invalidateRuntimePlan(); draw(); });
          placementField.append(custom, document.createTextNode(" Choose devices for individual parts"));
          selectors.append(placementField);
          if (state.runtimePlacementCustom) {
            const deviceRows = state.runtimeSnapshot?.devices?.upstream?.devices ?? [];
            Object.entries(partOptions.parts).forEach(([part, spec]) => {
              const partLabel = part === partOptions.primary_part ? "Main model" :
                ({ codec: "Audio codec", vocoder: "Vocoder", aligner: "Speech aligner", decoder: "Audio decoder", encoder: "Text encoder" }[part] || readableName(part));
              const partField = fieldShell(`${partLabel} device`, "The load checks GPU compatibility and memory again before starting.");
              const choose = element("select", "creator-input");
              choose.setAttribute("aria-label", `${partLabel} device`);
              choose.append(new Option("Choose device", ""));
              deviceRows.filter(row => /^cuda:[0-9]+$/.test(row?.id)).forEach(row =>
                choose.append(new Option(`${row.name || "GPU"} (${row.id})`, row.id)));
              if (spec.cpu_ok) choose.append(new Option("CPU (slower)", "cpu"));
              choose.value = state.runtimePartDevices[part] ?? ""; choose.disabled = state.busy;
              choose.addEventListener("change", () => { state.runtimePartDevices[part] = choose.value; invalidateRuntimePlan(); draw(); });
              partField.append(choose); selectors.append(partField);
            });
            if (!deviceRows.length) selectors.append(element("p", "creator-field-help", "Refresh status to find available GPUs."));
          }
        }
        const precisionField = fieldShell('Weight precision', 'Auto uses the engine default. FP16 and BF16 use 16-bit weights; FP32 can need roughly twice the memory. Available choices depend on the loader.');
        const precision = element('select', 'creator-input');
        const precisionChoices = state.catalogEnvelope?.precision_options?.[state.runtimeModel] ?? ['auto'];
        const labels = { auto: 'Auto (engine default)', fp16: 'FP16 (16-bit)', bf16: 'BF16 (16-bit)', fp32: 'FP32 (32-bit)' };
        precisionChoices.forEach(value => precision.append(new Option(labels[value], value)));
        precision.value = state.runtimePrecision; precision.disabled = state.busy || precisionChoices.length === 1;
        precision.addEventListener('change', () => { state.runtimePrecision = precision.value; invalidateRuntimePlan(); draw(); });
        precisionField.append(precision); selectors.append(precisionField);
        const waitField = fieldShell("Wait for load", "Keep this request open until the model is ready or the timeout is reached.");
        const wait = element("input", "creator-checkbox"); wait.type = "checkbox"; wait.checked = state.runtimeWait; wait.disabled = state.busy;
        wait.addEventListener("change", () => { state.runtimeWait = wait.checked; invalidateRuntimePlan(); });
        waitField.append(wait, document.createTextNode(" Wait for the model load response"));
        const timeoutField = fieldShell("Load timeout (s)", "1 to 900 seconds.");
        const timeout = element("input", "creator-input"); timeout.type = "number"; timeout.min = "1"; timeout.max = "900"; timeout.step = "1"; timeout.value = String(state.runtimeWaitTimeoutSeconds);
        timeout.disabled = state.busy;
        timeout.addEventListener("input", () => { state.runtimeWaitTimeoutSeconds = Number(timeout.value); invalidateRuntimePlan(); });
        timeoutField.append(timeout); selectors.append(waitField, timeoutField);
      } else {
        const expected = `unload:${state.runtimeModel}`;
        const confirmationField = fieldShell("Unload confirmation", `Type ${expected}`);
        const confirmation = element("input", "creator-input"); confirmation.value = state.runtimeConfirmation; confirmation.disabled = state.busy;
        confirmation.addEventListener("input", () => {
          state.runtimeConfirmation = confirmation.value;
          invalidateRuntimePlan();
          const ready = state.runtimeConfirmation === `unload:${state.runtimeModel}`;
          check.disabled = state.busy || !ready;
          apply.disabled = true;
        });
        confirmationField.append(confirmation); selectors.append(confirmationField);
      }
      panel.append(selectors);

      const actions = element("div", "creator-actions");
      const refresh = button("Refresh status", "button secondary");
      const check = button("Review action", "button secondary");
      const apply = button(state.runtimeAction === "load" ? "Load model" : state.runtimeAction === "unload" ? "Unload model" : "Set workers", state.runtimeAction === "unload" ? "button danger" : "button primary");
      const unloadReady = state.runtimeAction !== "unload" || state.runtimeConfirmation === `unload:${state.runtimeModel}`;
      refresh.disabled = state.runtimeStatusBusy;
      check.disabled = state.busy || !unloadReady;
      apply.disabled = state.busy || state.runtimePlan === null || !unloadReady ||
        state.runtimePlan?.capacity_preflight?.status === "blocked";
      refresh.addEventListener("click", () => {
        if (state.runtimeStatusBusy) return;
        const epoch = state.runtimeStatusEpoch;
        const model = state.runtimeModel;
        const placement = state.runtimeAction === "load" && state.runtimePlacementCustom ? { ...state.runtimePartDevices } : null;
        const primaryPart = state.catalogEnvelope?.placement_options?.[model]?.primary_part;
        const device = placement ? placement[primaryPart] || "" : state.runtimeDevice.trim();
        const precision = state.runtimeAction === "load" ? state.runtimePrecision : null;
        state.runtimeStatusBusy = true;
        state.runtimeStatusError = null;
        draw();
        runtimeStatusLifecycle.run("TTS runtime observation", (signal) => Promise.all([
          deps.ttsClient.readDevices({ signal }),
          deps.ttsClient.readModelStatus({ signal }),
          deps.ttsClient.readWorkers({ signal })
        ]).then(([devices, status, workers]) => ({ devices, status, workers })), (value) => {
          state.runtimeStatusBusy = false;
          if (epoch === state.runtimeStatusEpoch) {
            state.runtimeSnapshot = value;
            workerPanel().setWorkers(value.workers?.upstream?.workers);
            state.runtimeFeedback = speechModelStatus(value.status, model, device, precision, placement,
              catalog()?.models?.[model]?.display_name);
          }
          draw();
        }, (error) => {
          state.runtimeStatusBusy = false;
          if (epoch === state.runtimeStatusEpoch) state.runtimeStatusError = error;
          draw();
        });
      });
      check.addEventListener("click", () => {
        try {
          const options = runtimeOptions();
          const signature = JSON.stringify(options);
          state.runtimeFeedback = "Reviewing action...";
          runAction("TTS model lifecycle preflight", (signal) => deps.ttsClient.planModelLifecycle({ ...options, signal }), null, (value) => {
            state.runtimePlan = value;
            state.runtimePlanSignature = signature;
            state.runtimeFeedback = options.action === "load"
              ? value.capacity_preflight?.reason || "Request checked. GPU capacity is confirmed during load."
              : "Action reviewed. Apply when ready.";
          });
        } catch (error) { state.error = error; draw(); }
      });
      apply.addEventListener("click", () => {
        try {
          const options = runtimeOptions();
          if (JSON.stringify(options) !== state.runtimePlanSignature) throw new TypeError("The lifecycle request changed. Check it again before applying.");
          invalidateRuntimePlan();
          state.runtimeFeedback = options.action === "load"
            ? `Starting the gateway and loading ${catalog()?.models?.[options.model]?.display_name || readableName(options.model)}...`
            : `Applying ${options.action}...`;
          runAction("TTS model lifecycle effect", (signal) => deps.ttsClient.applyModelLifecycle({
            ...options,
            operationId: deps.makeIdentity(`tts-${state.runtimeAction}`),
            idempotencyKey: deps.makeIdentity(`tts-${state.runtimeAction}-idempotency`),
            signal
          }), null, (value) => {
            state.runtimeStatusEpoch += 1;
            state.runtimeStatusError = null;
            state.runtimeFeedback = options.action === "load"
              ? ["loaded", "already_loaded"].includes(value.upstream?.status)
                ? `${catalog()?.models?.[options.model]?.display_name || readableName(options.model)} is ready.`
                : `Load requested for ${catalog()?.models?.[options.model]?.display_name || readableName(options.model)}. Refresh status to check progress.`
              : `${readableName(options.action)} complete. Refresh workers for current status.`;
            load({ preserveRuntime: true });
          });
        } catch (error) { state.error = error; draw(); }
      });
      actions.append(refresh, check, apply);
      panel.append(actions);
      if (state.runtimePlan) panel.append(speechDetails("plan", "Review details", state.runtimePlan));
      if (state.runtimeSnapshot) panel.append(speechDetails("status", "Devices and workers", state.runtimeSnapshot));
      if (state.result) panel.append(speechDetails("runtime-result", "Technical result", state.result));
      stack.append(panel);
      stack.append(workerPanel().element);
      return stack;
    }

    function transcriptionControls() {
      const grid = element("div", "creator-form-grid");
      const recognizer = ASR_CHOICES[state.transcription.whisperSize];
      const sizeField = fieldShell("Whisper size", "Uses installed content and starts a worker if needed. Choose its device in Models & engine.");
      const size = element("select", "creator-input");
      (catalog()?.auxiliaries?.whisper?.sizes ?? deps.ttsLimits.whisperSizes)
        .forEach((value) => size.append(new Option(readableName(value), value)));
      size.value = state.transcription.whisperSize;
      size.disabled = state.busy;
      size.addEventListener("change", () => {
        state.transcription.whisperSize = size.value;
        if (ASR_CHOICES[size.value]?.translate === false) state.transcription.task = "transcribe";
        draw();
      });
      sizeField.append(size);
      const taskField = fieldShell("Task", recognizer?.translate === false
        ? "This recognizer transcribes only." : "Transcribe in the source language or translate to English.");
      const task = element("select", "creator-input");
      deps.ttsLimits.transcriptionTasks.filter(value => value !== "translate" || recognizer?.translate !== false)
        .forEach((value) => task.append(new Option(readableName(value), value)));
      task.value = state.transcription.task;
      task.disabled = state.busy;
      task.addEventListener("change", () => { state.transcription.task = task.value; });
      taskField.append(task);
      const languageField = fieldShell("Language", recognizer?.languages?.length === 1 && recognizer.languages[0] === "en"
        ? "English only (en). Use Whisper for other languages."
        : "Optional language hint. Leave blank to detect the language.");
      const language = element("input", "creator-input");
      language.value = state.transcription.language;
      language.maxLength = 32;
      language.disabled = state.busy;
      language.addEventListener("input", () => { state.transcription.language = language.value.trim(); });
      languageField.append(language);
      const wordsField = fieldShell("Word timestamps", "Return word-level timing when the qualified backend supports it.");
      const words = element("input", "creator-checkbox");
      words.type = "checkbox";
      words.checked = state.transcription.wordTimestamps;
      words.disabled = state.busy;
      words.addEventListener("change", () => { state.transcription.wordTimestamps = words.checked; });
      wordsField.append(words, document.createTextNode(" Include word timestamps"));
      grid.append(sizeField, taskField, languageField, wordsField);
      return grid;
    }

    function renderOperations() {
      const stack = element("div", "creator-workspace-stack");
      const operationPanel = element("section", "panel creator-form-panel");
      const runtimeUnavailable = state.status === "unavailable";
      operationPanel.append(
        element("span", "panel-kicker", "SAVED WORK"),
        element("h3", "", "Speech operation"),
        element("p", "", "Use the ID from your speech request or Work. Actions apply only to that operation.")
      );
      if (runtimeUnavailable) operationPanel.append(element(
        "p", "creator-runtime-status",
        state.availability?.state === "idle"
          ? "Speech is idle. Connect the gateway to inspect saved work without loading a model."
          : "Speech is unavailable. Manage engines before checking or continuing an operation."
      ));
      if (runtimeUnavailable && state.availability?.state === "idle") {
        const connect = button("Connect for status", "button secondary");
        connect.disabled = state.busy;
        connect.addEventListener("click", () => runAction(
          "speech gateway connection",
          (signal) => deps.ttsClient.connectGateway({
            operationId: deps.makeIdentity("tts-gateway-connect"),
            idempotencyKey: deps.makeIdentity("tts-gateway-connect-idempotency"),
            signal
          }),
          null,
          () => load()
        ));
        operationPanel.append(connect);
      }
      const operationField = fieldShell("Operation ID", "Use the identity returned by speech submission or Work.");
      const operationInput = element("input", "creator-input");
      operationInput.value = state.operationId;
      operationInput.maxLength = 160;
      operationInput.disabled = state.busy;
      operationInput.addEventListener("input", () => {
        const operationId = operationInput.value.trim();
        if (operationId !== state.operationId) {
          stopOperationWatch();
          state.operationStatus = null;
          state.operationStatusError = null;
        }
        state.operationId = operationId;
      });
      operationField.append(operationInput);
      if (runtimeUnavailable) {
        operationPanel.append(operationField);
        stack.append(operationPanel);
        return stack;
      }
      const inspectActions = element("div", "creator-actions");
      const operationActions = [
        ["Status", (signal) => deps.ttsClient.readSynthesisStatus(state.operationId, { signal })],
        ["Verification", (signal) => deps.ttsClient.readSynthesisVerification(state.operationId, { signal })],
        ["Import output", (signal) => deps.ttsClient.importSynthesisArtifact(state.operationId, "output", { signal })],
        ["Import captions", (signal) => deps.ttsClient.importSynthesisArtifact(state.operationId, "captions", { signal })],
        ["Import timing", (signal) => deps.ttsClient.importSynthesisArtifact(state.operationId, "timing", { signal })]
      ];
      for (const [label, action] of operationActions) {
        const control = button(label, "button secondary");
        control.disabled = state.busy || runtimeUnavailable;
        control.addEventListener("click", () => {
          const operationId = state.operationId;
          runAction(`speech operation ${label.toLowerCase()}`, action, null, label === "Status" ? (value) => {
            if (operationId !== state.operationId) return;
            state.operationStatusId = operationId;
            state.operationStatus = value.upstream ?? null;
            state.operationStatusError = null;
            if (SPEECH_TERMINAL_STATUSES.has(state.operationStatus?.status)) {
              stopOperationWatch();
              if (operationId === recentSubmittedId) rememberSpeechOperation(deps.storage, operationId, state.operationStatus.status);
            }
          } : null);
        });
        inspectActions.append(control);
      }
      const cancel = button("Cancel operation", "button danger");
      cancel.disabled = state.busy || runtimeUnavailable;
      cancel.addEventListener("click", () => runAction("speech operation cancellation", (signal) => deps.ttsClient.cancelSynthesis(state.operationId, { signal }), "Cancellation requested."));
      inspectActions.append(cancel);

      const chunkGrid = element("div", "creator-form-grid");
      const chunkIndexField = fieldShell("Chunk index", "Choose one speech section.");
      const chunkIndex = element("input", "creator-input");
      chunkIndex.type = "number";
      chunkIndex.min = "0";
      chunkIndex.max = "100000";
      chunkIndex.step = "1";
      chunkIndex.value = String(state.operationChunkIndex);
      chunkIndex.disabled = state.busy;
      chunkIndex.addEventListener("input", () => { state.operationChunkIndex = Number(chunkIndex.value); });
      chunkIndexField.append(chunkIndex);
      const chunkTextField = fieldShell("Replacement text", "Edit the text for this section, then regenerate it separately.");
      const chunkText = element("textarea", "creator-input creator-textarea");
      chunkText.rows = 4;
      chunkText.maxLength = 100000;
      chunkText.value = state.operationChunkText;
      chunkText.disabled = state.busy;
      chunkText.addEventListener("input", () => { state.operationChunkText = chunkText.value; });
      chunkTextField.append(chunkText);
      chunkGrid.append(chunkIndexField, chunkTextField);
      const chunkActions = element("div", "creator-actions");
      const edit = button("Edit chunk", "button secondary");
      const rerun = button("Rerun chunk", "button primary");
      edit.disabled = state.busy || runtimeUnavailable;
      rerun.disabled = state.busy || runtimeUnavailable;
      edit.addEventListener("click", () => runAction("speech chunk edit", (signal) => deps.ttsClient.editChunk({
        operationId: state.operationId,
        commandId: deps.makeIdentity("tts-chunk-edit"),
        idempotencyKey: deps.makeIdentity("tts-chunk-edit-idempotency"),
        chunkIndex: state.operationChunkIndex,
        text: state.operationChunkText,
        signal
      }), "Speech chunk updated."));
      rerun.addEventListener("click", () => runAction("speech chunk rerun", (signal) => deps.ttsClient.rerunChunk({
        operationId: state.operationId,
        commandId: deps.makeIdentity("tts-chunk-rerun"),
        idempotencyKey: deps.makeIdentity("tts-chunk-rerun-idempotency"),
        chunkIndex: state.operationChunkIndex,
        signal
      }), "Speech chunk rerun submitted."));
      chunkActions.append(edit, rerun);

      const srt = element("details", "creator-advanced");
      srt.append(element("summary", "", "Caption generation controls"));
      const srtGrid = element("div", "creator-form-grid");
      const wordsField = fieldShell("Words per line", "Between 1 and 20.");
      const words = element("input", "creator-input");
      words.type = "number";
      words.min = "1";
      words.max = "20";
      words.step = "1";
      words.value = String(state.srtWordsPerLine);
      words.disabled = state.busy;
      words.addEventListener("input", () => { state.srtWordsPerLine = Number(words.value); });
      wordsField.append(words);
      const whisperField = fieldShell("Whisper size", "Uses the qualified optional transcription component.");
      const whisper = element("select", "creator-input");
      (catalog()?.auxiliaries?.whisper?.sizes ?? deps.ttsLimits.whisperSizes)
        .forEach((value) => whisper.append(new Option(readableName(value), value)));
      whisper.value = state.srtWhisperSize;
      whisper.disabled = state.busy;
      whisper.addEventListener("change", () => { state.srtWhisperSize = whisper.value; });
      whisperField.append(whisper);
      const guidedField = fieldShell("Source guided", "Use source timing when available.");
      const guided = element("input", "creator-checkbox");
      guided.type = "checkbox";
      guided.checked = state.srtSourceGuided;
      guided.disabled = state.busy;
      guided.addEventListener("change", () => { state.srtSourceGuided = guided.checked; });
      guidedField.append(guided, document.createTextNode(" Guide alignment from synthesis source"));
      srtGrid.append(wordsField, whisperField, guidedField);
      const generateSrt = button("Generate SRT", "button secondary");
      generateSrt.disabled = state.busy || runtimeUnavailable;
      generateSrt.addEventListener("click", () => runAction("speech SRT generation", (signal) => deps.ttsClient.generateSrt({
        operationId: state.operationId,
        commandId: deps.makeIdentity("tts-srt"),
        idempotencyKey: deps.makeIdentity("tts-srt-idempotency"),
        wordsPerLine: state.srtWordsPerLine,
        whisperSize: state.srtWhisperSize,
        sourceGuided: state.srtSourceGuided,
        signal
      }), "Caption generation submitted.", value => {
        const previous = state.operationStatusId === state.operationId ? state.operationStatus : null;
        state.operationStatusId = state.operationId;
        state.operationStatus = { ...previous, srt: value.upstream };
      }));
      srt.append(srtGrid, generateSrt);
      operationPanel.append(operationField, inspectActions, chunkGrid, chunkActions, srt);

      const transcribePanel = element("section", "panel creator-form-panel");
      transcribePanel.append(
        element("span", "panel-kicker", "TRANSCRIPTION"),
        element("h3", "", "Transcribe audio"),
        element("p", "", "Create a transcript or translate speech into English. The transcript is saved to Media.")
      );
      const sourceField = fieldShell("Input audio artifact", "Paste an audio artifact ID from Media, Speech, or a project.");
      const source = element("input", "creator-input");
      source.value = state.transcribeArtifactId;
      source.placeholder = `sha256:${"0".repeat(64)}`;
      source.disabled = state.busy;
      source.addEventListener("input", () => { state.transcribeArtifactId = source.value.trim(); });
      sourceField.append(source);
      const transcribe = button("Start transcription", "button primary");
      transcribe.disabled = state.busy || runtimeUnavailable;
      transcribe.addEventListener("click", () => {
        if (state.busy) return;
        const operation = deps.makeIdentity("tts-artifact-transcription");
        state.transcribeOperationId = operation;
        state.transcribeObservation = null;
        rememberTranscription(deps.storage, operation, state.transcribeArtifactId);
        runAction("artifact transcription", (signal) => deps.ttsClient.transcribeArtifact({
        inputArtifactId: state.transcribeArtifactId,
        operationId: operation,
        idempotencyKey: deps.makeIdentity("tts-artifact-transcription-idempotency"),
        ...state.transcription,
        language: state.transcription.language || null,
        signal
      }), "Transcription complete.");
      });
      transcribePanel.append(sourceField, transcriptionControls(), transcribe);
      const recovery = element("details", "creator-details");
      recovery.open = Boolean(state.transcribeOperationId) && !state.result?.transcription;
      recovery.append(element("summary", "", "Transcription status & recovery"));
      const identityField = fieldShell("Transcription request ID", "The last request is remembered in this browser. Check or recover it without running speech recognition again.");
      const identity = element("input", "creator-input");
      identity.maxLength = 160; identity.value = state.transcribeOperationId; identity.disabled = state.busy;
      identity.addEventListener("input", () => { state.transcribeOperationId = identity.value.trim(); state.transcribeObservation = null; });
      identityField.append(identity);
      const checkTranscript = button("Check transcription", "button secondary");
      const recoverTranscript = button("Recover saved transcript", "button secondary");
      checkTranscript.disabled = state.busy || runtimeUnavailable;
      recoverTranscript.disabled = state.busy || runtimeUnavailable;
      checkTranscript.addEventListener("click", () => {
        rememberTranscription(deps.storage, state.transcribeOperationId, state.transcribeArtifactId);
        runAction("transcription status", signal => deps.ttsClient.readTranscriptionStatus(state.transcribeOperationId, { signal }),
          null, value => { state.transcribeObservation = value; });
      });
      recoverTranscript.addEventListener("click", () => {
        rememberTranscription(deps.storage, state.transcribeOperationId, state.transcribeArtifactId);
        runAction("transcription recovery", signal => deps.ttsClient.recoverTranscription({
          targetOperationId: state.transcribeOperationId, inputArtifactId: state.transcribeArtifactId,
          operationId: deps.makeIdentity("tts-transcription-recovery"),
          idempotencyKey: deps.makeIdentity("tts-transcription-recovery-key"), signal
        }), null);
      });
      recovery.append(identityField, checkTranscript, recoverTranscript);
      if (state.transcribeObservation) recovery.append(element("p", "creator-field-help",
        `Speech service: ${readableName(state.transcribeObservation.private_state)}. ${state.transcribeObservation.result_retained ? "A saved result is available to recover." : "No retained result is currently available."}`));
      if (state.result?.recovery) recovery.append(element("p", "creator-field-help",
        state.result.recovery.status === "known_rejected" ? "The original request did not run. You can start a new transcription."
          : ["accepted", "dispatched"].includes(state.result.recovery.private_state) ? "The original transcription is still running or awaiting a worker. Check again later; recovery did not run inference."
          : "No completed transcript is available yet. Check again later; recovery did not run inference."));
      transcribePanel.append(recovery);
      if (state.activeAction === "artifact transcription") {
        const progress = element("p", "creator-runtime-status", "Transcribing audio…");
        progress.setAttribute("role", "status");
        progress.setAttribute("aria-live", "polite");
        transcribePanel.append(progress);
      }
      if (state.error) transcribePanel.append(element("p", "inline-error", state.error.message || String(state.error)));
      if (!state.busy && !state.error && state.result?.transcription) {
        const result = element("section", "panel creator-result-panel");
        const ready = element("h3", "", "Transcript ready");
        ready.setAttribute("role", "status");
        const transcript = state.result.transcription;
        result.append(ready, element("p", "creator-transcript", transcript.text.trim() ? transcript.text : "No speech detected."));
        const facts = [];
        if (transcript.language) facts.push(`Language: ${transcript.language}`);
        if (Array.isArray(transcript.words)) facts.push(`${transcript.words.length} word timings`);
        if (facts.length) result.append(element("p", "creator-field-help", facts.join(" · ")));
        transcribePanel.append(result);
      }
      const operation = state.operationStatusId === state.operationId
        ? state.operationStatus ?? state.result?.upstream : state.result?.upstream;
      if (typeof operation?.status === "string") {
        const summary = element("section", "panel creator-result-panel");
        summary.append(element("h3", "", state.busy || state.error ? "Previous operation" : "Operation status"));
        const status = element("p", "creator-runtime-status", readableName(operation.status));
        status.setAttribute("role", "status");
        status.setAttribute("aria-busy", String(["submitted", "running"].includes(operation.status)));
        summary.append(status);
        const progress = operation.progress;
        if (typeof progress?.message === "string" && progress.message) summary.append(element("p", "", progress.message));
        if (Number.isFinite(progress?.current) && Number.isFinite(progress?.total) && progress.total > 0) {
          summary.append(element("p", "creator-field-help", `${progress.current} of ${progress.total} completed`));
        }
        if (typeof operation.failure_reason === "string" && operation.failure_reason) {
          summary.append(element("p", "inline-error", speechFailureMessage(operation.failure_reason)));
        }
        operationPanel.append(summary);
      }
      const captionNotice = speechCaptionReviewNotice(operation);
      if (captionNotice) operationPanel.append(element("p", "inline-notice", captionNotice));
      const artifact = state.result?.artifact ?? state.result?.transcript_artifact;
      const imported = speechImportedArtifactPresentation(state.result);
      if (!state.busy && !state.error && imported) {
        const summary = element("section", "panel creator-result-panel");
        summary.append(element("h3", "", imported.heading));
        if (typeof deps.navigate === "function") {
          const open = button(imported.button, "button primary");
          open.addEventListener("click", () => deps.navigate("media", "player", { artifactId: artifact.artifact_id }));
          summary.append(open);
        }
        (state.result.transcription ? transcribePanel : operationPanel).append(summary);
      }
      if (state.result) (state.result.transcription ? transcribePanel : operationPanel).append(
        speechDetails("operation-result", state.busy || state.error ? "Previous operation details" : "Operation details", state.result));
      stack.append(operationPanel, transcribePanel);
      return stack;
    }

    function draw() {
      if (!lifecycle.isActive()) return;
      const panel = deps.panel();
      panel.replaceChildren();
      const stack = element("div", "creator-workspace-stack");
      if (state.busy || state.runtimeStatusBusy) {
        const pending = element("p", "creator-runtime-status",
          state.runtimeStatusBusy ? "Checking model and device status…" : `${readableName(state.activeAction || "Refreshing speech data")}…`);
        pending.setAttribute("role", "status");
        pending.setAttribute("aria-busy", "true");
        stack.append(pending);
      }
      stack.append(header(
        "Speech",
        "Convert text to audio and explore voice options.",
        [
          { label: state.busy ? "Working" : state.status === "loading" ? "Connecting" : state.status === "unavailable" ? state.availability?.state === "idle" ? "Idle" : "Setup needed" : state.status === "error" ? "Unavailable" : "Connected" }
        ]
      ));
      stack.append(localTabs([
        { id: "synthesis", label: "Synthesize" },
        { id: "runtime", label: "Models & engine" },
        { id: "voices", label: "Voices" },
        { id: "jobs", label: "Jobs" },
        { id: "projects", label: "Projects" },
        { id: "operations", label: "Jobs & transcription" }
      ], state.view, (view) => {
        if (state.view === "voices" && view !== "voices") voiceAudition?.stop();
        state.view = view;
        state.error = null;
        draw();
      }));
      if (state.operationId && state.view !== "synthesis") {
        const latest = element("section", "panel creator-result-panel speech-operation-banner");
        latest.append(element("h3", "", "Latest speech operation"), element("code", "", state.operationId));
        const observed = state.operationStatusId === state.operationId ? state.operationStatus : null;
        const status = element("p", "creator-runtime-status",
          typeof observed?.status === "string" ? `Last known: ${readableName(observed.status)}` : "Status not checked. Open the operation to check.");
        if (["failed", "error", "interrupted"].includes(observed?.status)) status.className = "inline-error";
        status.setAttribute("role", "status");
        status.setAttribute("aria-busy", String(["submitted", "running"].includes(observed?.status)));
        latest.append(status);
        if (typeof observed?.progress?.message === "string" && observed.progress.message && observed.progress.message !== observed.failure_reason) {
          latest.append(element("p", "creator-field-help", observed.progress.message));
        }
        if (Number.isFinite(observed?.progress?.current) && Number.isFinite(observed?.progress?.total) && observed.progress.total > 0) {
          latest.append(element("p", "creator-field-help", `${observed.progress.current} of ${observed.progress.total} completed`));
        }
        if (typeof observed?.failure_reason === "string" && observed.failure_reason) {
          latest.append(element("p", "inline-error", speechFailureMessage(observed.failure_reason)));
        }
        if (state.operationStatusError) {
          latest.append(element("p", "inline-error", `Status check failed: ${state.operationStatusError.message || String(state.operationStatusError)}`));
        }
        if (state.view !== "operations") {
          const open = button("Open operation", "button secondary");
          open.addEventListener("click", () => { state.view = "operations"; draw(); });
          latest.append(open);
        }
        stack.append(latest);
      }
      if (state.status === "loading") stack.append(loadingPanel("Loading voices and speech jobs…"));
      else if (state.status === "unavailable") {
        const idle = state.availability?.state === "idle";
        const readiness = element("section", "panel creator-readiness-panel");
        readiness.dataset.speechReadiness = idle ? "idle" : "unavailable";
        readiness.append(
          element("p", "creator-empty-copy", idle ? state.availability.reason : "Install a speech engine to generate audio. You can explore its settings below."),
          Object.assign(element("a", "button secondary", "Manage engines"), { href: "#/models/install" })
        );
        if (idle) {
          const models = button("Load a model", "button primary");
          models.addEventListener("click", () => { state.view = "runtime"; draw(); });
          readiness.append(models);
        }
        // The runtime action panel owns progress while an idle gateway starts.
        // Keep the previous idle prompt from contradicting that live feedback.
        if ((!idle || !state.busy) && (!idle || state.view !== "operations")) stack.append(readiness);
        if (idle && state.view === "runtime" && state.runtimeModel) stack.append(renderRuntime());
        if (state.view === "synthesis" && catalog() && state.model) stack.append(renderSynthesis());
        if (state.view === "synthesis" && state.operationId && (!catalog() || !state.model)) {
          const known = element("section", "panel creator-result-panel");
          known.append(
            element("h3", "", "Latest speech operation"),
            element("code", "", state.operationId),
            element("p", "creator-runtime-status", state.operationStatus?.status
              ? `Last known: ${readableName(state.operationStatus.status)}. Open the operation and connect the gateway for details.`
              : "Speech is idle. Open the job and connect the speech service to check its status without loading a model.")
          );
          const open = button("Open operation", "button secondary");
          open.addEventListener("click", () => { state.view = "operations"; draw(); });
          known.append(open);
          stack.append(known);
        }
        if (state.view === "operations") stack.append(renderOperations());
      }
      else if (state.status === "error") stack.append(errorPanel(state.error, load, "Speech tools could not be loaded."));
      else if (state.view === "voices") stack.append(renderVoices());
      else if (state.view === "jobs") stack.append(renderJobs());
      else if (state.view === "projects") stack.append(renderProjects());
      else if (state.view === "runtime") stack.append(renderRuntime());
      else if (state.view === "operations") stack.append(renderOperations());
      else stack.append(renderSynthesis());
      labelCreatorFields(stack); panel.append(stack);
    }

    function load({ preserveRuntime = false } = {}) {
      const keepRuntime = preserveRuntime && state.view === "runtime" && catalog() && state.runtimeModel;
      state.status = keepRuntime ? "ready" : "loading";
      state.busy = Boolean(keepRuntime);
      state.error = null;
      draw();
      lifecycle.run("speech workspace load", (signal) => loadSpeechWorkspaceData(
        deps.apiClient,
        deps.ttsClient,
        signal
      ), ({ availability, catalogEnvelope, voices, jobs, projects }) => {
        state.busy = false;
        state.availability = availability;
        if (!availability.available) {
          stopOperationWatch();
          state.catalogEnvelope = catalogEnvelope;
          const models = catalogEnvelope && catalogEnvelope.upstream && catalogEnvelope.upstream.models ? Object.keys(catalogEnvelope.upstream.models) : [];
          if (models.length > 0 && (!state.model || !models.includes(state.model))) selectModel(models[0]);
          const runtimes = runtimeModels();
          if (!runtimes.includes(state.runtimeModel)) state.runtimeModel = runtimes[0] ?? null;
          state.voices = null;
          state.jobs = null;
          state.projects = null;
          state.status = "unavailable";
          draw();
          return;
        }
        state.catalogEnvelope = catalogEnvelope;
        state.voices = voices;
        const currentVoices = new Set((voices?.upstream?.voices || []).map(voice => typeof voice === "string" ? voice : voice.filename || voice.name));
        state.voiceBatchSelected = new Set([...state.voiceBatchSelected].filter(name => currentVoices.has(name)));
        state.voiceBatchReview = null;
        state.jobs = jobs;
        state.projects = projects;
        state.status = "ready";
        const models = Object.keys(catalogEnvelope.upstream.models);
        if (!state.model || !models.includes(state.model)) selectModel(models[0]);
        const runtimes = runtimeModels();
        if (!runtimes.includes(state.runtimeModel)) state.runtimeModel = runtimes[0] ?? null;
        loadModelVoices();
        if (state.operationId && !SPEECH_TERMINAL_STATUSES.has(state.operationStatus?.status)) watchOperation(state.operationId);
      }, (error) => {
        state.busy = false;
        state.status = keepRuntime ? "ready" : "error";
        state.error = error;
        draw();
      });
    }

    load();
    return {
      dispose: () => { stopOperationWatch(); lifecycle.dispose(); runtimeStatusLifecycle.dispose(); operationStatusLifecycle.dispose(); speechWorkerPanel?.dispose(); voiceAudition?.dispose(); state.voiceFiles = []; },
      suspend: () => {
        stopOperationWatch();
        speechWorkerPanel?.cancel();
        state.voiceBatchStop = true;
        voiceAudition?.stop();
        lifecycle.suspend();
        runtimeStatusLifecycle.suspend();
        state.runtimeStatusBusy = false;
      },
      resume: () => {
        lifecycle.resume();
        runtimeStatusLifecycle.resume();
        load();
      },
      // Global status is rendered by the shell. This workspace owns its reads,
      // drafts and effects; product pulses must not dispose a pending load.
      onProductState() {}
    };
  };
}

function createOmniRenderer(deps, family) {
  const visual = family === "visual";
  return function renderOmniCreator() {
    const lifecycle = createLifecycle(deps.reportError);
    const operationLifecycle = createLifecycle(deps.reportError);
    const workerStatusLifecycle = createLifecycle(deps.reportError);
    const hardwareLifecycle = createLifecycle(deps.reportError);
    let hardwareRequested=false;
    let mediaPickers=[];
    const clearMediaPickers=()=>{mediaPickers.forEach(p=>p.dispose());mediaPickers=[];};
    const state = {
      status: "loading",
      error: null,
      availability: null,
      records: [],
      engineId: null,
      mediaNames: {}, mediaPickerViews: {}, visualToolsOpen: false,
      workerId: null,
      checkedWorkerStatus: null,
      hostGpus: [],
      gpuDiscoveryFailed:false,
      mode: null,
      schema: null,
      schemaNote: "",
      values: {},
      streaming: false,
      transportOpen: false,
      timeoutSeconds: 7200,
      workerConfirmation: "",
      workerLoadRequestText: "{}",
      workerLoadExpert: false,
      workerLoadOptions: {
        vaeVariant: "", bf16: false, cpuOffload: false, int8: false,
        torchCompile: false, loadLm: false, lmVariant: "", lmDevice: "",
        lmBackend: "pt", loadClap: false, clapVariant: ""
      },
      workerAbortInvocationId: "",
      workerLoras: null,
      workerLoraName: "",
      workerLoraMultiplier: 1,
      workerLoraAdapterFile: "",
      workerLoraAttachConfirmation: "",
      workerLoraDetachName: "",
      workerLoraDetachConfirmation: "",
      assetInventory: null, assetKind: "model", assetName: "", assetSubfolder: "", assetVram: 8192,
      assetFiles: new Set(), assetReview: null, assetOpen: false, assetDelete: "", workerSpawnLora: "",
      workerInstanceId: deps.makeIdentity(`omni-${family}-worker`),
      workerVariantId: null,
      workerPort: "",
      workerPrecision: "auto",
      workerPlacementText: "",
      workerPlacementEnabled: false,
      workerPlacementExpert: false,
      workerPlacementMode: "single",
      workerPrimaryDevice: "",
      workerEligibleDevices: "",
      workerReserveMb: 1024,
      workerAllowCpu: false,
      workerCpuMemoryMb: 0,
      workerRequireAll: false,
      workerTrustRemoteCode: false,
      workerTrustConfirmation: "",
      workerRuntimeOpen: false,
      modelParamsOpen: false,
      workerStartPlan: null,
      workerStartSignature: null,
      miniMaxLoadRequestText: "{}",
      miniMaxLoadOptions: {deviceMode:"auto",gpuIndex:0,gpuUuid:"",bf16:true,cpuOffload:true,cpuMemoryMb:"",reserveMb:256,expert:false},
      miniMaxLoadReview: null,
      plan: null,
      planSignature: null,
      result: null,
      analysisSignature: null,
      operationId: null,
      operationEngineId: null,
      savedGeneration: null,
      operation: null,
      operationBusy: false,
      operationError: null,
      busy: false
    };

    let resourceRetryButton = null;

    const selectedRecord = () => state.records.find((record) => record.definition.engine_id === state.engineId) ?? null;
    const selectedWorkers = () => omniCatalogWorkers(selectedRecord(), state.checkedWorkerStatus);
    let refreshedCancelledWorker = null;
    const genericEngine = () => state.engineId !== "minimax_music3";

    function requestFromSchema() {
      if (!state.schema) throw new TypeError("The selected engine contract is not loaded.");
      const request = {};
      const required = new Set(state.schema.required || []);
      for (const [name, schema] of Object.entries(state.schema.properties || {})) {
        // Older catalogs may still advertise per-request ACE precision.
        // Precision belongs to the worker load, never this generation request.
        if (state.engineId === "ace_step" && name === "bf16") continue;
        if (!required.has(name) && !omniFieldEnabled(name,state.engineId,state.values,state.mode)) continue;
        const value = name === "guidance_interval" ? guidanceInterval(state.values[name]) : schemaInputValue(schema, state.values[name]);
        const empty = value === null || value === "" || (Array.isArray(value) && value.length === 0) ||
          (value && typeof value === "object" && !Array.isArray(value) && Object.keys(value).length === 0);
        if (required.has(name) || !empty) request[name] = value;
      }
      return request;
    }

    function invalidatePlan() {
      if (resourceRetryButton) resourceRetryButton.disabled = true;
      state.plan = null;
      state.planSignature = null;
    }

    function genericGenerationOptions(request) {
      if (!genericEngine()) return { engineId: state.engineId, request };
      if (!state.workerId) throw new TypeError("Choose a worker before checking the request.");
      return {
        engineId: state.engineId,
        workerId: state.workerId,
        mode: state.mode,
        request,
        streaming: state.streaming,
        timeoutSeconds: state.timeoutSeconds
      };
    }

    function workerStartSelection() {
      const placement = normalizeOmniPlacementControls({
        enabled: state.workerPlacementEnabled,
        expert: state.workerPlacementExpert,
        expertText: state.workerPlacementText,
        mode: state.workerPlacementMode,
        primaryDevice: state.workerPrimaryDevice,
        eligibleDevices: state.workerEligibleDevices,
        reserveMb: state.workerReserveMb,
        allowCpu: state.workerAllowCpu,
        cpuMemoryMb: state.workerCpuMemoryMb,
        requireAll: state.workerRequireAll
      });
      if(state.engineId==="ace_step"&&Array.isArray(placement?.eligible_devices)&&placement.eligible_devices.length>1)throw new TypeError("ACE-Step supports one GPU per worker. Remove extra GPU IDs before checking the start.");
      const port = state.workerPort === "" ? null : Number(state.workerPort);
      if (port !== null && (!Number.isSafeInteger(port) || port < 1 || port > 65535)) {
        throw new TypeError("Worker port must be a whole number from 1 through 65535.");
      }
      return {
        engineId: state.engineId,
        instanceId: state.workerInstanceId,
        variantId: state.workerVariantId,
        port,
        placement,
        precision: state.workerPrecision,
        trustRemoteCode: state.workerTrustRemoteCode,
        loraAsset: ["qwen_omni_3b", "qwen_omni_7b", "qwen3_omni", "minicpm_o"].includes(state.engineId) ? state.workerSpawnLora || null : null,
        confirmation: state.workerTrustRemoteCode ? state.workerTrustConfirmation : null
      };
    }

    function workerLoadRequest() {
      return normalizeOmniWorkerLoadOptions(state.engineId, {
        ...state.workerLoadOptions,
        expert: state.workerLoadExpert,
        expertText: state.workerLoadRequestText
      });
    }

    function loadSchema({ preserveValues = false } = {}) {
      const record = selectedRecord();
      if (!record) return;
      const modes = record.definition.operation_modes;
      if (!modes.includes(state.mode) || (state.engineId === "ace_step" && ["lyric2vocal","text2samples"].includes(state.mode))) {
        state.mode = modes.includes("generate") ? "generate" : modes.includes("chat") ? "chat" : modes[0];
      }
      if (!record.definition.placement_modes.includes(state.workerPlacementMode)) {
        state.workerPlacementMode = record.definition.placement_modes.find((mode) => mode !== "manual") ?? "single";
      }
      const workers = omniCatalogWorkers(record);
      if (!workers.some((worker) => worker.workerId === state.workerId)) state.workerId = workers[0]?.workerId ?? null;
      const variants = record.definition.variants;
      const knownContent = record.variant_content || [];
      const selectedContent = knownContent.find(item => item.variant_id === state.workerVariantId);
      if (!variants.some((variant) => variant.variant_id === state.workerVariantId) || selectedContent?.content_present === false) {
        const installedAceCore = record.definition.engine_id === "ace_step" && record.component_status === "installed"
          ? variants.find((variant) => variant.variant_id === "ace-1.5")
          : null;
        const present = variants.find(variant => knownContent.some(item => item.variant_id === variant.variant_id && item.content_present));
        state.workerVariantId = present?.variant_id ?? installedAceCore?.variant_id ??
          variants.find((variant) => variant.default)?.variant_id ?? variants[0]?.variant_id ?? null;
      }
      const previousValues = preserveValues ? { ...state.values } : {};
      state.schema = null;
      state.schemaNote = "";
      state.error = null;
      state.values = previousValues;
      state.streaming = false;
      state.workerConfirmation = "";
      state.workerAbortInvocationId = "";
      state.workerLoras = null;
      state.workerLoraAttachConfirmation = "";
      state.workerLoraDetachName = "";
      state.workerLoraDetachConfirmation = "";
      state.workerStartPlan = null;
      state.workerStartSignature = null;
      state.busy = true;
      invalidatePlan();
      draw();
      const selectedWorker = workers.find(worker => worker.workerId === state.workerId);
      const workerId = state.engineId === "audio_lab" && selectedWorker?.state === "loaded" &&
        ["generate", "generate_ranked", "audio_to_audio", "inpaint", "unconditional"].includes(state.mode)
        ? state.workerId : null;
      lifecycle.run(`${family} engine schema`, (signal) => deps.omniClient.schema(state.engineId, state.mode, { workerId, signal }), (schema) => {
        state.busy = false;
        state.schema = schema;
        if (workerId) state.schemaNote = "Controls match the selected loaded worker. Unsupported options are hidden.";
        if (schema.streaming_supported !== true) state.streaming = false;
        for (const [name, definition] of Object.entries(schema.properties || {})) {
          const previous = previousValues[name];
          const compatible = !Array.isArray(definition.enum) || previous === "" || definition.enum.includes(previous);
          if (!compatible && Object.hasOwn(previousValues, name)) state.schemaNote += ` ${readableName(name)} reset to the engine default because its previous value is unsupported.`;
          state.values[name] = Object.hasOwn(previousValues, name) && compatible ? previous : schemaInitialValue(definition);
        }
        draw();
      }, (error) => {
        state.busy = false;
        state.error = error;
        draw();
      });
    }

    function rememberOperation(value) {
      const operation = value?.operation ?? value;
      if (operation?.capability_id !== OMNI_GENERATE_CAPABILITY_ID ||
          operation.operation_id !== state.operationId || operation.engine_id !== state.operationEngineId) return;
      if (state.operation && operation.revision < state.operation.revision) return;
      state.operation = operation;
      if (["completed", "rejected", "cancelled"].includes(operation.state)) state.savedGeneration = null;
      // YuE2 cancellation stops its synchronous native child. Re-read the
      // worker instead of leaving the catalog's old Loaded label on screen.
      if (operation.state === "cancelled" && operation.engine_id === "yue2" &&
          operation.worker_id === state.workerId && refreshedCancelledWorker !== operation.operation_id) {
        refreshedCancelledWorker = operation.operation_id;
        const workerId = state.workerId;
        state.checkedWorkerStatus = { worker_id: workerId, state: "checking", loaded: null };
        invalidatePlan();
        workerStatusLifecycle.run("YuE2 status after cancellation", signal => deps.omniClient.workerStatus(workerId, { signal }), value => {
          if (state.workerId !== workerId || value.worker_id !== workerId) return;
          state.checkedWorkerStatus = value;
          draw();
        }, error => {
          if (state.workerId !== workerId) return;
          state.checkedWorkerStatus = { worker_id: workerId, state: "unknown", loaded: null };
          state.workerFailure = error;
          draw();
        });
      }
    }

    function generationUnsettled() {
      return Boolean(state.savedGeneration) || ["reserved", "indeterminate"].includes(state.operation?.state);
    }

    function retryableGeneration() {
      const knownResourceWait = state.operation?.state === "reserved" && state.operation.failure_code === "omni.resource_wait";
      if ((state.operation && !knownResourceWait) || !state.savedGeneration ||
          state.savedGeneration.operationId !== state.operationId) return false;
      try {
        return state.savedGeneration.signature === JSON.stringify(genericGenerationOptions(requestFromSchema()));
      } catch { return false; }
    }

    function runGeneration(saved) {
      state.savedGeneration = saved;
      state.operationId = saved.operationId;
      state.operationEngineId = saved.options.engineId;
      state.operationError = null;
      runAction(`${family} generation`, (signal) => deps.omniClient.generate({
        ...saved.options, operationId: saved.operationId, idempotencyKey: saved.idempotencyKey, signal
      }), () => runOperationAction(`${family} operation status`,
        signal => deps.omniClient.operation(saved.operationId, { signal })),
      () => {
        if (state.result === state.plan) state.result = null;
        invalidatePlan();
        draw();
        runOperationAction(`${family} operation status`,
          signal => deps.omniClient.operation(saved.operationId, { signal }));
      });
    }

    function runOperationAction(context, action) {
      if (state.operationBusy || !state.operationId || !operationLifecycle.isActive()) return;
      const operationId = state.operationId;
      const engineId = state.operationEngineId;
      state.operationBusy = true;
      state.operationError = null;
      draw();
      operationLifecycle.run(context, (signal) => action(signal, operationId, engineId), (value) => {
        state.operationBusy = false;
        if (operationId === state.operationId) rememberOperation(value);
        draw();
      }, (error) => {
        state.operationBusy = false;
        if (operationId === state.operationId) state.operationError = error;
        draw();
      });
    }

    function runAction(context, operation, onSuccess = null, onFailure = null) {
      if (state.busy) return;
      state.busy = true;
      state.activeAction = context;
      state.error = null;
      if (context.startsWith("Omni worker ") || context.startsWith("MiniMax runtime ")) state.workerFailure = null;
      draw();
      lifecycle.run(context, operation, (value) => {
        state.busy = false;
        state.activeAction = null;
        state.result = value;
        rememberOperation(value);
        onSuccess?.(value);
        draw();
      }, (error) => {
        state.busy = false;
        state.error = error;
        state.activeAction = null;
        draw();
        onFailure?.(error);
      });
    }

    function renderCustomAssets() {
      const section = element("details", "creator-advanced");
      section.open = state.assetOpen;
      section.addEventListener("toggle", () => { state.assetOpen = section.open; });
      section.append(element("summary", "", "Custom models and adapters"));
      section.append(element("p", "creator-field-help", "Download files in Models > Library, then register a complete snapshot here. Registration shares the downloaded files without loading weights. Stop this engine's workers before registering or removing assets."));
      const refresh = button("Refresh assets", "button secondary");
      refresh.disabled = state.busy;
      refresh.addEventListener("click", () => runAction("Omni asset inventory", signal => deps.omniClient.assets(state.engineId, { signal }), value => {
        state.assetInventory = value; state.assetFiles = new Set(); state.assetReview = null;
        if (!value.kinds.includes(state.assetKind)) state.assetKind = value.kinds[0];
      }));
      section.append(refresh, Object.assign(element("a", "button secondary", "Download models"), { href: "#/models/library" }));
      const inventory = state.assetInventory?.engine_id === state.engineId ? state.assetInventory : null;
      if (!inventory) return section;
      const grid = element("div", "creator-form-grid two");
      const kind = element("select", "creator-input"); kind.name = "assetKind";
      inventory.kinds.forEach(value => kind.append(new Option(readableName(value), value)));
      kind.value = state.assetKind;
      const kindField = fieldShell("Asset type"); kindField.append(kind); grid.append(kindField);
      const review = button("Review registration", "button secondary");
      const register = button("Register asset", "button primary");
      const invalidate = () => { state.assetReview = null; register.disabled = true; };
      const addInput = (label, key, help, type = "text") => {
        const shell = fieldShell(label, help); const input = element("input", "creator-input");
        input.name = key; input.type = type; input.value = state[key]; input.disabled = state.busy;
        if (type === "number") { input.min = "1"; input.max = "1048576"; input.step = "1"; }
        input.addEventListener("input", () => { state[key] = type === "number" ? Number(input.value) : input.value.trim(); invalidate(); });
        shell.append(input); grid.append(shell);
      };
      kind.disabled = state.busy;
      kind.addEventListener("change", () => { state.assetKind = kind.value; invalidate(); draw(); });
      addInput("Asset name", "assetName", "Lowercase letters, numbers, dots, underscores or hyphens; up to 64 characters. Creates custom:<name>.");
      addInput("Repository subfolder", "assetSubfolder", "Optional folder containing the model's configuration and weights. Select only files within this folder.");
      if (state.assetKind === "model") addInput("Estimated VRAM (MiB)", "assetVram", "Used for placement admission. Enter the model's expected memory requirement; registration does not measure it.", "number");
      section.append(grid);
      const filesField = fieldShell("Downloaded snapshot files", "Choose the configuration, weights and tokenizer from the same repository version. Missing files can prevent loading. Adding a model does not mean it has passed compatibility checks.");
      const files = element("select", "creator-input"); files.name = "assetFiles"; files.multiple = true; files.size = Math.min(8, Math.max(3, inventory.available.length)); files.disabled = state.busy;
      inventory.available.forEach((row, index) => {
        if (row.binding?.kind !== "huggingface_file") return;
        const option = new Option(`${row.repository_id} | ${row.revision.slice(0, 8)} | ${row.filename}`, String(index));
        option.selected = state.assetFiles.has(index); files.append(option);
      });
      files.addEventListener("change", () => { state.assetFiles = new Set([...files.selectedOptions].map(option => Number(option.value))); invalidate(); });
      filesField.append(files); section.append(filesField);
      if (inventory.has_more) section.append(element("p", "creator-field-help", "The shared inventory exceeds this 512-file view. Register only when all required snapshot files are present."));
      const request = () => ({ kind: state.assetKind, name: state.assetName, subfolder: state.assetSubfolder,
        files: [...state.assetFiles].map(index => inventory.available[index].binding),
        ...(state.assetKind === "model" ? { estimated_vram_mb: state.assetVram } : {}) });
      review.disabled = state.busy;
      register.disabled = state.busy || !state.assetReview;
      review.addEventListener("click", () => {
        const selected = request();
        runAction("Omni asset review", signal => deps.omniClient.registerAsset(state.engineId, selected, { signal }), value => {
          state.assetReview = { signature: JSON.stringify(selected), request: selected };
          deps.notify(`Ready to register ${value.asset.identity}: ${value.asset.files.length} files. Weights will be verified during registration.`);
        });
      });
      register.addEventListener("click", () => {
        if (!state.assetReview || JSON.stringify(request()) !== state.assetReview.signature) return;
        runAction("Omni asset registration", signal => deps.omniClient.registerAsset(state.engineId, state.assetReview.request, { dryRun: false, signal }), () => {
          state.assetReview = null; state.assetInventory = null; state.workerStartPlan = null; load();
        });
      });
      const actions = element("div", "creator-actions"); actions.append(review, register); section.append(actions);
      inventory.assets.forEach(asset => {
        const row = element("div", "creator-settings-group");
        row.append(element("strong", "", `${readableName(asset.kind)} | ${asset.identity}`), element("p", "creator-field-help", `${asset.file_count} files | ${asset.present ? "Registered" : "Files need attention"}. Use this identity in the model, VAE, LM, CLAP or LoRA controls.`));
        const remove = button(state.assetDelete === `${asset.kind}:${asset.name}` ? "Confirm removal" : "Remove registration", "button secondary");
        remove.disabled = state.busy;
        remove.addEventListener("click", () => {
          const identity = `${asset.kind}:${asset.name}`;
          if (state.assetDelete !== identity) { state.assetDelete = identity; draw(); return; }
          runAction("Omni asset removal", signal => deps.omniClient.removeAsset(state.engineId, asset.kind, asset.name, { signal }), () => {
            state.assetDelete = ""; state.assetInventory = null; state.workerStartPlan = null; load();
          });
        });
        row.append(remove); section.append(row);
      });
      return section;
    }

    function renderRuntimeControls() {
      const runtime = element("details", "creator-advanced");
      runtime.id = "creator-engine-runtime";
      runtime.open = state.workerRuntimeOpen;
      runtime.addEventListener("toggle", () => {
        state.workerRuntimeOpen = runtime.open;
      });
      runtime.append(element("summary", "", "Engine runtime and worker lifecycle"));
      if (!genericEngine()) {
        runtime.append(element("p", "creator-empty-copy", "MiniMax runs one model at a time and requires an NVIDIA GPU. Unload it before changing placement. CPU offload supplements the GPU; it is not a CPU-only mode."));
        const loadField = element("section", "creator-settings-group");
        const guided = element("div", "creator-form-grid two");
        const options = state.miniMaxLoadOptions;
        const deviceField = fieldShell("GPU selection", "Automatic uses the GPU with the most free VRAM. CUDA indices start at 0.");
        const device = element("select", "creator-input"); device.name = "minimax_device_mode";
        for (const [id,label] of [["auto","Automatic"],["index","CUDA index"],["uuid","GPU UUID"]]) device.append(new Option(label,id));
        device.value = options.deviceMode; deviceField.append(device);
        const gpuField = fieldShell("GPU index", "0 is the first CUDA GPU; 1 is the second. Availability is checked when loading.");
        const gpu = element("input", "creator-input"); gpu.type = "number"; gpu.min = "0"; gpu.max = "63"; gpu.step = "1";
        gpu.name = "minimax_gpu_index"; gpu.value = options.gpuIndex; gpuField.append(gpu); gpuField.hidden = options.deviceMode !== "index";
        const uuidField = fieldShell("GPU UUID", "Stable NVIDIA identifier beginning GPU-. Copy it from the system GPU inventory.");
        const uuid = element("input", "creator-input"); uuid.name = "minimax_gpu_uuid"; uuid.value = options.gpuUuid;
        uuidField.append(uuid); uuidField.hidden = options.deviceMode !== "uuid";
        guided.append(deviceField,gpuField,uuidField);
        const controls = [];
        for (const [key,label,help] of [["bf16","BF16 precision","Enabled by default. Disable for FP32, which needs substantially more memory."],["cpuOffload","CPU offload","Enabled by default. Reduces VRAM use at the cost of transfers and host RAM."]]) {
          const field = fieldShell(label,help), input = element("input","creator-checkbox"); input.type = "checkbox"; input.checked = options[key]; input.name = `minimax_${key}`;
          field.append(input); guided.append(field); controls.push([input,key,"boolean"]);
        }
        for (const [key,label,help,max] of [["cpuMemoryMb","CPU memory estimate (MiB)","Leave blank for the installed model and precision estimate, including loading memory. A smaller override is refused. This is an estimate, not a hard RAM cap.",1048576],["reserveMb","GPU reserve (MiB)","Leave this VRAM free for the display and other work. Default 256 MiB.",65536]]) {
          const field = fieldShell(label,help), input = element("input","creator-input"); input.type="number"; input.min="0"; input.max=String(max); input.step="1"; input.value=options[key]; input.name=`minimax_${key}`;
          field.append(input); guided.append(field); controls.push([input,key,"number"]);
        }
        const expert = element("details", "creator-advanced"); expert.append(element("summary","","Expert load options"));
        const expertLabel = element("label","creator-check"), expertToggle = element("input","creator-checkbox"); expertToggle.type="checkbox"; expertToggle.checked=options.expert;
        expertLabel.append(expertToggle,element("span","","Use JSON instead of guided settings"));
        const loadRequest = element("textarea", "creator-input creator-code-editor compact");
        loadRequest.rows = 5;
        loadRequest.spellcheck = false;
        loadRequest.value = state.miniMaxLoadRequestText;
        loadRequest.disabled = state.busy || !options.expert;
        expert.append(expertLabel,loadRequest); loadField.append(guided,expert);
        const confirmationField = fieldShell("Unload confirmation", "Type unload:minimax_music3");
        const confirmation = element("input", "creator-input");
        confirmation.value = state.workerConfirmation;
        confirmation.disabled = state.busy;
        confirmationField.append(confirmation);
        const actions = element("div", "creator-actions");
        const status = button("Runtime status", "button secondary");
        const review = button("Review load", "button secondary");
        const loadRuntime = button("Load runtime", "button secondary");
        const unloadRuntime = button("Unload runtime", "button danger");
        status.disabled = state.busy;
        review.disabled = state.busy;
        loadRuntime.disabled = state.busy || !state.miniMaxLoadReview;
        const reviewText = element("p","creator-empty-copy"); reviewText.setAttribute("role","status");
        const showReview = () => {
          const request = state.miniMaxLoadReview;
          reviewText.textContent = request ? `Reviewed: ${request.device || "automatic GPU"}; ${request.bf16 ?? true ? "BF16" : "alternative precision"}; CPU offload ${request.cpu_offload ?? true ? "on" : "off"}; CPU estimate ${request.cpu_memory_mb === undefined ? "automatic from installed content and precision" : `${request.cpu_memory_mb} MiB`}; GPU reserve ${request.reserve_mb ?? 256} MiB. Live resource admission happens on Load.` : "Review these settings before loading. Changes require a new review.";
        };
        const changed = () => { state.miniMaxLoadReview = null; loadRuntime.disabled = true; showReview(); };
        const syncEnabled = () => { guided.querySelectorAll("input,select").forEach(input => { input.disabled = state.busy || options.expert; }); loadRequest.disabled = state.busy || !options.expert; expertToggle.disabled = state.busy; };
        device.addEventListener("change",()=>{ options.deviceMode=device.value; gpuField.hidden=device.value!=="index"; uuidField.hidden=device.value!=="uuid"; changed(); });
        gpu.addEventListener("input",()=>{ options.gpuIndex=gpu.value; changed(); });
        uuid.addEventListener("input",()=>{ options.gpuUuid=uuid.value; changed(); });
        for (const [input,key,type] of controls) input.addEventListener(type === "boolean" ? "change" : "input",()=>{ options[key]=type === "boolean" ? input.checked : input.value; changed(); });
        expertToggle.addEventListener("change",()=>{ options.expert=expertToggle.checked; changed(); syncEnabled(); });
        loadRequest.addEventListener("input",()=>{ state.miniMaxLoadRequestText=loadRequest.value; changed(); });
        syncEnabled(); showReview();
        unloadRuntime.disabled = state.busy || confirmation.value !== "unload:minimax_music3";
        confirmation.addEventListener("input", () => {
          state.workerConfirmation = confirmation.value;
          unloadRuntime.disabled = state.busy || confirmation.value !== "unload:minimax_music3";
        });
        status.addEventListener("click", () => runAction("MiniMax runtime status", (signal) => deps.omniClient.miniMaxRuntimeStatus({ signal })));
        review.addEventListener("click", () => {
          try {
            state.miniMaxLoadReview = normalizeMiniMaxLoadOptions({...options,expertText:state.miniMaxLoadRequestText});
            loadRuntime.disabled = state.busy; showReview();
          } catch (error) {
            state.error = error;
            draw();
          }
        });
        loadRuntime.addEventListener("click", () => {
          if (!state.miniMaxLoadReview) return;
          const request = {...state.miniMaxLoadReview};
          state.miniMaxLoadReview = null;
          runAction("MiniMax runtime load", (signal) => deps.omniClient.loadMiniMax({ request, signal }), load);
        });
        unloadRuntime.addEventListener("click", () => runAction("MiniMax runtime unload", (signal) => deps.omniClient.unloadMiniMax({
          confirmation: state.workerConfirmation,
          signal
        }), load, error => load({ workerFailure: error })));
        actions.append(status, review, loadRuntime, unloadRuntime);
        runtime.append(loadField, reviewText, confirmationField, actions);
        return runtime;
      }

      const record = selectedRecord();
      const worker = selectedWorkers().find((item) => item.workerId === state.workerId) ?? null;
      runtime.append(element("p", "creator-empty-copy", worker
        ? `Selected worker is ${readableName(worker.state)}. Confirm the specific action below before loading or stopping it.`
        : !record ? "Checking worker start availability..."
          : record.generic_worker_supervision_available
            ? "No worker running. Check the start settings below, then choose Start worker. Load the model after it starts."
            : "Worker start is unavailable for this engine in the current runtime."));
      if(worker && state.checkedWorkerStatus?.worker_id === worker.workerId) {
        const status=state.checkedWorkerStatus;
        const name=record.definition.variants.find(variant=>variant.variant_id === status.variant_id)?.display_name || status.variant_id;
        runtime.append(element("p","creator-empty-copy",`Worker variant: ${name}. Last checked: ${status.loaded === true ? "Loaded" : status.loaded === false ? "Not loaded" : "Load status unavailable"}. This is separate from the new-worker settings below.`));
      } else if(worker)runtime.append(element("p","creator-empty-copy","Refresh worker status to see its variant. Operation support is checked again when you run."));
      const confirmationField = fieldShell(
        "Worker confirmation",
        worker ? `Type load:${worker.workerId}, unload:${worker.workerId}, or stop:${worker.workerId} for that exact action.` : "Select a catalog worker first."
      );
      const confirmation = element("input", "creator-input");
      confirmation.value = state.workerConfirmation;
      confirmation.disabled = state.busy || !worker;
      confirmationField.append(confirmation);
      confirmationField.hidden = !worker;
      const loadRequestField = element("section", "creator-settings-group");
      loadRequestField.hidden = !worker;
      loadRequestField.append(
        element("strong", "", "Worker load options"),
        element("p", "creator-empty-copy", state.engineId === "ace_step"
          ? "ACE-Step exposes its exact bounded VAE, precision/offload, compile, and optional LM controls."
          : state.engineId === "audio_lab"
            ? "Audio Lab has VAE settings and optional CLAP audio guidance."
            : state.engineId === "yue2"
              ? "Choose composition and sound adapters, and whether to keep model stages cached between requests. Changes take effect after unload and reload."
            : "This worker uses the default load settings.")
      );
      const typedLoadGrid = element("div", "creator-form-grid two");
      const addLoadText = (label, key, help = "Optional path-free catalog identifier.") => {
        const shell = fieldShell(label, help);
        const control = element("input", "creator-input");
        control.value = state.workerLoadOptions[key];
        control.disabled = state.busy || !worker;
        control.addEventListener("input", () => { state.workerLoadOptions[key] = control.value.trim(); });
        shell.append(control); typedLoadGrid.append(shell);
      };
      const addLoadCheck = (label, key, help = "") => {
        const shell = fieldShell(label, help);
        const row = element("label", "creator-check");
        const control = element("input", "creator-checkbox"); control.type = "checkbox";
        control.checked = state.workerLoadOptions[key]; control.disabled = state.busy || !worker;
        control.addEventListener("change", () => { state.workerLoadOptions[key] = control.checked; });
        row.append(control, element("span", "", label)); shell.append(row); typedLoadGrid.append(shell);
      };
      if (state.engineId === "ace_step" || state.engineId === "audio_lab") addLoadText("VAE variant", "vaeVariant");
      if (state.engineId === "ace_step") {
        addLoadCheck("Use BF16", "bf16", "Experimental on the current ACE image. Keep off for reliable FP32 output.");
        addLoadCheck("CPU offload", "cpuOffload");
        addLoadCheck("INT8", "int8");
        addLoadCheck("Torch compile", "torchCompile");
        addLoadCheck("Load language model", "loadLm", "Choose a language-model variant.");
        addLoadText("LM variant", "lmVariant");
        addLoadText("LM device", "lmDevice", "Optional worker-visible device identifier.");
        const backendField = fieldShell("LM backend", "The worker contract accepts pt or vllm.");
        const backend = element("select", "creator-input");
        ["pt", "vllm"].forEach((value) => backend.append(new Option(value, value)));
        backend.value = state.workerLoadOptions.lmBackend;
        backend.disabled = state.busy || !worker;
        backend.addEventListener("change", () => { state.workerLoadOptions.lmBackend = backend.value; });
        backendField.append(backend); typedLoadGrid.append(backendField);
      } else if (state.engineId === "audio_lab") {
        addLoadCheck("Load CLAP", "loadClap", "Choose a CLAP variant.");
        addLoadText("CLAP variant", "clapVariant");
      } else if (state.engineId === "yue2") {
        if (state.workerLoadOptions.cacheStages === undefined) state.workerLoadOptions.cacheStages = true;
        addLoadCheck("Keep model stages cached", "cacheStages", "Faster repeated requests, with more memory held until unload. Turn off to release stage memory after each request.");
        for (const [key, label, choices, scaleKey] of [
          ["arAdapter", "Composition adapter", [["none", "Original composition model"], ["instrumental", "Mothersuperior instrumental"]], "arScale"],
          ["narAdapter", "Sound adapter", [["none", "Original sound model"], ["real-audio-v9", "Mothersuperior real-audio v9"]], "narScale"]
        ]) {
          const shell = fieldShell(label, "Install the optional adapter pack first. Changing adapters requires unload and reload.");
          const select = element("select", "creator-input");
          choices.forEach(([id, title]) => select.append(new Option(title, id)));
          select.value = state.workerLoadOptions[key] ?? "none";
          select.disabled = state.busy || !worker;
          select.addEventListener("change", () => { state.workerLoadOptions[key] = select.value; });
          shell.append(select); typedLoadGrid.append(shell);
          const strength = fieldShell(label + " strength", key === "narAdapter" ? "0 disables it. Full projection replacements stay unscaled at any nonzero strength." : "0 disables it; 1 uses the author's default strength.");
          const control = element("input", "creator-input"); control.type = "number"; control.min = "0"; control.max = "2"; control.step = "0.05";
          control.value = String(state.workerLoadOptions[scaleKey] ?? 1); control.disabled = state.busy || !worker;
          control.addEventListener("input", () => { state.workerLoadOptions[scaleKey] = Number(control.value); });
          strength.append(control); typedLoadGrid.append(strength);
        }
      }
      typedLoadGrid.hidden = state.workerLoadExpert;
      if (typedLoadGrid.children.length) loadRequestField.append(typedLoadGrid);
      const expertLoad = element("details", "creator-advanced");
      expertLoad.open = state.workerLoadExpert;
      expertLoad.append(element("summary", "", "Expert load request JSON"));
      const expertLabel = element("label", "creator-check");
      const expertToggle = element("input", "creator-checkbox"); expertToggle.type = "checkbox"; expertToggle.checked = state.workerLoadExpert;
      expertLabel.append(expertToggle, element("span", "", "Use expert JSON instead of guided controls"));
      const loadRequest = element("textarea", "creator-input creator-code-editor compact");
      loadRequest.rows = 5; loadRequest.spellcheck = false; loadRequest.value = state.workerLoadRequestText;
      loadRequest.setAttribute("aria-label", "Expert load request JSON");
      loadRequest.disabled = state.busy || !worker || !state.workerLoadExpert;
      loadRequest.addEventListener("input", () => { state.workerLoadRequestText = loadRequest.value; });
      expertToggle.addEventListener("change", () => {
        state.workerLoadExpert = expertToggle.checked;
        typedLoadGrid.hidden = expertToggle.checked;
        loadRequest.disabled = state.busy || !worker || !expertToggle.checked;
      });
      expertLoad.append(expertLabel, loadRequest);
      loadRequestField.append(expertLoad);
      const workerActions = element("div", "creator-actions");
      const workerStatus = button("Refresh worker status", "button secondary");
      const loadWorker = button("Load worker", "button secondary");
      const unloadWorker = button("Unload worker", "button secondary");
      const stopWorker = button("Stop worker", "button danger");
      workerStatus.disabled = state.busy || !worker;
      const updateWorkerButtons = () => {
        loadWorker.disabled = state.busy || !worker?.supportsLoad || confirmation.value !== `load:${worker?.workerId}`;
        unloadWorker.disabled = state.busy || !worker?.supportsUnload || confirmation.value !== `unload:${worker?.workerId}`;
        stopWorker.disabled = state.busy || !worker?.supportsStop || confirmation.value !== `stop:${worker?.workerId}`;
      };
      confirmation.addEventListener("input", () => {
        state.workerConfirmation = confirmation.value;
        updateWorkerButtons();
      });
      updateWorkerButtons();
      workerStatus.addEventListener("click", () => runAction("Omni worker status", (signal) => deps.omniClient.workerStatus(worker.workerId, { signal }), (value) => {
        state.checkedWorkerStatus=value.worker_id === worker.workerId ? value : null;
        state.workerAbortInvocationId = typeof value.active_invocation?.invocation_id === "string" ? value.active_invocation.invocation_id : "";
      }));
      loadWorker.addEventListener("click", () => {
        try {
          const request = workerLoadRequest();
          runAction("Omni worker load", (signal) => deps.omniClient.loadWorker(worker.workerId, {
            request,
            confirmation: state.workerConfirmation,
            signal
          }), load, error => load({ workerFailure: error }));
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      unloadWorker.addEventListener("click", () => runAction("Omni worker unload", (signal) => deps.omniClient.unloadWorker(worker.workerId, {
        confirmation: state.workerConfirmation,
        signal
      }), load, error => load({ workerFailure: error })));
      stopWorker.addEventListener("click", () => runAction("Omni worker stop", (signal) => deps.omniClient.stopWorker(worker.workerId, {
        confirmation: state.workerConfirmation,
        signal
      }), load, error => load({ workerFailure: error })));
      workerActions.append(workerStatus, loadWorker, unloadWorker, stopWorker);
      workerActions.hidden = !worker;
      runtime.append(confirmationField, loadRequestField, workerActions);

      if (record?.definition.supports_cancellation) {
        const abortPanel = element("section", "creator-inline-editor");
        abortPanel.hidden = !worker;
        abortPanel.append(
          element("strong", "", "Cancel this request"),
          element("p", "creator-empty-copy", "Refresh to find the worker’s current request, or enter its request ID. Cancelling a request does not stop the worker itself.")
        );
        const invocationField = fieldShell("Invocation ID", "The backend rejects a stale or non-active identity.");
        const invocation = element("input", "creator-input");
        invocation.value = state.workerAbortInvocationId;
        invocation.maxLength = 64;
        invocation.disabled = state.busy || !worker;
        const abort = button("Abort exact invocation", "button danger");
        abort.disabled = state.busy || !worker || !invocation.value.trim();
        invocation.addEventListener("input", () => {
          state.workerAbortInvocationId = invocation.value.trim();
          abort.disabled = state.busy || !worker || !state.workerAbortInvocationId;
        });
        abort.addEventListener("click", () => runAction("Cancel this Omni request", (signal) => deps.omniClient.abortWorker(
          worker.workerId,
          state.workerAbortInvocationId,
          { signal }
        ), () => { state.workerAbortInvocationId = ""; }));
        invocationField.append(invocation);
        abortPanel.append(invocationField, abort);
        runtime.append(abortPanel);
      }

      if (state.engineId === "ace_step") {
        const loraPanel = element("section", "creator-inline-editor");
        loraPanel.hidden = !worker;
        loraPanel.append(
          element("strong", "", "ACE-Step LoRA stack"),
          element("p", "creator-empty-copy", "These controls use this loaded worker and installed LoRA adapters. They do not find or install new adapters.")
        );
        const listLoras = button("Refresh attached LoRAs", "button secondary");
        listLoras.disabled = state.busy || !worker || worker.state !== "loaded";
        listLoras.addEventListener("click", () => runAction("ACE-Step LoRA list", (signal) => deps.omniClient.workerLoras(worker.workerId, { signal }), (value) => {
          state.workerLoras = value;
          if (!value.loras.some((item) => item.name === state.workerLoraDetachName)) state.workerLoraDetachName = value.loras[0]?.name ?? "";
          state.workerLoraDetachConfirmation = "";
        }));
        loraPanel.append(listLoras);
        if (state.workerLoras) {
          const attached = element("div", "creator-card-list");
          state.workerLoras.loras.forEach((item) => {
            const card = element("article", "creator-record-card");
            card.append(
              element("strong", "", item.name),
              statusChip(`Multiplier ${item.multiplier}`),
              element("p", "creator-empty-copy", item.adapter_file ? `Adapter ${item.adapter_file}` : "Default installed adapter")
            );
            attached.append(card);
          });
          if (!state.workerLoras.loras.length) attached.append(element("p", "creator-empty-copy", "No LoRA is attached to this worker."));
          loraPanel.append(attached);
        }
        const attachGrid = element("div", "creator-form-grid two");
        const nameField = fieldShell("Installed LoRA name", "A named installed pack entry, optionally prefixed custom:.");
        const name = element("input", "creator-input"); name.value = state.workerLoraName; name.maxLength = 128;
        const multiplierField = fieldShell("Multiplier", "Finite value from -2 through 2.");
        const multiplier = element("input", "creator-input"); multiplier.type = "number"; multiplier.min = "-2"; multiplier.max = "2"; multiplier.step = "0.05"; multiplier.value = String(state.workerLoraMultiplier);
        const adapterField = fieldShell("Adapter safetensors", "If the installed LoRA has multiple adapters, enter the adapter’s filename.");
        const adapter = element("input", "creator-input"); adapter.value = state.workerLoraAdapterFile; adapter.maxLength = 200;
        const attachConfirmationField = fieldShell("Attach confirmation", `Type attach-lora:${worker?.workerId ?? "worker"}:<name>`);
        const attachConfirmation = element("input", "creator-input"); attachConfirmation.value = state.workerLoraAttachConfirmation;
        const attach = button("Attach installed LoRA", "button primary");
        const updateAttach = () => {
          const expected = worker && state.workerLoraName ? `attach-lora:${worker.workerId}:${state.workerLoraName}` : null;
          attach.disabled = state.busy || worker?.state !== "loaded" || expected === null || state.workerLoraAttachConfirmation !== expected;
        };
        name.addEventListener("input", () => { state.workerLoraName = name.value.trim(); updateAttach(); });
        multiplier.addEventListener("input", () => { state.workerLoraMultiplier = Number(multiplier.value); });
        adapter.addEventListener("input", () => { state.workerLoraAdapterFile = adapter.value.trim(); });
        attachConfirmation.addEventListener("input", () => { state.workerLoraAttachConfirmation = attachConfirmation.value; updateAttach(); });
        [name, multiplier, adapter, attachConfirmation].forEach((control) => { control.disabled = state.busy || !worker; });
        updateAttach();
        attach.addEventListener("click", () => runAction("ACE-Step LoRA attachment", (signal) => deps.omniClient.attachWorkerLora(worker.workerId, {
          name: state.workerLoraName,
          multiplier: state.workerLoraMultiplier,
          adapterFile: state.workerLoraAdapterFile || null,
          confirmation: state.workerLoraAttachConfirmation,
          signal
        }), (value) => {
          state.workerLoras = value;
          state.workerLoraAttachConfirmation = "";
        }));
        nameField.append(name); multiplierField.append(multiplier); adapterField.append(adapter); attachConfirmationField.append(attachConfirmation);
        attachGrid.append(nameField, multiplierField, adapterField, attachConfirmationField);
        loraPanel.append(attachGrid, attach);

        if (state.workerLoras?.loras?.length) {
          const detachGrid = element("div", "creator-form-grid two");
          const selectedField = fieldShell("Attached LoRA", "Only adapters reported by this worker are listed.");
          const selected = element("select", "creator-input");
          state.workerLoras.loras.forEach((item) => selected.append(new Option(item.name, item.name)));
          selected.value = state.workerLoraDetachName || state.workerLoras.loras[0].name;
          state.workerLoraDetachName = selected.value;
          const detachConfirmationField = fieldShell("Detach confirmation", `Type detach-lora:${worker.workerId}:${state.workerLoraDetachName}`);
          const detachConfirmation = element("input", "creator-input"); detachConfirmation.value = state.workerLoraDetachConfirmation;
          const detach = button("Detach exact LoRA", "button danger");
          const updateDetach = () => {
            detach.disabled = state.busy || worker.state !== "loaded" || state.workerLoraDetachConfirmation !== `detach-lora:${worker.workerId}:${state.workerLoraDetachName}`;
          };
          selected.addEventListener("change", () => { state.workerLoraDetachName = selected.value; state.workerLoraDetachConfirmation = ""; detachConfirmation.value = ""; updateDetach(); });
          detachConfirmation.addEventListener("input", () => { state.workerLoraDetachConfirmation = detachConfirmation.value; updateDetach(); });
          selected.disabled = state.busy; detachConfirmation.disabled = state.busy; updateDetach();
          detach.addEventListener("click", () => runAction("ACE-Step LoRA detachment", (signal) => deps.omniClient.detachWorkerLora(worker.workerId, {
            name: state.workerLoraDetachName,
            confirmation: state.workerLoraDetachConfirmation,
            signal
          }), (value) => {
            state.workerLoras = value;
            state.workerLoraDetachName = value.loras[0]?.name ?? "";
            state.workerLoraDetachConfirmation = "";
          }));
          selectedField.append(selected); detachConfirmationField.append(detachConfirmation);
          detachGrid.append(selectedField, detachConfirmationField);
          loraPanel.append(detachGrid, detach);
        }
        runtime.append(loraPanel);
      }

      if (!record?.generic_worker_supervision_available) {
        if (record) runtime.append(element("p", "inline-notice", "Worker start is unavailable for this engine in the current runtime."));
        return runtime;
      }

      runtime.append(element("strong", "", "Start a private worker"));
      if (["ace_step", "audio_lab", "qwen_omni_3b", "qwen_omni_7b", "qwen3_omni", "minicpm_o"].includes(state.engineId)) runtime.append(renderCustomAssets());
      const startGrid = element("div", "creator-form-grid two");
      const instanceField = fieldShell("Instance ID", "Stable path-free identity for this private worker.");
      const instanceInput = element("input", "creator-input");
      instanceInput.value = state.workerInstanceId;
      instanceField.append(instanceInput);
      const variantField = fieldShell("Variant", "Exact engine variant from the catalog.");
      const variant = element("select", "creator-input");
      record.definition.variants.forEach((item) => {
        const content = (record.variant_content || []).find(value => value.variant_id === item.variant_id);
        const unavailable = (record.variant_content_errors || []).some(value => value.variant_id === item.variant_id);
        const contentLabel = unavailable ? " — model files not checked" : content?.content_present === false ? " — model files missing" : "";
        variant.append(new Option(item.display_name + contentLabel, item.variant_id));
      });
      variant.value = state.workerVariantId || "";
      variantField.append(variant);
      const portField = fieldShell("Private port", "Optional; blank delegates safe port allocation to Agent Rocko.");
      const port = element("input", "creator-input");
      port.type = "number";
      port.min = "1";
      port.max = "65535";
      port.value = state.workerPort;
      portField.append(port);
      const precisionField = fieldShell("Precision", "Exact worker-start precision.");
      if (state.engineId === "yue2") precisionField.append(element("p", "creator-field-help", "This initial YuE2 profile uses one CUDA GPU and reserves at least 16 GiB of VRAM and system RAM (20 GiB VRAM for BF16). Smaller GPU profiles and CPU execution are not yet qualified."));
      const precision = element("select", "creator-input");
      (state.engineId === "yue2" ? ["auto"] : ["auto", "fp16", "bf16", "fp32"]).forEach((item) => precision.append(new Option(item === "auto" && state.engineId === "yue2" ? "From selected GGUF model" : item, item)));
      if (state.engineId === "yue2") state.workerPrecision = "auto";
      precision.value = state.workerPrecision;
      precisionField.append(precision);
      const placementField = element("section", "creator-settings-group");
      placementField.append(
        element("strong", "", "Worker placement"),
        element("p", "creator-empty-copy", record.definition.engine_id === "ace_step"
          ? "ACE-Step currently uses one GPU. Choose Single or Auto with one eligible GPU; bounded CPU offload is available. Multi-GPU and component maps are unsupported by this loader. Checking placement does not load the model."
          : `This ${readableName(record.definition.placement_family)} engine supports ${record.definition.placement_modes.map(readableName).join(", ")}. Checking placement does not load the model.`)
      );
      const placementEnabledLabel = element("label", "creator-check");
      const placementEnabled = element("input", "creator-checkbox"); placementEnabled.type = "checkbox"; placementEnabled.checked = state.workerPlacementEnabled;
      placementEnabledLabel.append(placementEnabled, element("span", "", "Override the engine's default placement"));
      placementField.append(placementEnabledLabel);
      const guidedPlacement = element("div", "creator-form-grid two");
      const guidedModes = record.definition.placement_modes.filter((value) => value !== "manual");
      if (!guidedModes.length) state.workerPlacementExpert = true;
      const modeField = fieldShell("Placement mode", "Manual module/component maps remain in Expert JSON.");
      const placementMode = element("select", "creator-input");
      guidedModes.forEach((value) => placementMode.append(new Option(readableName(value), value)));
      if (guidedModes.length && !guidedModes.includes(state.workerPlacementMode)) state.workerPlacementMode = guidedModes[0];
      placementMode.value = state.workerPlacementMode;
      modeField.append(placementMode);
      const primaryField = fieldShell("Primary device", "Automatic lets Agent Rocko choose. Detected GPU names are shown here; device IDs are available below.");
      const primary = element(state.hostGpus.length ? "select" : "input", "creator-input");
      const gpuLabel=gpu=>state.hostGpus.filter(other=>other.name===gpu.name).length>1?`${gpu.name} · ${gpu.id.slice(-8)}`:gpu.name;
      if(state.hostGpus.length) {
        primary.append(new Option("Automatic",""),new Option("CPU","cpu"));
        state.hostGpus.forEach(gpu=>{const option=new Option(gpuLabel(gpu),gpu.id);option.title=gpu.id;primary.append(option);});
        if(state.workerPrimaryDevice && state.workerPrimaryDevice!=="cpu" && !state.hostGpus.some(gpu=>gpu.id===state.workerPrimaryDevice))primary.append(new Option(`Saved device: ${state.workerPrimaryDevice}`,state.workerPrimaryDevice));
      }
      primary.value = state.workerPrimaryDevice;
      primaryField.append(primary);
      const eligibleField = element("fieldset","creator-field");
      eligibleField.append(element("legend","creator-field-label","GPUs allowed for this worker"),element("p","creator-field-help","Leave all unchecked for automatic selection. Up to 16 devices; ACE-Step currently supports one GPU per worker."));
      const eligible = element("input", "creator-input"); eligible.value = state.workerEligibleDevices;
      const exactDevices=element("details","creator-advanced");exactDevices.append(element("summary","","Device IDs (advanced)"));
      const exactField=fieldShell("Eligible GPU identities","Optional comma/space-separated exact GPU IDs. Use this if discovery is unavailable, or for saved cuda:N aliases.");exactField.append(eligible);exactDevices.append(exactField);
      const gpuChecks=[];
      const selectedDevices=()=>new Set(eligible.value.split(/[\s,]+/).filter(Boolean));
      const unreportedDevices=()=>[...selectedDevices()].filter(id=>!state.hostGpus.some(gpu=>gpu.id===id));
      const gpuLimit=["ace_step", "yue2"].includes(record.definition.engine_id)?1:16;
      for(const gpu of state.hostGpus) {
        const label=element("label","creator-check"),check=element("input","creator-checkbox");check.type="checkbox";check.checked=selectedDevices().has(gpu.id);check.title=gpu.id;
        const caption=gpuLabel(gpu);check.setAttribute("aria-label",caption);label.append(check,element("span","",caption));eligibleField.append(label);gpuChecks.push({check,id:gpu.id});
        check.addEventListener("change",()=>{const ids=selectedDevices();if(check.checked)ids.add(gpu.id);else ids.delete(gpu.id);eligible.value=[...ids].join(", ");state.workerEligibleDevices=eligible.value;updatePlacementVisibility();invalidateWorkerStart();});
      }
      if(!state.hostGpus.length||unreportedDevices().length)exactDevices.open=true;
      eligibleField.append(exactDevices);
      const deviceNotice=element("p","creator-field-help");eligibleField.append(deviceNotice);
      const reserveField = fieldShell("GPU headroom (MiB)", "VRAM kept free on each selected GPU. The remaining budget is reserved for the worker.");
      const reserve = element("input", "creator-input"); reserve.type = "number"; reserve.min = "0"; reserve.max = "1048576"; reserve.step = "1"; reserve.value = String(state.workerReserveMb);
      reserveField.append(reserve);
      const cpuField = fieldShell("CPU placement/offload", "Set a system RAM limit.");
      const cpuLabel = element("label", "creator-check");
      const allowCpu = element("input", "creator-checkbox"); allowCpu.type = "checkbox"; allowCpu.checked = state.workerAllowCpu;
      cpuLabel.append(allowCpu, element("span", "", "Allow bounded CPU memory")); cpuField.append(cpuLabel);
      const cpuBudgetField = fieldShell("CPU memory budget (MiB)", "Must be positive when CPU is selected or allowed.");
      const cpuBudget = element("input", "creator-input"); cpuBudget.type = "number"; cpuBudget.min = "0"; cpuBudget.max = "1048576"; cpuBudget.step = "1"; cpuBudget.value = String(state.workerCpuMemoryMb);
      if (state.engineId === "yue2") {
        state.workerCpuMemoryMb = Math.max(16384, Number(state.workerCpuMemoryMb) || 0);
        cpuBudget.min = "16384"; cpuBudget.value = String(state.workerCpuMemoryMb);
      }
      cpuBudgetField.append(cpuBudget);
      const requireAllField = fieldShell("Auto placement policy", "Use every eligible GPU instead of stopping when the estimate fits.");
      const requireAllLabel = element("label", "creator-check");
      const requireAll = element("input", "creator-checkbox"); requireAll.type = "checkbox"; requireAll.checked = state.workerRequireAll;
      requireAllLabel.append(requireAll, element("span", "", "Require all eligible GPUs")); requireAllField.append(requireAllLabel);
      guidedPlacement.append(modeField, primaryField, eligibleField, reserveField, cpuField, cpuBudgetField, requireAllField);
      const expertPlacement = element("details", "creator-advanced"); expertPlacement.open = state.workerPlacementExpert;
      expertPlacement.append(element("summary", "", "Expert placement JSON"));
      const expertPlacementLabel = element("label", "creator-check");
      const expertPlacementToggle = element("input", "creator-checkbox"); expertPlacementToggle.type = "checkbox"; expertPlacementToggle.checked = state.workerPlacementExpert;
      expertPlacementLabel.append(expertPlacementToggle, element("span", "", "Use expert JSON instead of guided placement"));
      const placement = element("textarea", "creator-input creator-code-editor compact");
      placement.rows = 7; placement.spellcheck = false; placement.value = state.workerPlacementText;
      expertPlacement.append(expertPlacementLabel, placement);
      const updatePlacementVisibility = () => {
        placementEnabled.disabled = state.busy;
        expertPlacementToggle.disabled = state.busy || !state.workerPlacementEnabled;
        guidedPlacement.hidden = !state.workerPlacementEnabled || state.workerPlacementExpert;
        expertPlacement.hidden = !state.workerPlacementEnabled;
        placement.disabled = state.busy || !state.workerPlacementEnabled || !state.workerPlacementExpert;
        [placementMode, primary, eligible, reserve, allowCpu, cpuBudget, requireAll].forEach((control) => {
          control.disabled = state.busy || !state.workerPlacementEnabled || state.workerPlacementExpert;
        });
        const selected=selectedDevices();
        gpuChecks.forEach(({check,id})=>{check.checked=selected.has(id);check.disabled=state.busy||!state.workerPlacementEnabled||state.workerPlacementExpert||(!check.checked&&selected.size>=gpuLimit);});
        const unknown=unreportedDevices();
        if(unknown.length)exactDevices.open=true;
        deviceNotice.textContent=selected.size>gpuLimit?`This engine supports up to ${gpuLimit} GPU${gpuLimit===1?"":"s"} per worker. Remove extra IDs above.`:
          unknown.length?`Also selected: ${unknown.join(", ")}. These IDs were not matched to detected GPUs; remove or replace them in Device IDs above if needed.`:
          state.gpuDiscoveryFailed?"GPU names are unavailable. Enter device IDs above, or refresh this page to try again.":"";
      };
      updatePlacementVisibility();
      placementField.append(guidedPlacement, expertPlacement);
      const trustField = fieldShell("Remote model code", "Allows code from the model repository to run. Type the confirmation shown below to enable it for this start.");
      const trustLabel = element("label", "creator-check");
      const trust = element("input", "creator-checkbox");
      trust.type = "checkbox";
      trust.checked = state.workerTrustRemoteCode;
      trustLabel.append(trust, element("span", "", "Allow remote code for this start"));
      const trustConfirmation = element("input", "creator-input");
      trustConfirmation.setAttribute("aria-label", "Remote model code confirmation");
      trustConfirmation.placeholder = `trust-remote-code:${state.engineId}:${state.workerInstanceId}`;
      trustConfirmation.value = state.workerTrustConfirmation;
      trustConfirmation.disabled = !state.workerTrustRemoteCode;
      trustField.append(trustLabel, trustConfirmation);
      startGrid.append(instanceField, variantField, portField, precisionField, placementField, trustField);
      runtime.append(startGrid);
      const startActions = element("div", "creator-actions");
      const analyzeStart = button("Check worker start", "button secondary");
      const startWorker = button("Start worker", "button primary");
      const invalidateWorkerStart = () => {
        state.workerStartPlan = null;
        state.workerStartSignature = null;
        startWorker.disabled = true;
      };
      placementEnabled.addEventListener("change", () => { state.workerPlacementEnabled = placementEnabled.checked; updatePlacementVisibility(); invalidateWorkerStart(); });
      placementMode.addEventListener("change", () => { state.workerPlacementMode = placementMode.value; invalidateWorkerStart(); });
      primary.addEventListener("input", () => { state.workerPrimaryDevice = primary.value.trim(); invalidateWorkerStart(); });
      eligible.addEventListener("input", () => { state.workerEligibleDevices = eligible.value; updatePlacementVisibility();invalidateWorkerStart(); });
      reserve.addEventListener("input", () => { state.workerReserveMb = Number(reserve.value); invalidateWorkerStart(); });
      allowCpu.addEventListener("change", () => { state.workerAllowCpu = allowCpu.checked; invalidateWorkerStart(); });
      cpuBudget.addEventListener("input", () => { state.workerCpuMemoryMb = Number(cpuBudget.value); invalidateWorkerStart(); });
      requireAll.addEventListener("change", () => { state.workerRequireAll = requireAll.checked; invalidateWorkerStart(); });
      expertPlacementToggle.addEventListener("change", () => { state.workerPlacementExpert = expertPlacementToggle.checked; updatePlacementVisibility(); invalidateWorkerStart(); });
      instanceInput.addEventListener("input", () => {
        state.workerInstanceId = instanceInput.value;
        trustConfirmation.placeholder = `trust-remote-code:${state.engineId}:${state.workerInstanceId}`;
        invalidateWorkerStart();
      });
      variant.addEventListener("change", () => { state.workerVariantId = variant.value; invalidateWorkerStart(); });
      port.addEventListener("input", () => { state.workerPort = port.value; invalidateWorkerStart(); });
      precision.addEventListener("change", () => { state.workerPrecision = precision.value; invalidateWorkerStart(); });
      placement.addEventListener("input", () => { state.workerPlacementText = placement.value; invalidateWorkerStart(); });
      trust.addEventListener("change", () => {
        state.workerTrustRemoteCode = trust.checked;
        trustConfirmation.disabled = !trust.checked;
        invalidateWorkerStart();
      });
      trustConfirmation.addEventListener("input", () => { state.workerTrustConfirmation = trustConfirmation.value; invalidateWorkerStart(); });
      analyzeStart.disabled = state.busy;
      const trustReady = !state.workerTrustRemoteCode ||
        state.workerTrustConfirmation === `trust-remote-code:${state.engineId}:${state.workerInstanceId}`;
      startWorker.disabled = state.busy || !state.workerStartPlan?.worker_start_ready || !trustReady;
      analyzeStart.addEventListener("click", () => {
        try {
          const selection = workerStartSelection();
          const signature = JSON.stringify(selection);
          runAction("Omni worker start analysis", (signal) => deps.omniClient.analyzeWorkerStart({
            engineId: selection.engineId,
            variantId: selection.variantId,
            placement: selection.placement,
            signal
          }), (plan) => {
            state.workerStartPlan = plan;
            state.workerStartSignature = signature;
          });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      startWorker.addEventListener("click", () => {
        try {
          const selection = workerStartSelection();
          if (JSON.stringify(selection) !== state.workerStartSignature || !state.workerStartPlan?.worker_start_ready) {
            throw new TypeError("Worker start settings changed or are not ready. Check them again before starting.");
          }
          runAction("Omni worker start", (signal) => deps.omniClient.startWorker({ ...selection, signal }), load, error => load({ workerFailure: error }));
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      if (["qwen_omni_3b", "qwen_omni_7b", "qwen3_omni", "minicpm_o"].includes(state.engineId)) {
        const shell = fieldShell("Startup LoRA", "Optional registered custom:<name>. Applied when this worker loads; stop and restart to change it.");
        const lora = element("input", "creator-input"); lora.value = state.workerSpawnLora; lora.disabled = state.busy;
        lora.addEventListener("input", () => { state.workerSpawnLora = lora.value.trim(); invalidateWorkerStart(); });
        shell.append(lora); runtime.append(shell);
      }
      startActions.append(analyzeStart, startWorker);
      runtime.append(startActions);
      return runtime;
    }

    function draw() {
      if (!lifecycle.isActive()) return;
      const panel = deps.panel();
      const priorTools=panel.querySelector?.('[data-omni-specialist]');
      if(priorTools)state.visualToolsOpen=priorTools.open;
      clearMediaPickers();
      panel.replaceChildren();
      const stack = element("div", "creator-workspace-stack");
      stack.append(header(
        family === "text" ? "Specialist Text" : visual ? "Image & Video Studio" : "Music & Audio Studio",
        family === "text"
          ? "Choose an Omni text engine, then use its request settings."
          : visual
            ? "Choose a visual engine, then check its supported operation and inputs."
            : "Create and edit music, speech, and sound with your chosen engine.",
        [
          { label: visual ? `${state.records.length} tools · ${state.records.filter(record=>record.component_status==="installed"&&record.definition.operation_modes.includes("generate")).length} ready image engines` : `${state.records.length} ${state.records.length === 1 ? "engine" : "engines"}` }
        ]
      ));
      if (state.workerFailure) stack.append(element("p", "inline-error", state.workerFailure.message || String(state.workerFailure)));
      if (state.status === "loading") {
        stack.append(loadingPanel("Loading creative engines…"));
        labelCreatorFields(stack); panel.append(stack);
        return;
      }
      if (state.status === "unavailable") {
        const readiness = element("section", "panel creator-readiness-panel");
        readiness.dataset.omniReadiness = "unavailable";
        readiness.append(
          element("span", "panel-kicker", "OMNI READINESS"),
          element("h3", "", "Omni generation runtime is unavailable."),
          element("p", "inline-error", state.availability.reason),
          element("p", "creator-empty-copy", "No Omni catalog, schema, model-load, or generation action was requested."),
          element("small", "", state.availability.discoveryReason)
        );
        stack.append(readiness);
        labelCreatorFields(stack); panel.append(stack);
        return;
      }
      if (state.status === "error") {
        stack.append(errorPanel(state.error, load, "Image and specialist tools could not be loaded."));
        labelCreatorFields(stack); panel.append(stack);
        return;
      }

      const layout = element("div", "creator-editor-layout");
      const form = element("section", "panel creator-form-panel");
      form.append(element("span", "panel-kicker", family === "text" ? "TEXT REQUEST" : visual ? "VISUAL REQUEST" : "AUDIO REQUEST"));
      const selectors = element("div", "creator-form-grid two");
      const engineField = fieldShell("Engine", "Choose an engine. Set it up in Models if needed.");
      const engineSelect = element("select", "creator-input");
      state.records.forEach((record) => {
        const label = `${record.definition.display_name} · ${record.component_status === "absent" ? "Not installed" : readableName(record.component_status)}`;
        engineSelect.append(new Option(label, record.definition.engine_id));
      });
      engineSelect.value = state.engineId;
      engineSelect.disabled = state.busy;
      engineSelect.addEventListener("change", () => {
        state.engineId = engineSelect.value;
        state.mode = null;
        state.modelParamsOpen = false;
        loadSchema();
      });
      engineField.append(engineSelect);

      const modeField = fieldShell("Operation", "Choose what this engine will do.");
      const modeSelect = element("select", "creator-input");
      (selectedRecord()?.definition.operation_modes ?? []).forEach((mode) => {
        const unavailable=state.engineId === "ace_step" && ["lyric2vocal","text2samples"].includes(mode);
        const option=new Option(OMNI_MODE_LABELS[mode] || readableName(mode),mode);option.disabled=unavailable;
        if (unavailable) option.title="The upstream LoRA weights for this operation have not been released.";
        modeSelect.append(option);
      });
      modeSelect.value = state.mode;
      modeSelect.disabled = state.busy;
      modeSelect.addEventListener("change", () => {
        state.mode = modeSelect.value;
        state.modelParamsOpen = false;
        loadSchema();
      });
      modeField.append(modeSelect);
      selectors.append(engineField, modeField);
      if (genericEngine()) {
        const workerField = fieldShell("Worker", "Choose a running worker for this engine.");
        const workerSelect = element("select", "creator-input");
        const workers = selectedWorkers();
        if (!workers.length) workerSelect.append(new Option("No worker running", ""));
        workers.forEach((worker,index) => {
          const option=new Option(`${selectedRecord().definition.display_name}${workers.length>1?` · worker ${index+1}`:""} · ${readableName(worker.state)}`,worker.workerId);
          option.title=`Worker ID: ${worker.workerId}`;workerSelect.append(option);
        });
        workerSelect.value = state.workerId || "";
        workerSelect.disabled = state.busy || !workers.length;
        workerSelect.addEventListener("change", () => {
          state.workerId = workerSelect.value || null;
          state.checkedWorkerStatus=null;
          state.workerConfirmation = "";
          state.workerAbortInvocationId = "";
          state.workerLoras = null;
          state.workerLoraAttachConfirmation = "";
          state.workerLoraDetachName = "";
          state.workerLoraDetachConfirmation = "";
          invalidatePlan();
          if (state.engineId === "audio_lab") loadSchema({ preserveValues: true });
          else draw();
        });
        workerField.append(workerSelect);
        selectors.append(workerField);
      }
      form.append(selectors);
      if (state.schemaNote) {
        const note = element("p", "creator-empty-copy", state.schemaNote);
        note.setAttribute("role", "status");
        form.append(note);
      }

      const record = selectedRecord();
      if (record) {
        const truth = element("div", "creator-truth-row");
        const installed = record.component_status === "installed";
        truth.append(statusChip(record.runtime_ready ? "Worker ready" : installed ? "No worker running" : "Setup needed",
          record.runtime_ready ? "ready" : "warning"));
        if (!record.runtime_ready) {
          if (installed && record.generic_worker_supervision_available) {
            const openWorkerControls = button("Open worker controls", "button secondary");
            openWorkerControls.addEventListener("click", () => {
              state.workerRuntimeOpen = true;
              draw();
              panel.querySelector("#creator-engine-runtime")?.scrollIntoView({ block: "start" });
            });
            truth.append(openWorkerControls);
          } else {
            truth.append(Object.assign(element("a", "button secondary", "Set up in Models"), { href: "#/models/install" }));
          }
        }
        const technical = element("details", "creator-advanced");
        technical.append(element("summary", "", "Engine details"),
          statusChip(readableName(record.definition.confidence)),
          statusChip(readableName(record.definition.placement_family)),
          statusChip(record.definition.dependency_policy === "shared_python" ? "Shared Python" : "Compatibility review")
        );
        form.append(truth, technical);
        if (record.definition.engine_id === "anygpt") {
          form.append(element("p", "inline-notice", "AnyGPT currently accepts text chat only. Audio, image, and video inputs are unavailable."));
        }
        if (record.definition.engine_id === "minicpm_o") {
          form.append(element("p", "inline-notice", "MiniCPM-o currently offers image and audio input in Chat, plus Speech output. Video input is unavailable."));
        }
      }

      if (state.schema) {
        const required = new Set(state.schema.required || []);
        const acePrimary = state.engineId === "ace_step"
          ? new Set(["query", "instrumental", "prompt", "lyrics", "duration_s", "n", "batch_size"]) : null;
        const fields = element("div", "creator-form-grid");
        const advancedFields = element("div", "creator-form-grid");
        const advanced = element("details", "creator-advanced");
        advanced.open = state.modelParamsOpen;
        advanced.append(element("summary", "", acePrimary ? "More sound controls" : "Advanced model settings"));
        advanced.addEventListener("toggle", () => { state.modelParamsOpen = advanced.open; });
        const entries = Object.entries(state.schema.properties || {})
          .filter(([name,schema]) => (state.engineId !== "ace_step" || name !== "bf16") &&
            schema.enum?.length !== 1 && !(schema.minimum !== undefined && schema.minimum === schema.maximum));
        const primary = (name) => ["text", "prompt", "query"].includes(name);
        entries.sort(([left], [right]) => Number(primary(right)) - Number(primary(left)));
        entries.forEach(([name, schema]) => {
          if (name === "score_worker_id") {
            const scorerField = fieldShell("CLAP scoring worker *", "Choose an Audio Lab worker with CLAP loaded. Stable Audio is not required for scoring.");
            const scorerSelect = element("select", "creator-input");
            scorerSelect.name = name;
            scorerSelect.required = true;
            scorerSelect.setAttribute("aria-label", "CLAP scoring worker");
            const scorers = omniCatalogWorkers(state.records.find(item => item.definition.engine_id === "audio_lab"))
              .filter(worker => ["loaded", "busy"].includes(worker.state));
            scorerSelect.append(new Option(scorers.length ? "Choose scoring worker" : "Load an Audio Lab scorer first", ""));
            scorers.forEach(worker => scorerSelect.append(new Option(worker.workerId, worker.workerId)));
            scorerSelect.value = state.values[name] || "";
            scorerSelect.disabled = state.busy || !scorers.length;
            scorerSelect.addEventListener("change", () => { state.values[name] = scorerSelect.value; invalidatePlan(); });
            scorerField.append(scorerSelect);
            fields.append(scorerField);
            return;
          }
          const fieldDisabled=state.busy||(!required.has(name)&&!omniFieldEnabled(name,state.engineId,state.values,state.mode));
          const control = renderSchemaControl(name, schema, state.values[name], (value) => {
            state.values[name] = value;
            invalidatePlan();
            if (["thinking","dcw_enabled","enable_normalization"].includes(name)) draw();
          }, required.has(name), (fieldName,fieldLabel,input)=>{
            const family=fieldName.includes("audio")?"audio":fieldName.includes("image")?"image":fieldName.includes("video")?"video":"all";
            const picker=createMediaPicker({artifactClient:deps.artifactClient,family,label:fieldLabel,
              disabled:fieldDisabled,viewState:state.mediaPickerViews[fieldName]??=( {} ),selectedName:state.mediaNames[state.values[fieldName]] || (state.values[fieldName]?"Saved Media item":""),
              onSelect:(artifact,name)=>{if(state.busy||(!required.has(fieldName)&&!omniFieldEnabled(fieldName,state.engineId,state.values,state.mode)))return;input.value=artifact.artifact_id;state.values[fieldName]=artifact.artifact_id;
                state.mediaNames[artifact.artifact_id]=name;invalidatePlan();}});
            mediaPickers.push(picker);return picker;
          });
          control.querySelectorAll("input,select,textarea").forEach(input => { input.disabled = state.busy || (!required.has(name) && !omniFieldEnabled(name,state.engineId,state.values,state.mode)); });
          if ((name === "model_params" && schema.type === "object" && !required.has(name)) ||
              (acePrimary && !required.has(name) && !acePrimary.has(name))) {
            advancedFields.append(control);
          } else {
            fields.append(control);
          }
        });
        form.append(fields);
        if (advancedFields.children.length) {
          advanced.append(advancedFields);
          form.append(advanced);
        }
        if (genericEngine()) {
          const transport = element("details", "creator-advanced");
          transport.open = state.transportOpen;
          transport.addEventListener("toggle", () => { state.transportOpen = transport.open; });
          transport.append(element("summary", "", "Streaming and request timeout"));
          const transportGrid = element("div", "creator-form-grid two");
          const streamField = fieldShell("Streaming response", state.schema.streaming_supported
            ? "Request the engine's existing streaming transport."
            : "This engine contract does not support streaming.");
          const streamLabel = element("label", "creator-check");
          const stream = element("input", "creator-checkbox");
          stream.type = "checkbox";
          stream.checked = state.streaming;
          stream.disabled = state.busy || state.schema.streaming_supported !== true;
          stream.addEventListener("change", () => {
            state.streaming = stream.checked;
            invalidatePlan();
          });
          streamLabel.append(stream, element("span", "", "Enable streaming"));
          streamField.append(streamLabel);
          const timeoutField = fieldShell("Timeout seconds", "Optional generic-worker execution timeout from 1 through 7200 seconds.");
          const timeout = element("input", "creator-input");
          timeout.type = "number";
          timeout.min = "1";
          timeout.max = "7200";
          timeout.step = "1";
          timeout.value = state.timeoutSeconds ?? "";
          timeout.disabled = state.busy;
          timeout.addEventListener("input", () => {
            state.timeoutSeconds = timeout.value === "" ? null : Number(timeout.value);
            invalidatePlan();
          });
          timeoutField.append(timeout);
          transportGrid.append(streamField, timeoutField);
          transport.append(transportGrid);
          form.append(transport);
        }
      } else if (state.busy) {
        form.append(element("p", "creator-empty-copy", "Loading this engine's request contract…"));
      }

      form.append(renderRuntimeControls());

      const actions = element("div", "creator-actions");
      const check = button(state.busy ? "Working…" : "Check request", "button secondary");
      const textOnlyAudio = ["plan", "create_sample", "format_sample", "understand", "analyze_audio", "clap_score"].includes(state.mode);
      const generate = button(state.mode === "chat" ? "Chat" : state.mode === "speech" ? "Create speech" :
        textOnlyAudio ? "Run analysis / planning" : state.mode === "vae_encode" ? "Encode audio" :
          family === "text" ? "Run text" : visual ? "Create media" : "Create audio", "button primary");
      const planReady = state.plan?.status === "planned" &&
        (state.plan.worker_loaded === true || state.plan.runtime_ready === true) &&
        state.plan.scorer_loaded !== false;
      check.disabled = state.busy || !state.schema || (genericEngine() && !state.workerId);
      const unsettled = generationUnsettled();
      generate.disabled = state.busy || state.operationBusy || !planReady || unsettled;
      check.addEventListener("click", () => {
        try {
          const request = requestFromSchema();
          const options = genericGenerationOptions(request);
          const signature = JSON.stringify(options);
          runAction(`${family} generation dry run`, (signal) => deps.omniClient.dryRun({
            ...options,
            signal
          }), (value) => {
            state.plan = value;
            state.planSignature = signature;
          });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      generate.addEventListener("click", () => {
        try {
          const request = requestFromSchema();
          const options = genericGenerationOptions(request);
          const signature = JSON.stringify(options);
          if (signature !== state.planSignature || !planReady) throw new TypeError("Load the engine and check this request again before running it.");
          if (state.busy || state.operationBusy || generationUnsettled()) {
            throw new TypeError("Settle or cancel the saved request before starting another.");
          }
          state.operation = null;
          runGeneration({ options: JSON.parse(signature), signature,
            operationId: deps.makeIdentity(`omni-${family}-operation`),
            idempotencyKey: deps.makeIdentity(`omni-${family}-idempotency`) });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      actions.append(check, generate);
      form.append(actions);

      const inspector = element("aside", "panel creator-inspector");

      const failedOutcome = ["failed", "error", "interrupted"].includes(state.operation?.state);
      if (state.error || state.operationError || state.operationBusy ||
          state.operation?.state === "indeterminate" || failedOutcome) {
        const feedback = element("div", "creator-action-feedback");
        feedback.setAttribute("role", "status");
        if (state.error) feedback.append(element("p", "inline-error", state.error.message || String(state.error)));
        if (state.operationError) feedback.append(element("p", "inline-error", `Status check failed: ${state.operationError.message || String(state.operationError)}`));
        if (state.operationBusy) {
          feedback.append(element("p", "inline-notice", "Checking request status…"));
        } else if (state.operation?.state === "indeterminate") {
          feedback.append(element("p", "inline-notice", "Result not confirmed. Recover before retrying."));
        } else if (failedOutcome) {
          feedback.append(element("p", "inline-notice", "Request failed. View status for details."));
        }
        if (state.operationId) {
          const viewStatus = button("View status", "button secondary");
          viewStatus.addEventListener("click", () => inspector.scrollIntoView?.({ behavior: "smooth", block: "start" }));
          feedback.append(viewStatus);
        }
        form.append(feedback);
      }
      inspector.append(element("span", "panel-kicker", "REQUEST & STATUS"));
      if (state.busy) {
        const pending = element("p", "creator-runtime-status", `${readableName(state.activeAction || "Updating engine")} in progress...`);
        pending.setAttribute("role", "status");
        pending.setAttribute("aria-busy", "true");
        inspector.append(pending);
      }
      if (state.error) inspector.append(element("p", "inline-error", state.error.message || String(state.error)));
      const diagnostics = [
        ["Error code", state.error?.code],
        ["Request ID", state.error?.requestId],
        ["Operation ID", state.operationId],
        ["Outcome code", state.operation?.failure_code],
        ["Status error", state.operationError?.code],
        ["Status request", state.operationError?.requestId]
      ].filter(([, value]) => typeof value === "string" && value);
      if ((state.error || state.operation?.failure_code || state.operationError) && diagnostics.length) {
        const details = element("details", "creator-advanced");
        const pre = element("pre", "creator-json compact");
        pre.textContent = diagnostics.map(([label, value]) => `${label}: ${value}`).join("\n");
        details.append(element("summary", "", "Technical details"), pre);
        inspector.append(details);
      }
      if (state.result) {
        const pre = element("pre", "creator-json");
        pre.textContent = codeValue(state.result);
        if (state.result === state.plan) {
          inspector.append(statusChip(planReady ? "Ready to run" :
            state.plan.status === "planned" ? "Engine not loaded" : readableName(state.plan.status),
          planReady ? "ready" : "warning"));
          if (state.plan.status === "planned" && !planReady) {
            inspector.append(element("p", "inline-notice", "Load this engine, then check the request again."));
          }
          const details = element("details", "creator-advanced");
          details.append(element("summary", "", "Check details"), pre);
          inspector.append(details);
        } else if (family === "audio" && Array.isArray(state.result.candidates) && state.result.candidates.length > 0) {
          inspector.append(statusChip("Saved audio candidates", "ready"));
          if (state.result.scoring_failed) inspector.append(element("p", "inline-notice", "Scoring incomplete. Listen to the saved candidates before choosing."));
          if (state.result.cancelled) inspector.append(element("p", "inline-notice", "Cancelled; these candidates were saved before cancellation."));
          inspector.append(element("p", "creator-empty-copy", "Similarity scores help compare candidates; they are not a quality review."));
          for (const candidate of state.result.candidates) {
            const artifact = candidate.artifact;
            if (!artifact) continue;
            const row = element("div", "creator-result-candidate");
            const scored = !candidate.score_failed && typeof candidate.score === "number" && Number.isFinite(candidate.score);
            const title = `Candidate ${candidate.candidate_index}${candidate.best && scored ? " - Top score" : ""}`;
            row.append(element("h3", "", title));
            const duration = Number(candidate.technical?.duration_seconds);
            row.append(element("p", "creator-empty-copy", [
              scored ? `Similarity ${candidate.score.toFixed(3)}` : "Unscored",
              Number.isFinite(duration) && duration > 0 ? `${duration.toFixed(2)} s` : null
            ].filter(Boolean).join(" / ")));
            row.append(element("code", "creator-result-artifact-id", artifact.artifact_id || ""));
            if (artifact.artifact_id && artifact.media_type?.startsWith("audio/") && typeof deps.navigate === "function") {
              const open = button(`Open candidate ${candidate.candidate_index}`, "button secondary");
              open.addEventListener("click", () => deps.navigate("media", "player", { artifactId: artifact.artifact_id }));
              row.append(open);
            }
            inspector.append(row);
          }
          const details = element("details", "creator-advanced");
          details.append(element("summary", "", "Result details"), pre);
          inspector.append(details);
        } else if (family === "audio" && Array.isArray(state.result.artifacts) && state.result.artifacts.length > 0) {
          const artifact = state.result.artifacts.find(item => item.media_type?.startsWith("audio/")) ?? state.result.artifacts[0];
          const isAudio = typeof artifact.media_type === "string" && artifact.media_type.startsWith("audio/");
          const metadata = state.result.artifact_technical_facts?.[artifact.artifact_id] || artifact.metadata || {};
          const duration = Number(metadata.duration_seconds);
          const facts = [
            Number.isFinite(duration) && duration > 0 ? `${duration.toFixed(2)} s` : null,
            artifact.media_type || "audio"
          ].filter(Boolean);
          inspector.append(statusChip(isAudio ? "Audio created" : "Output saved", "ready"));
          for (const warning of (state.result.output?.warnings ?? []).filter(item => typeof item === "string").slice(0, 8)) {
            inspector.append(element("p", "inline-notice", warning));
          }
          inspector.append(element("p", "creator-empty-copy", facts.join(" · ")));
          inspector.append(element("code", "creator-result-artifact-id", artifact.artifact_id || ""));
          if (isAudio && artifact.artifact_id && typeof deps.navigate === "function") {
            const open = button("Open audio", "button secondary");
            open.addEventListener("click", () => deps.navigate("media", "player", { artifactId: artifact.artifact_id }));
            inspector.append(open);
          }
          if (!isAudio && artifact.artifact_id && typeof deps.navigate === "function") {
            const open = button(artifact.media_type === "text/vnd.abc" ? "Open score" : "Open saved output", "button secondary");
            open.addEventListener("click", () => deps.navigate("media", "player", { artifactId: artifact.artifact_id }));
            inspector.append(open);
          }
          if (typeof deps.navigate === "function") {
            for (const saved of state.result.artifacts.filter(item => item !== artifact)) {
              const title = saved.media_type === "text/vnd.abc" ? "Open score" : saved.media_type === "application/json" ? "Open saved music tokens" : "Open saved output";
              const open = button(title, "button secondary");
              open.addEventListener("click", () => deps.navigate("media", "player", { artifactId: saved.artifact_id }));
              inspector.append(open);
            }
          }
          const details = element("details", "creator-advanced");
          details.append(element("summary", "", "Result details"), pre);
          inspector.append(details);
        } else {
          inspector.append(pre);
        }
      } else {
        inspector.append(element("p", "creator-empty-copy", "Set the request fields, then check them before running the engine."));
      }
      if (state.operationId) {
        const operation = state.operation;
        const status = operation?.state;
        const resourceWait = status === "reserved" && operation?.failure_code === "omni.resource_wait";
        const statusText = state.operationBusy ? "Checking status" : resourceWait ? "Waiting for system resources; nothing started" : status === "reserved" ? "Running" : status === "indeterminate"
          ? "Result not confirmed. Recover before retrying." : status ? readableName(status) :
            state.error ? "Request failed; status not confirmed" : "Status not yet checked";
        const statusLine = element("p", "inline-notice", `${statusText}${operation?.failure_code ? ` · ${operation.failure_code}` : ""}`);
        statusLine.setAttribute("role", "status");
        inspector.append(statusLine);
        if (state.operationError) inspector.append(element("p", "inline-error", state.operationError.message || String(state.operationError)));
        const operationActions = element("div", "creator-actions");
        const refresh = button("Refresh status", "button secondary");
        const recover = button("Recover", "button secondary");
        const cancel = button("Cancel", "button danger");
        refresh.disabled = state.operationBusy;
        recover.disabled = state.operationBusy || status !== "indeterminate";
        // The exact request identity exists before its long generation reply.
        // Let the server reconcile cancellation; do not require a manual read first.
        const pendingGeneration = !status && state.busy && state.activeAction === `${family} generation`;
        cancel.disabled = state.operationBusy || (status !== "reserved" && !pendingGeneration);
        refresh.addEventListener("click", () => runOperationAction(`${family} operation status`, (signal, id) => deps.omniClient.operation(id, { signal })));
        recover.addEventListener("click", () => runOperationAction(`${family} operation recovery`, (signal, id) => deps.omniClient.recover(id, { signal })));
        cancel.addEventListener("click", () => runOperationAction(`${family} operation cancellation`, (signal, id, engineId) => deps.omniClient.cancel(id, engineId, { signal })));
        operationActions.append(refresh, recover, cancel);
        if ((resourceWait || !operation) && state.savedGeneration) {
          const retry = button("Retry saved request", "button secondary");
          resourceRetryButton = retry;
          retry.disabled = state.busy || state.operationBusy || !retryableGeneration();
          retry.addEventListener("click", () => {
            if (!state.busy && !state.operationBusy && retryableGeneration()) runGeneration(state.savedGeneration);
          });
          operationActions.append(retry);
          inspector.append(element("p", "creator-empty-copy",
            resourceWait
            ? "Retry uses the same checked settings and request identity. Restore those settings, or cancel this request before starting a changed one."
            : "Retry uses the original checked settings and request identity. Restore those settings to retry, or refresh status before deciding what to do next."));
        }
        inspector.append(operationActions);
        if (state.savedGeneration && !operation && !state.operationBusy && !pendingGeneration) {
          inspector.append(element("p", "inline-notice",
            "The saved request has no confirmed outcome. Refresh its status, or explicitly retry the same saved request. Retry may start the original request if it was never accepted; it does not start a replacement."));
        }
      }
      if (!state.busy) inspector.append(element("p", "inline-notice", "Review the settings, then check and run your request."));
      layout.append(form, inspector);
      const installedGenerator=state.records.some(record=>record.component_status==="installed"&&record.definition.operation_modes.includes("generate"));
      if(visual&&!installedGenerator) {
        const setup=element("section","panel creator-readiness-panel");
        setup.append(element("h3","","Choose how to create an image or video"),element("p","", "For ComfyUI, open Workflows to choose models and run an image or video workflow. Other visual tools are available below; none is selected as a ready image generator."));
        const actions=element("div","creator-actions");
        const workflows=button("Open Comfy workflows","button primary");workflows.addEventListener("click",()=>deps.navigate("create","workflows"));
        const install=button("Set up an image engine","button secondary");install.addEventListener("click",()=>deps.navigate("models","install"));
        actions.append(workflows,install);setup.append(actions);
        const specialist=element("details","creator-advanced");specialist.dataset.omniSpecialist="true";specialist.open=state.visualToolsOpen;specialist.addEventListener("toggle",()=>{if(specialist.isConnected)state.visualToolsOpen=specialist.open;});specialist.append(element("summary","","Other image, video and media-chat tools"),layout);
        stack.append(setup,specialist);
      } else stack.append(layout);
      labelCreatorFields(stack); panel.append(stack);
    }

    function load({ workerFailure = null } = {}) {
      state.workerFailure = workerFailure;
      state.checkedWorkerStatus=null;
      state.status = "loading";
      state.error = null;
      draw();
      if(deps.applicationClient&&!hardwareRequested) {
        hardwareRequested=true;
        hardwareLifecycle.run("Creative GPU names",signal=>deps.applicationClient.invoke("/resources?action=hardware",{readOnly:true,timeoutMs:5000,signal}),value=>{
          const hardware=readSetupHardware(value);state.hostGpus=hardware.gpu.devices;state.gpuDiscoveryFailed=hardware.gpu.state!=="available";
          const focused=document.activeElement;
          if(!(deps.panel().contains?.(focused)&&focused?.matches?.("input,select,textarea,[contenteditable=true]")))draw();
        },()=>{hardwareRequested=false;state.gpuDiscoveryFailed=true;const focused=document.activeElement;
          if(!(deps.panel().contains?.(focused)&&focused?.matches?.("input,select,textarea,[contenteditable=true]")))draw();});
      }
      lifecycle.run(`${family} engine catalog`, (signal) => loadOmniWorkspaceData(
        deps.apiClient,
        deps.omniClient,
        signal
      ), ({ availability, catalog }) => {
        state.availability = availability;
        if (!availability.available) {
          state.records = [];
          state.engineId = null;
          state.workerId = null;
          state.mode = null;
          state.schema = null;
          state.status = "unavailable";
          draw();
          return;
        }
        state.records = filterOmniEngines(catalog.engines, family);
        state.status = "ready";
        if (!state.records.length) {
          state.error = new Error(`No ${family} engines are present in the current catalog.`);
          state.status = "error";
          draw();
          return;
        }
        const sameOperation = state.records.some((record) =>
          record.definition.engine_id === state.engineId && record.definition.operation_modes.includes(state.mode));
        if (!state.records.some((record) => record.definition.engine_id === state.engineId)) {
          const best=state.records.find(record=>record.component_status==="installed"&&record.definition.operation_modes.includes("generate"))
            ||state.records.find(record=>record.definition.operation_modes.includes("generate"))||state.records[0];
          state.engineId = best.definition.engine_id;
          state.mode = null;
        }
        loadSchema({ preserveValues: sameOperation });
      }, (error) => {
        state.status = "error";
        state.error = error;
        draw();
      });
    }

    load();
    return {
      dispose: () => { clearMediaPickers(); lifecycle.dispose(); operationLifecycle.dispose(); workerStatusLifecycle.dispose(); hardwareLifecycle.dispose(); },
      suspend: () => { clearMediaPickers(); lifecycle.suspend(); operationLifecycle.suspend(); workerStatusLifecycle.suspend(); hardwareLifecycle.suspend();if(!state.hostGpus.length)hardwareRequested=false;state.operationBusy = false; },
      resume: () => {
        lifecycle.resume();
        operationLifecycle.resume();
        workerStatusLifecycle.resume();
        hardwareLifecycle.resume();
        load();
      },
      // Preserve the selected engine, inputs and pending generation on pulses.
      onProductState() {}
    };
  };
}

function createWorkflowsRenderer(deps) {
  let draft = null;
  return function renderWorkflows() {
    const lifecycle = createLifecycle(deps.reportError);
    const supervisorLifecycle = createLifecycle(deps.reportError);
    const previewPanel = createComfyPreviewPanel(deps.comfyClient);
    const extensionsPanel = createComfyExtensionsPanel(deps.comfyClient);
    const modelCatalogPanel = createComfyModelSearch(deps.comfyClient, {navigate: deps.navigate});
    const hardwareLifecycle = createLifecycle(deps.reportError);
    const initialLaunchConfiguration = normalizeComfyLaunchConfiguration({
      instance_id: deps.makeIdentity("comfy-ui"),
      port: 18388,
      gpu_uuids: [],
      vram_budget_mb_by_gpu: {},
      cpu_memory_mb: 4096,
      vram_mode: "cpu",
      precision: "auto",
      preview_method: "auto",
      disable_pinned_memory: false
    });
    const state = {
      status: "loading",
      error: null,
      instances: [],
      hostGpus: [],
      workflows: [],
      catalogNextCursor: null,
      catalogHasMore: false,
      catalogSearch: null,
      catalogManagementOpen: false,
      historyOpen: false,
      historyPage: null,
      historySelected: new Set(),
      historyCancellation: null,
      historyQueue: null,
      waiting: false,
      waitResult: null,
      waitSeconds: 20,
      waitInterval: 2,
      selectedId: null,
      selectedEntry: null,
      instanceId: null,
      query: "",
      searchTags: "",
      nodeQuery: "",
      nodeExact: false,
      nodeSchema: true,
      modelFolder: "checkpoints",
      modelQuery: "",
      modelAssets: null,
      modelAssetsOpen: false,
      modelFileIndex: "",
      modelCategory: "checkpoints",
      modelBindingPlan: null,
      modelBindingNotice: "",
      bindingsText: "[]",
      workflowText: JSON.stringify(EMPTY_WORKFLOW, null, 2),
      placementPolicy: null,
      placementPlan: null,
      symbolicText: JSON.stringify({ nodes: [], connections: [] }, null, 2),
      launchDraft: comfyLaunchDraftFromConfiguration(initialLaunchConfiguration),
      launchExpertText: JSON.stringify(initialLaunchConfiguration, null, 2),
      launchLifecycleOpen: null,
      startupCatalog: null,
      startupOpen: false,
      startupGroups: new Set(),
      launchExpertOpen: false,
      launchPlan: null,
      launchSignature: null,
      pendingStartId: null,
      supervisors: [],
      supervisorBusy: false,
      supervisorError: null,
      stopAllConfirmation: "",
      catalogWorkflowId: "",
      catalogName: "",
      catalogDescription: "",
      catalogTags: "",
      catalogDeleteConfirmation: "",
      result: null,
      analysisSignature: null,
      operationId: null,
      generation: null,
      operation: null,
      busy: false
    };

    if (draft) Object.assign(state, draft);
    state.requirementsReport = null;
    state.requirementsSignature = null;
    state.templateQuery = ""; state.templatePage = null; state.templateSelection = ""; state.templateDetail = null; state.templateModelsPage = 0; state.templatesOpen = false;
    const graphSignature = () => JSON.stringify({workflow: parsedWorkflow(), instanceId: state.instanceId});

    function parsedWorkflow() {
      const value = JSON.parse(state.workflowText);
      if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Workflow must be a JSON object.");
      return value;
    }

    function parsedLaunchConfiguration() {
      const value = JSON.parse(state.launchExpertText);
      if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("Launch configuration must be a JSON object.");
      return normalizeComfyLaunchConfiguration(value);
    }

    function runAction(context, operation, onSuccess = null) {
      if (state.busy || state.supervisorBusy) return;
      state.busy = true;
      state.error = null;
      draw();
      lifecycle.run(context, operation, (value) => {
        state.busy = false;
        state.waiting = false;
        state.result = value;
        if (value.operation?.operation_id === state.operationId) {
          state.operation = value.operation;
          state.waitResult = value.observation ? value : null;
          if (state.historyPage) {
            state.historyPage = { ...state.historyPage, operations: state.historyPage.operations.map(saved => saved.operation_id === value.operation.operation_id ? value.operation : saved) };
            state.historyQueue = null;
            if (["completed", "failed", "cancelled"].includes(value.operation.state)) state.historySelected.delete(value.operation.operation_id);
          }
        }
        onSuccess?.(value);
        draw();
      }, (error) => {
        state.busy = false;
        state.waiting = false;
        state.error = error;
        draw();
      });
    }

    function applyHistoryOutcomes(batch) {
      state.historyCancellation = batch;
      state.historyQueue = null;
      for (const item of batch.results) {
        if (!item.operation) continue;
        state.historyPage = { ...state.historyPage, operations: state.historyPage.operations.map(saved => saved.operation_id === item.operation_id ? item.operation : saved) };
        if (state.operationId === item.operation_id) { state.operation = item.operation; state.waitResult = null; }
        if (["completed", "failed", "cancelled"].includes(item.operation.state)) state.historySelected.delete(item.operation_id);
      }
    }

    function stopWaiting() {
      lifecycle.cancel();
      state.waiting = false;
      state.busy = false;
      draw();
    }

    function runSupervisorAction(context, operation, onSuccess) {
      if (state.supervisorBusy) return;
      state.supervisorBusy = true;
      state.supervisorError = null;
      draw();
      supervisorLifecycle.run(context, operation, (value) => {
        state.supervisorBusy = false;
        onSuccess(value);
        draw();
      }, (error) => {
        state.supervisorBusy = false;
        state.supervisorError = error;
        draw();
      });
    }

    function loadSelected(workflowId) {
      state.selectedId = workflowId;
      runAction("Comfy catalog workflow detail", (signal) => deps.comfyClient.catalogGet(workflowId, { includeWorkflow: true, signal }), (entry) => {
        state.selectedEntry = entry;
        state.workflowText = JSON.stringify(entry.workflow, null, 2);
        state.placementPolicy = entry.placement_policy ?? null;
        state.placementPlan = null;
        state.catalogWorkflowId = entry.workflow_id;
        state.catalogName = entry.name;
        state.catalogDescription = entry.description;
        state.catalogTags = entry.tags.join(", ");
        state.catalogDeleteConfirmation = "";
        state.analysisSignature = null;
      });
    }

    function searchCatalog() {
      const query = state.query.trim();
      const tags = state.searchTags.split(",").map((item) => item.trim()).filter(Boolean);
      if (!query && tags.length === 0) {
        load();
        return;
      }
      runAction("Comfy catalog search", (signal) => deps.comfyClient.catalogSearch({
        query, tags, limit: 100, signal
      }), (result) => {
        state.workflows = result.workflows;
        state.catalogNextCursor = result.next_cursor;
        state.catalogHasMore = result.has_more;
        state.catalogSearch = { query, tags };
        state.selectedId = null;
        state.selectedEntry = null;
      });
    }

    function renderCatalogManagement() {
      const management = element("details", "creator-advanced");
      management.open = state.catalogManagementOpen;
      management.addEventListener("toggle", () => { state.catalogManagementOpen = management.open; });
      management.append(element("summary", "", "Save & manage"));
      management.append(element("p", "creator-empty-copy", "Save the graph with a name and ID, or select a saved workflow to update it."));
      const fields = element("div", "creator-form-grid two");
      const idField = fieldShell("Workflow ID", "Path-free stable identity; select an entry to edit its current revision.");
      const id = element("input", "creator-input");
      id.value = state.catalogWorkflowId;
      id.disabled = state.busy;
      id.addEventListener("input", () => {
        state.catalogWorkflowId = id.value;
        state.catalogDeleteConfirmation = "";
        deleteConfirmation.value = "";
        updateActions();
      });
      idField.append(id);
      const nameField = fieldShell("Name", "Required catalog display name.");
      const name = element("input", "creator-input");
      name.value = state.catalogName;
      name.disabled = state.busy;
      name.addEventListener("input", () => { state.catalogName = name.value; updateActions(); });
      nameField.append(name);
      const descriptionField = fieldShell("Description", "Optional description.");
      const description = element("textarea", "creator-input creator-textarea compact");
      description.rows = 3;
      description.value = state.catalogDescription;
      description.disabled = state.busy;
      description.addEventListener("input", () => { state.catalogDescription = description.value; });
      descriptionField.append(description);
      const tagsField = fieldShell("Tags", "Comma-separated catalog tags.");
      const tags = element("input", "creator-input");
      tags.value = state.catalogTags;
      tags.disabled = state.busy;
      tags.addEventListener("input", () => { state.catalogTags = tags.value; });
      tagsField.append(tags);
      fields.append(idField, nameField, descriptionField, tagsField);
      management.append(fields);

      const selectedRevision = state.selectedEntry?.workflow_id === state.catalogWorkflowId ? state.selectedEntry.revision : null;
      const deleteField = fieldShell("Delete confirmation", selectedRevision
        ? `Type delete:${state.catalogWorkflowId}:${selectedRevision}`
        : "Choose the saved workflow version to delete.");
      const deleteConfirmation = element("input", "creator-input");
      deleteConfirmation.value = state.catalogDeleteConfirmation;
      deleteField.append(deleteConfirmation);
      management.append(deleteField);
      const actions = element("div", "creator-actions");
      const save = button("Save workflow", "button primary");
      const events = button("History", "button secondary");
      const remove = button("Delete workflow", "button danger");
      function updateActions() {
        const selected = state.selectedEntry?.workflow_id === state.catalogWorkflowId ? state.selectedEntry : null;
        const expectedDelete = selected ? `delete:${selected.workflow_id}:${selected.revision}` : null;
        save.disabled = state.busy || !state.catalogWorkflowId.trim() || !state.catalogName.trim();
        events.disabled = state.busy || !selected;
        deleteConfirmation.disabled = state.busy || !selected;
        remove.disabled = state.busy || !expectedDelete || state.catalogDeleteConfirmation !== expectedDelete;
      }
      updateActions();
      deleteConfirmation.addEventListener("input", () => {
        state.catalogDeleteConfirmation = deleteConfirmation.value;
        updateActions();
      });
      save.addEventListener("click", () => {
        try {
          const workflow = parsedWorkflow();
          const workflowId = state.catalogWorkflowId;
          const expectedRevision = state.selectedEntry?.workflow_id === workflowId ? state.selectedEntry.revision : 0;
          runAction("Comfy catalog workflow save", (signal) => deps.comfyClient.catalogSave({
            workflowId,
            name: state.catalogName,
            description: state.catalogDescription,
            tags: state.catalogTags.split(",").map((item) => item.trim()).filter(Boolean),
            workflow,
            placementPolicy: state.placementPolicy,
            expectedRevision,
            idempotencyKey: deps.makeIdentity("comfy-catalog-save"),
            signal
          }), (entry) => {
            const existing = state.workflows.findIndex((item) => item.workflow_id === entry.workflow_id);
            if (existing >= 0) state.workflows[existing] = entry;
            else state.workflows.push(entry);
            state.workflows.sort((left, right) => left.workflow_id.localeCompare(right.workflow_id));
            state.selectedId = entry.workflow_id;
            state.selectedEntry = entry;
            state.catalogDeleteConfirmation = "";
          });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      events.addEventListener("click", () => runAction("Comfy catalog workflow events", (signal) => deps.comfyClient.catalogEvents(
        state.selectedEntry.workflow_id,
        { afterRevision: 0, limit: 100, signal }
      )));
      remove.addEventListener("click", () => runAction("Comfy catalog workflow deletion", (signal) => deps.comfyClient.catalogDelete({
        workflowId: state.selectedEntry.workflow_id,
        expectedRevision: state.selectedEntry.revision,
        idempotencyKey: deps.makeIdentity("comfy-catalog-delete"),
        confirmation: state.catalogDeleteConfirmation,
        signal
      }), () => {
        state.workflows = state.workflows.filter((item) => item.workflow_id !== state.selectedEntry.workflow_id);
        state.selectedId = null;
        state.selectedEntry = null;
        state.catalogWorkflowId = "";
        state.catalogName = "";
        state.catalogDescription = "";
        state.catalogTags = "";
        state.catalogDeleteConfirmation = "";
      }));
      actions.append(save, events, remove);
      management.append(actions);
      return management;
    }

    function renderComfyLifecycle() {
      const lifecyclePanel = element("details", "panel creator-advanced creator-comfy-runtime");
      lifecyclePanel.open = state.launchLifecycleOpen ?? state.instances.length === 0;
      lifecyclePanel.addEventListener("toggle", () => { state.launchLifecycleOpen = lifecyclePanel.open; });
      lifecyclePanel.append(element("summary", "", "Comfy runtime"));
      lifecyclePanel.append(element("p", "creator-empty-copy", "Choose resources, check the configuration, then start Comfy when you are ready to run a workflow."));
      const selectedInstance = state.instances.find((row) => row.instance_id === state.instanceId);
      // Runtime instances use the worker ID; lifecycle commands use the reviewed
      // launch ID. Strip exactly the owned worker prefix, never an arbitrary ID.
      const selectedLaunchId = selectedInstance?.dedicated === true
        && selectedInstance.worker_id === selectedInstance.instance_id
        && selectedInstance.worker_id.startsWith("comfyui.")
        ? selectedInstance.worker_id.slice("comfyui.".length) : null;
      const targetId = state.pendingStartId ?? selectedLaunchId;
      const observed = state.supervisors.find((row) => row.configuration.instance_id === targetId);
      const activeWorker = observed?.worker && !["stopped", "failed"].includes(observed.worker.state);
      const feedback = element("p", "creator-empty-copy", state.pendingStartId
        ? `${state.pendingStartId}: ${observed?.worker?.state ?? "start requested"}. Refresh supervisor status to check progress.`
        : targetId ? `${targetId}: ${observed?.worker?.state ?? "ready"}.` : "No Comfy instance selected.");
      feedback.setAttribute("role", "status");
      lifecyclePanel.append(feedback);
      if (state.supervisorError) lifecyclePanel.append(element("p", "inline-error", state.supervisorError.message || String(state.supervisorError)));

      let start = null;
      const invalidateLaunchPlan = () => {
        state.launchPlan = null;
        state.launchSignature = null;
        if (start) start.disabled = true;
      };
      const syncLaunchDraft = () => {
        state.launchExpertText = JSON.stringify(comfyLaunchRecordFromDraft(state.launchDraft), null, 2);
        state.error = null;
        invalidateLaunchPlan();
      };
      const ordinary = element("section", "creator-workflow-browser");
      const ordinaryHeading = element("div", "creator-section-heading");
      const ordinaryCopy = element("div", "");
      ordinaryCopy.append(
        element("h3", "creator-subheading", "Launch settings"),
        element("p", "creator-empty-copy", "Choose CPU mode or add GPUs below. Review the launch plan before starting ComfyUI.")
      );
      ordinaryHeading.append(ordinaryCopy);
      ordinary.append(ordinaryHeading);

      const basics = element("div", "creator-form-grid");
      const instanceField = fieldShell("Instance ID *", "Stable private supervisor identity; letters, numbers, dots, underscores, and hyphens only.");
      const instance = element("input", "creator-input");
      instance.required = true;
      instance.maxLength = 128;
      instance.pattern = "[A-Za-z0-9][A-Za-z0-9._-]{0,127}";
      instance.value = state.launchDraft.instanceId;
      instance.disabled = state.busy;
      instance.addEventListener("input", () => { state.launchDraft.instanceId = instance.value.trim(); syncLaunchDraft(); });
      instanceField.append(instance);

      const portField = fieldShell("Private port *", "Dedicated loopback range 18388 to 18399; it is never exposed as another public Agent Rocko port.");
      const port = element("input", "creator-input");
      port.type = "number";
      port.required = true;
      port.min = "18388";
      port.max = "18399";
      port.step = "1";
      port.value = String(state.launchDraft.port);
      port.disabled = state.busy;
      port.addEventListener("input", () => { state.launchDraft.port = port.value; syncLaunchDraft(); });
      portField.append(port);

      const memoryField = fieldShell("RAM budget (MiB) *", "1024 MiB = 1 GiB. Include model weights and any CPU offload.");
      const memory = element("input", "creator-input");
      memory.type = "number";
      memory.required = true;
      memory.min = "1";
      memory.max = String(Number.MAX_SAFE_INTEGER);
      memory.step = "1";
      memory.value = String(state.launchDraft.cpuMemoryMb);
      memory.disabled = state.busy;
      memory.addEventListener("input", () => { state.launchDraft.cpuMemoryMb = memory.value; syncLaunchDraft(); });
      memoryField.append(memory);

      const vramField = fieldShell("VRAM mode *", state.launchDraft.gpus.length
        ? "Normal is the default. Low VRAM and No VRAM may be slower and use CPU text encoding. Choose them when needed for your memory budget; an explicit CPU text-encoder node stays on CPU even in Normal mode."
        : "Add a GPU below to use it; until then Comfy runs on the CPU.");
      const vramMode = element("select", "creator-input");
      ["cpu", "normal", "highvram", "lowvram", "novram"].forEach((value) => {
        const option = new Option(readableName(value), value);
        option.disabled = state.launchDraft.gpus.length === 0 && value !== "cpu";
        vramMode.append(option);
      });
      vramMode.value = state.launchDraft.vramMode;
      vramMode.disabled = state.busy;
      vramMode.addEventListener("change", () => { state.launchDraft.vramMode = vramMode.value; syncLaunchDraft(); });
      vramField.append(vramMode);

      const precisionField = fieldShell("Precision *", "Keep Auto unless your installed ComfyUI version supports the format you want.");
      const precision = element("select", "creator-input");
      ["auto", "fp16", "bf16", "fp32"].forEach((value) => precision.append(new Option(readableName(value), value)));
      precision.value = state.launchDraft.precision;
      precision.disabled = state.busy;
      precision.addEventListener("change", () => { state.launchDraft.precision = precision.value; syncLaunchDraft(); });
      precisionField.append(precision);

      const previewField = fieldShell("Preview method *", "How Comfy shows progress previews while generating.");
      const preview = element("select", "creator-input");
      ["auto", "none", "latent2rgb", "taesd"].forEach((value) => preview.append(new Option(readableName(value), value)));
      preview.value = state.launchDraft.previewMethod;
      preview.disabled = state.busy;
      preview.addEventListener("change", () => { state.launchDraft.previewMethod = preview.value; syncLaunchDraft(); });
      previewField.append(preview);
      basics.append(memoryField, vramField, precisionField, previewField);
      ordinary.append(basics);
      const identity=element("details","creator-advanced");identity.append(element("summary","","Advanced: instance name and port"));
      const identityGrid=element("div","creator-form-grid two");identityGrid.append(instanceField,portField);identity.append(identityGrid);ordinary.append(identity);

      const pinned = element("label", "creator-check");
      const pinnedControl = element("input", "creator-checkbox");
      pinnedControl.type = "checkbox";
      pinnedControl.checked = state.launchDraft.disablePinnedMemory;
      pinnedControl.disabled = state.busy;
      pinnedControl.addEventListener("change", () => { state.launchDraft.disablePinnedMemory = pinnedControl.checked; syncLaunchDraft(); });
      pinned.append(pinnedControl, element("span", "", "Disable pinned memory"));
      const pinnedHelp = element("small", "creator-field-help", "Can reduce pressure on system RAM, but transfers to the GPU may be slower.");
      pinnedHelp.style.marginLeft = "0.5rem";
      pinned.append(pinnedHelp);
      ordinary.append(pinned);

      const gpuPanel = element("section", "creator-workflow-browser");
      const gpuHeading = element("div", "creator-section-heading");
      const gpuCopy = element("div", "");
      gpuCopy.append(
        element("h3", "creator-subheading", `GPU reservations (${state.launchDraft.gpus.length}/16)`),
        element("p", "creator-empty-copy", "Select each card and reserve memory for its models, cache and working space. Device IDs stay available when hardware discovery is unavailable.")
      );
      const addGpu = button("Add GPU", "button secondary");
      addGpu.disabled = state.busy || state.launchDraft.gpus.length >= 16;
      addGpu.addEventListener("click", () => {
        const available=state.hostGpus.find(device=>!state.launchDraft.gpus.some(gpu=>gpu.uuid===device.id));
        state.launchDraft.gpus.push({ uuid: available?.id || "", vramBudgetMb: Math.min(8192,available ? Math.floor(available.totalBytes/1024**2) : 8192) });
        if (state.launchDraft.vramMode === "cpu") state.launchDraft.vramMode = "lowvram";
        syncLaunchDraft();
        draw();
      });
      gpuHeading.append(gpuCopy, addGpu);
      gpuPanel.append(gpuHeading);
      if (!state.launchDraft.gpus.length) {
        gpuPanel.append(element("p", "creator-empty-copy", "CPU mode is selected. Add a GPU to use it for this ComfyUI instance."));
      }
      state.launchDraft.gpus.forEach((gpu, index) => {
        const row = element("div", "creator-form-grid two");
        const uuidField = fieldShell(`GPU ${index + 1} *`, state.hostGpus.length ? "Choose a detected card. Agent Rocko uses its stable ID for the reservation." : "Hardware names are unavailable. Enter the stable GPU- or MIG- device ID.");
        const uuid = element(state.hostGpus.length ? "select" : "input", "creator-input");
        if (state.hostGpus.length) {
          uuid.append(new Option("Choose a GPU",""));
          for (const device of state.hostGpus) {
            const option=new Option(`${device.name} · ${(device.totalBytes/1024**3).toFixed(1)} GiB`,device.id);
            option.disabled=state.launchDraft.gpus.some(item=>item!==gpu&&item.uuid===device.id);uuid.append(option);
          }
          if (gpu.uuid && !state.hostGpus.some(device=>device.id===gpu.uuid)) uuid.append(new Option(`Previous selection (not detected): ${gpu.uuid}`,gpu.uuid));
        }
        uuid.required = true;
        uuid.placeholder = "GPU-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx";
        uuid.value = gpu.uuid;
        uuid.disabled = state.busy;
        uuid.title = gpu.uuid;
        uuid.addEventListener(state.hostGpus.length ? "change" : "input", () => { gpu.uuid = uuid.value.trim(); syncLaunchDraft(); if(state.hostGpus.length) draw(); });
        uuidField.append(uuid);
        const budgetField = fieldShell(`${state.hostGpus.find(device=>device.id===gpu.uuid)?.name || `GPU ${index+1}`} memory budget (MiB) *`, "1024 MiB = 1 GiB. Reserve weights, cache and working memory for this card.");
        const budget = element("input", "creator-input");
        budget.type = "number";
        budget.required = true;
        budget.min = "1";
        budget.max = String(state.hostGpus.find(device=>device.id===gpu.uuid)?.totalBytes/1024**2 || Number.MAX_SAFE_INTEGER);
        budget.step = "1";
        budget.value = String(gpu.vramBudgetMb);
        budget.disabled = state.busy;
        budget.addEventListener("input", () => { gpu.vramBudgetMb = budget.value; syncLaunchDraft(); });
        budgetField.append(budget);
        const remove = button("Remove GPU", "button danger");
        remove.disabled = state.busy;
        remove.addEventListener("click", () => {
          state.launchDraft.gpus.splice(index, 1);
          if (!state.launchDraft.gpus.length) state.launchDraft.vramMode = "cpu";
          syncLaunchDraft();
          draw();
        });
        row.append(uuidField, budgetField, remove);
        gpuPanel.append(row);
      });
      ordinary.append(gpuPanel);
      const advanced = element("details", "creator-advanced");
      advanced.open = state.startupOpen;
      advanced.addEventListener("toggle", () => { state.startupOpen = advanced.open; });
      advanced.append(element("summary", "", "Memory, precision and execution"));
      if (!state.startupCatalog) {
        const inspect = button("Show startup options", "button secondary");
        inspect.disabled = state.busy || state.supervisorBusy;
        inspect.addEventListener("click", () => runAction("Comfy startup options", signal => deps.comfyClient.startOptions({ signal }), value => { state.startupCatalog = value; }));
        advanced.append(inspect);
      } else {
        advanced.append(element("p", "creator-field-help", "These controls configure Comfy itself. They do not increase the RAM or GPU reservations above. Optional attention backends need their installed dependencies. Review again after editing; restart to apply changes."));
        for (const group of state.startupCatalog.groups) {
          const options = element("details", "creator-advanced");
          options.open = state.startupGroups.has(group.name);
          options.addEventListener("toggle", () => { if (options.open) state.startupGroups.add(group.name); else state.startupGroups.delete(group.name); });
          options.append(element("summary", "", group.name));
          const grid = element("div", "creator-form-grid two");
          for (const spec of group.options) {
            const shell = fieldShell(spec.label, spec.description);
            const current = Object.hasOwn(state.launchDraft.startupOptions, spec.key) ? state.launchDraft.startupOptions[spec.key] : spec.default;
            const input = element(spec.kind === "select" ? "select" : "input", "creator-input");
            input.name = `comfy_startup_${spec.key}`; input.disabled = state.busy || state.supervisorBusy;
            if (spec.kind === "select") {
              spec.choices.forEach(choice => input.append(new Option(choice.label, choice.value)));
              input.value = current;
            } else if (spec.kind === "boolean") {
              input.type = "checkbox"; input.className = "creator-checkbox"; input.checked = current === true;
            } else {
              input.type = "number"; input.min = String(spec.min); input.max = String(spec.max); input.step = String(spec.step ?? (spec.kind === "integer" ? 1 : "any")); input.value = current ?? "";
            }
            input.addEventListener(spec.kind === "select" || spec.kind === "boolean" ? "change" : "input", () => {
              state.launchDraft.startupOptions[spec.key] = spec.kind === "boolean" ? input.checked : spec.kind === "select" ? input.value : input.value === "" ? spec.default : Number(input.value);
              syncLaunchDraft();
            });
            shell.append(input); grid.append(shell);
          }
          options.append(grid); advanced.append(options);
        }
        const policy = element("details", "creator-advanced"); policy.append(element("summary", "", "Managed settings"));
        Object.entries(state.startupCatalog.policy).forEach(([key, text]) => policy.append(element("p", "creator-field-help", `${readableName(key)}: ${text}`)));
        advanced.append(policy);
      }
      ordinary.append(advanced);
      lifecyclePanel.append(ordinary);
      const expert = element("details", "creator-advanced");
      expert.open = state.launchExpertOpen;
      expert.addEventListener("toggle", () => { state.launchExpertOpen = expert.open; });
      expert.append(
        element("summary", "", "Advanced launch settings (JSON)"),
        element("p", "creator-empty-copy", "The form includes the supported start settings. Use JSON for advanced editing or transferring a configuration. Unsupported fields are rejected.")
      );
      const configField = fieldShell("Launch configuration JSON", "Use ports 18388–18399. CPU placement requires vram_mode cpu; GPU UUIDs must be stable exact identities.");
      const config = element("textarea", "creator-input creator-code-editor compact");
      config.rows = 12;
      config.spellcheck = false;
      config.value = state.launchExpertText;
      config.disabled = state.busy;
      configField.append(config);
      expert.append(configField);
      lifecyclePanel.append(expert);
      const stopAllField = fieldShell("Stop-all confirmation", "Type stop-all-comfy to stop every Agent Rocko-owned Comfy supervisor.");
      const stopAllConfirmation = element("input", "creator-input");
      stopAllConfirmation.value = state.stopAllConfirmation;
      stopAllConfirmation.disabled = state.busy;
      stopAllField.append(stopAllConfirmation);
      lifecyclePanel.append(stopAllField);
      const actions = element("div", "creator-actions");
      const status = button("Supervisor status", "button secondary");
      const plan = button("Check start", "button secondary");
      start = button("Start Comfy", "button primary");
      const stop = button("Stop selected", "button danger");
      const stopAll = button("Stop all Comfy", "button danger");
      status.disabled = state.supervisorBusy;
      plan.disabled = state.busy || state.supervisorBusy;
      start.disabled = state.busy || state.supervisorBusy || state.launchPlan === null;
      stop.disabled = state.supervisorBusy || !targetId || (state.pendingStartId ? !activeWorker : state.busy);
      stopAll.disabled = state.busy || state.supervisorBusy || stopAllConfirmation.value !== "stop-all-comfy";
      config.addEventListener("input", () => {
        state.launchExpertText = config.value;
        invalidateLaunchPlan();
      });
      config.addEventListener("change", () => {
        try {
          const normalized = parsedLaunchConfiguration();
          state.launchDraft = comfyLaunchDraftFromConfiguration(normalized);
          state.launchExpertText = JSON.stringify(normalized, null, 2);
          state.error = null;
          invalidateLaunchPlan();
          draw();
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      stopAllConfirmation.addEventListener("input", () => {
        state.stopAllConfirmation = stopAllConfirmation.value;
        stopAll.disabled = state.busy || state.supervisorBusy || stopAllConfirmation.value !== "stop-all-comfy";
      });
      status.addEventListener("click", () => runSupervisorAction("Comfy supervisor status", (signal) => deps.comfyClient.supervisorStatus({ signal }), (value) => {
        state.supervisors = value.supervisors;
        const pending = state.supervisors.find((row) => row.configuration.instance_id === state.pendingStartId);
        if (!state.busy && (!pending?.worker || ["stopped", "failed"].includes(pending.worker.state))) state.pendingStartId = null;
      }));
      plan.addEventListener("click", () => {
        try {
          const configuration = parsedLaunchConfiguration();
          const signature = JSON.stringify(configuration);
          runAction("Comfy start plan", (signal) => deps.comfyClient.planStart(configuration, { signal }), (value) => {
            state.launchPlan = value;
            state.launchSignature = signature;
          });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      start.addEventListener("click", () => {
        try {
          const configuration = parsedLaunchConfiguration();
          if (JSON.stringify(configuration) !== state.launchSignature || state.launchPlan === null) {
            throw new TypeError("Launch configuration changed. Check it again before starting Comfy.");
          }
          if (state.busy || state.supervisorBusy) return;
          invalidateLaunchPlan();
          state.pendingStartId = configuration.instance_id;
          state.supervisors = state.supervisors.filter((row) => row.configuration.instance_id !== configuration.instance_id);
          runAction("Comfy start", (signal) => deps.comfyClient.start(configuration, { signal }), (value) => {
            state.pendingStartId = null;
            state.instanceId = value.instance.instance_id;
            load();
          });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      stop.addEventListener("click", () => runSupervisorAction("Comfy stop", (signal) => deps.comfyClient.stop(targetId, { signal }), () => {
        state.pendingStartId = null;
        state.supervisors = state.supervisors.filter((row) => row.configuration.instance_id !== targetId);
        const workerId = `comfyui.${targetId}`;
        state.instances = state.instances.filter((row) => row.worker_id !== workerId);
        if (state.instanceId === workerId) state.instanceId = null;
        // Preserve the original start request until it reports its outcome.
        if (!state.busy) load();
      }));
      stopAll.addEventListener("click", () => runAction("Comfy stop all", (signal) => deps.comfyClient.stopAll({
        confirmation: state.stopAllConfirmation,
        signal
      }), load));
      actions.append(status, plan, start, stop, stopAll);
      lifecyclePanel.append(actions);
      return lifecyclePanel;
    }

    function draw() {
      if (!lifecycle.isActive()) return;
      const panel = deps.panel();
      panel.replaceChildren();
      const stack = element("div", "creator-workspace-stack");
      stack.append(header(
        "Workflows",
        "Open or paste a Comfy workflow, check its graph, then run it.",
        [
          { label: `${state.workflows.length} saved workflow${state.workflows.length === 1 ? "" : "s"}` },
          { label: state.instances.length ? `${state.instances.length} Comfy instance${state.instances.length === 1 ? "" : "s"}` : "Comfy not running" }
        ]
      ));
      if (state.status === "loading") {
        stack.append(loadingPanel("Loading Comfy workflows and running instances…"));
        labelCreatorFields(stack); panel.append(stack);
        return;
      }
      if (state.status === "error") {
        stack.append(errorPanel(state.error, load, "Comfy workflows could not be loaded."));
        labelCreatorFields(stack); panel.append(stack);
        return;
      }

      stack.append(renderComfyLifecycle());

      const browser = element("section", "panel creator-workflow-browser");
      browser.append(element("h3", "", "Saved workflows"));
      const toolbar = element("form", "creator-workflow-search");
      const searchField = fieldShell("Search workflows");
      const search = element("input", "creator-input");
      search.type = "search";
      search.placeholder = "Name, node, or model";
      search.value = state.query;
      search.disabled = state.busy;
      search.addEventListener("input", () => { state.query = search.value; });
      searchField.append(search);
      const refresh = button("Refresh", "button secondary");
      refresh.disabled = state.busy;
      refresh.addEventListener("click", searchCatalog);
      const tagsField = fieldShell("Tags");
      const tags = element("input", "creator-input");
      tags.type = "text";
      tags.placeholder = "Comma separated";
      tags.value = state.searchTags;
      tags.disabled = state.busy;
      tags.addEventListener("input", () => { state.searchTags = tags.value; });
      tagsField.append(tags);
      const serverSearch = button("Search", "button secondary");
      serverSearch.type = "submit";
      serverSearch.disabled = state.busy;
      toolbar.addEventListener("submit", (event) => { event.preventDefault(); searchCatalog(); });
      const searchActions = element("div", "creator-actions");
      searchActions.append(serverSearch, refresh);
      toolbar.append(searchField, tagsField, searchActions);
      browser.append(toolbar);
      const cards = element("div", "creator-workflow-cards");
      state.workflows.forEach((entry) => {
        const card = button("", `creator-workflow-card${entry.workflow_id === state.selectedId ? " selected" : ""}`);
        card.append(
          element("strong", "", entry.name),
          element("small", "", entry.description || entry.workflow_id),
          element("code", "", `${entry.analysis.node_count} nodes · r${entry.revision}`)
        );
        card.disabled = state.busy;
        card.addEventListener("click", () => loadSelected(entry.workflow_id));
        cards.append(card);
      });
      if (!state.workflows.length) cards.append(element("p", "creator-empty-copy", state.catalogSearch
        ? "No matching workflows. Try another name, node, model, or tag."
        : "No saved workflows yet. Paste a graph and use Save & manage to keep it here."));
      browser.append(cards);
      if (state.catalogHasMore && state.catalogNextCursor) {
        const more = button("Load more", "button secondary");
        more.disabled = state.busy;
        more.addEventListener("click", () => runAction("Comfy catalog next page", (signal) => {
          if (state.catalogSearch) {
            return deps.comfyClient.catalogSearch({
              ...state.catalogSearch,
              afterWorkflowId: state.catalogNextCursor,
              limit: 100,
              signal
            });
          }
          return deps.comfyClient.catalogList({ afterWorkflowId: state.catalogNextCursor, limit: 100, signal });
        }, (result) => {
          const known = new Set(state.workflows.map((entry) => entry.workflow_id));
          state.workflows.push(...result.workflows.filter((entry) => !known.has(entry.workflow_id)));
          state.catalogNextCursor = result.next_cursor;
          state.catalogHasMore = result.has_more;
        }));
        browser.append(more);
      }
      browser.append(renderCatalogManagement());

      const editor = element("section", "panel creator-workflow-editor");
      const selectors = element("div", "creator-workflow-selectors");
      const instanceField = fieldShell("Comfy instance", "Choose a running instance, or start one below.");
      const instance = element("select", "creator-input");
      instance.append(new Option("Automatic", ""));
      state.instances.forEach((entry) => instance.append(new Option(entry.instance_id, entry.instance_id)));
      instance.value = state.instanceId || "";
      instance.disabled = state.busy;
      instance.addEventListener("change", () => { state.instanceId = instance.value || null; state.analysisSignature = null; submit.disabled = true; });
      instanceField.append(instance);
      // Donor unload_models: free an idle instance's model memory without stopping it.
      const unload = button("Unload models", "button secondary");
      unload.title = "Free this idle instance's GPU/CPU memory. Refused while it runs or queues work.";
      unload.disabled = state.busy || !state.instanceId;
      unload.addEventListener("click", () => runAction("Comfy model unloading",
        (signal) => deps.comfyClient.freeMemory({ instanceId: state.instanceId, signal }),
        () => deps.notify("Comfy will unload its models and free cached memory before its next run.")));
      instanceField.append(unload);
      selectors.append(instanceField);
      editor.append(selectors);
      editor.append(extensionsPanel.element, modelCatalogPanel.element);

      const visualGraph = element("details", "creator-advanced creator-graph-preview");
      visualGraph.open = true;
      visualGraph.append(element("summary", "", "Visual workflow graph"));
      try {
        const projection = projectComfyGraph(parsedWorkflow());
        const graphSummary = element("div", "creator-truth-row");
        graphSummary.append(
          statusChip(`${projection.nodes.length} nodes`),
          statusChip(`${projection.edges.length} connections`),
          statusChip(projection.omittedNodes ? `${projection.omittedNodes} nodes outside preview` : "Complete preview", projection.omittedNodes ? "warning" : "ready")
        );
        visualGraph.append(graphSummary);
        const nodeGrid = element("div", "creator-comfy-node-grid");
        projection.nodes.forEach((node) => {
          const card = element("article", "creator-comfy-node");
          card.append(
            element("code", "", node.nodeId),
            element("strong", "", node.title || readableName(node.classType)),
            element("small", "", `${node.classType} · ${node.inputCount} inputs`)
          );
          nodeGrid.append(card);
        });
        if (!projection.nodes.length) nodeGrid.append(element("p", "creator-empty-copy", "This workflow has no nodes."));
        visualGraph.append(nodeGrid);
        if (projection.edges.length) {
          const edgeList = element("div", "creator-comfy-edges");
          projection.edges.slice(0, 100).forEach((edge) => edgeList.append(
            element("code", "", `${edge.from}[${edge.output}] → ${edge.to}.${edge.input}`)
          ));
          if (projection.edges.length > 100) edgeList.append(element("small", "", `${projection.edges.length - 100} more connections remain in the exact graph.`));
          visualGraph.append(edgeList);
        }
      } catch (error) {
        visualGraph.append(element("p", "inline-error", error.message || "The visual graph cannot be projected until the JSON is valid."));
      }
      editor.append(visualGraph);

      const graphField = fieldShell("Workflow JSON", "Paste a Comfy API-format graph. Analyze checks it without running it.");
      const graph = element("textarea", "creator-input creator-code-editor");
      graph.rows = 20;
      graph.spellcheck = false;
      graph.value = state.workflowText;
      graph.disabled = state.busy;
      let previewInvalidated = false;
      graph.addEventListener("input", () => {
        state.workflowText = graph.value;
        state.analysisSignature = null;
        submit.disabled = true;
        if (!previewInvalidated) {
          previewInvalidated = true;
          visualGraph.replaceChildren(
            element("summary", "", "Visual workflow graph"),
            element("p", "creator-empty-copy", "Graph changed. Analyze to refresh the preview.")
          );
        }
      });
      graphField.append(graph);
      editor.append(graphField);
      const inputPanel = element("details", "creator-advanced");
      inputPanel.open = true;
      inputPanel.append(element("summary", "", "Media inputs & masks"), element("p", "creator-field-help", "Bind images (PNG, JPEG, WebP, GIF), audio or video from Media Library to a matching native loader. Alpha masks use transparency (1 - alpha); color channels use their intensity. Inputs stay immutable; no source media is overwritten."));
      const inputsGrid = element("div", "creator-form-grid two");
      try {
        const current = parsedWorkflow();
        for (const [nodeId, node] of Object.entries(current)) {
          const inputName = comfyInputField(node);
          if (inputName === null || !node.inputs) continue;
          const inputField = fieldShell(`${node._meta?.title || node.class_type} (${nodeId})`, "Media Library artifact ID, or keep the existing instance filename.");
          const value = element("input", "creator-input"); value.value = typeof node.inputs[inputName] === "string" ? node.inputs[inputName] : "";
          value.name = `comfy_input_${nodeId}`; value.placeholder = "sha256:..."; value.disabled = state.busy;
          const updateInput = (key, next) => {
            const latest = parsedWorkflow();
            if (latest[nodeId]?.class_type !== node.class_type || !latest[nodeId]?.inputs) throw new TypeError("Graph changed. Refresh input controls.");
            latest[nodeId].inputs[key] = next;
            state.workflowText = JSON.stringify(latest, null, 2); graph.value = state.workflowText;
            state.analysisSignature = null; submit.disabled = true;
          };
          value.addEventListener("input", () => { try { updateInput(inputName, value.value.trim()); } catch (error) { state.error = error; draw(); } });
          inputField.append(value);
          if (node.class_type === "LoadImageMask") {
            const channel = element("select", "creator-input"); channel.setAttribute("aria-label", `Mask channel ${nodeId}`);
            ["alpha", "red", "green", "blue"].forEach(key => channel.append(new Option(key === "alpha" ? "Transparency (inverted alpha)" : `${readableName(key)} intensity`, key)));
            channel.value = node.inputs.channel || "alpha"; channel.disabled = state.busy;
            channel.addEventListener("change", () => { try { updateInput("channel", channel.value); } catch (error) { state.error = error; draw(); } });
            inputField.append(channel);
          }
          inputsGrid.append(inputField);
        }
      } catch { /* The graph editor and Analyze show malformed JSON. */ }
      if (!inputsGrid.childElementCount) inputsGrid.append(element("p", "creator-field-help", "Add LoadImage, LoadImageMask, LoadAudio or LoadVideo nodes in your graph, then refresh these controls."));
      const refreshInputs = button("Refresh inputs", "button secondary"); refreshInputs.disabled = state.busy;
      refreshInputs.addEventListener("click", draw);
      const mediaLink = element("a", "", "Open Media Library"); mediaLink.href = "#/media/library";
      inputPanel.append(inputsGrid, refreshInputs, mediaLink); editor.append(inputPanel);

      const placementDevices = state.supervisors.filter(row => `comfyui.${row.configuration.instance_id}` === state.instanceId || row.configuration.instance_id === state.instanceId).flatMap(row => row.configuration.gpu_uuids);
      editor.append(renderComfyPlacement({policy: state.placementPolicy, devices: placementDevices, deviceNames:state.hostGpus, plan: state.placementPlan, stale: state.analysisSignature === null, busy: state.busy,
        onChange: policy => { state.placementPolicy = policy; state.analysisSignature = null; draw(); }}));
      const actions = element("div", "creator-actions");
      const analyze = button("Analyze graph", "button secondary");
      const submit = button("Run workflow", "button primary");
      analyze.disabled = state.busy;
      submit.disabled = state.busy || state.supervisorBusy || state.analysisSignature === null;
      analyze.addEventListener("click", () => {
        try {
          const workflow = parsedWorkflow();
          comfyInputArtifacts(workflow);
          const signature = JSON.stringify({ workflow, instanceId: state.instanceId, placementPolicy: state.placementPolicy });
          runAction("Comfy workflow analysis", async signal => {
            const value = await deps.comfyClient.analyze(workflow, {instanceId: state.instanceId, requireLive: false, signal});
            const placement = state.placementPolicy === null ? null : await deps.comfyClient.placement(workflow, state.placementPolicy, {instanceId: state.instanceId, signal});
            return {...value, placement};
          }, value => { state.placementPlan = value.placement; state.analysisSignature = value.execution_ready && value.analysis.valid && (!value.placement || value.placement.valid) ? signature : null; });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      submit.addEventListener("click", () => {
        if (state.busy || state.supervisorBusy) return;
        try {
          const workflow = parsedWorkflow();
          const inputArtifacts = comfyInputArtifacts(workflow);
          const signature = JSON.stringify({ workflow, instanceId: state.instanceId, placementPolicy: state.placementPolicy });
          if (signature !== state.analysisSignature) throw new TypeError("The workflow or instance changed. Analyze it again before running.");
          const operationId = deps.makeIdentity("comfy-ui-operation");
          state.operationId = operationId;
          state.operation = null;
          runAction("Comfy workflow submission", (signal) => deps.comfyClient.submit({
            workflow,
            inputArtifacts,
            placementPolicy: state.placementPolicy,
            operationId,
            idempotencyKey: deps.makeIdentity("comfy-ui-idempotency"),
            instanceId: state.instanceId,
            signal
          }), (value) => {
            state.generation = value.operation?.generation ?? null;
            deps.notify("Workflow operation submitted.");
          });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      const requirements = button("Check requirements", "button secondary");
      requirements.disabled = state.busy;
      requirements.addEventListener("click", () => {
        try {
          const workflow = parsedWorkflow(), signature = graphSignature();
          runAction("Comfy workflow requirements", signal => deps.comfyClient.requirements(workflow, {instanceId: state.instanceId, signal}), value => {
            state.requirementsReport = value; state.requirementsSignature = signature;
          });
        } catch (error) { state.error = error; draw(); }
      });
      actions.append(analyze, requirements, submit);
      editor.append(actions);

      const symbolic = element("details", "creator-advanced");
      symbolic.append(element("summary", "", "Symbolic workflow compiler"));
      const symbolicField = fieldShell("Symbolic plan", "Compile named nodes and connections into an API-format graph without executing it.");
      const symbolicInput = element("textarea", "creator-input creator-code-editor compact");
      symbolicInput.rows = 10;
      symbolicInput.value = state.symbolicText;
      symbolicInput.spellcheck = false;
      symbolicInput.disabled = state.busy;
      symbolicInput.addEventListener("input", () => { state.symbolicText = symbolicInput.value; });
      const compile = button("Compile plan", "button secondary");
      compile.disabled = state.busy;
      compile.addEventListener("click", () => {
        try {
          const plan = JSON.parse(state.symbolicText);
          runAction("Comfy symbolic compilation", (signal) => deps.comfyClient.compile(plan, {
            instanceId: state.instanceId,
            signal
          }), (value) => { state.workflowText = JSON.stringify(value.workflow, null, 2); state.analysisSignature = null; });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      symbolicField.append(symbolicInput);
      symbolic.append(symbolicField, compile);
      editor.append(symbolic);

      const templates = element("details", "creator-advanced comfy-templates"); templates.open = state.templatesOpen;
      templates.addEventListener("toggle", () => { state.templatesOpen = templates.open; });
      templates.append(element("summary", "", "Installed templates"), element("p", "creator-field-help", "Browse bundled blueprints and installed template packages. Inspection runs no workflow and downloads nothing."));
      const templateQuery = element("input", "creator-input"); templateQuery.type = "search"; templateQuery.value = state.templateQuery;
      templateQuery.maxLength = 160; templateQuery.setAttribute("aria-label", "Search installed templates"); templateQuery.disabled = state.busy;
      templateQuery.addEventListener("input", () => { state.templateQuery = templateQuery.value; });
      const browseTemplates = button("Browse templates", "button secondary"); browseTemplates.disabled = state.busy;
      const listTemplates = (after, query = state.templateQuery) => runAction("Comfy installed templates", signal => deps.comfyClient.templateList({query, afterTemplateId: after, signal}), value => { state.templatePage = value; state.templatePageQuery = query; state.templateSelection = value.templates[0]?.template_id || ""; });
      browseTemplates.addEventListener("click", () => listTemplates(null)); templates.append(templateQuery, browseTemplates);
      if (state.templatePage) {
        if (state.templatePage.skipped_files) templates.append(element("p", "creator-field-help", `${state.templatePage.skipped_files} unavailable or unsafe template file(s) were skipped.`));
        if (!state.templatePage.templates.length) templates.append(element("p", "creator-field-help", "No matching installed templates."));
        if (state.templatePage.templates.length) {
          const choice = element("select", "creator-input"); choice.setAttribute("aria-label", "Installed template"); choice.disabled = state.busy;
          state.templatePage.templates.forEach(template => choice.append(new Option(template.name, template.template_id)));
          choice.value = state.templateSelection; choice.addEventListener("change", () => { state.templateSelection = choice.value; });
          const inspect = button("Inspect template", "button secondary"); inspect.disabled = state.busy;
          inspect.addEventListener("click", () => runAction("Comfy template requirements", signal => deps.comfyClient.templateGet(state.templateSelection, {signal}), value => { state.templateDetail = value; state.templateModelsPage = 0; }));
          templates.append(choice, inspect);
        }
        if (state.templatePage.has_more) {
          const next = button("Next templates", "button secondary"); next.disabled = state.busy;
          next.addEventListener("click", () => listTemplates(state.templatePage.next_cursor, state.templatePageQuery)); templates.append(next);
        }
      }
      if (state.templateDetail) {
        const detail = state.templateDetail;
        templates.append(element("h3", "", detail.template.name), element("p", "creator-field-help", detail.format === "api"
          ? "API graph. Add it to the draft, bind required files, then analyze it against your runtime."
          : "Native Comfy template. Export using the selected runtime's own frontend, then bind files and analyze. This does not queue a job or load models."));
        if (detail.format === "api") {
          const use = button("Use API graph", "button secondary"); use.disabled = state.busy;
          use.addEventListener("click", () => runAction("Comfy template graph", signal => deps.comfyClient.templateGet(detail.template.template_id, {includeDocument: true, signal}), value => {
            if (value.document_sha256 !== detail.document_sha256 || value.format !== "api") throw new TypeError("Template changed. Inspect it again.");
            state.workflowText = JSON.stringify(value.document, null, 2); state.analysisSignature = null;
          })); templates.append(use);
        }
        if (detail.format === "ui") {
          const use = button("Export native template", "button secondary"); use.disabled = state.busy;
          use.addEventListener("click", () => runAction("Comfy native template export", signal => deps.comfyClient.templateGet(detail.template.template_id, {exportApi: true, expectedDocumentSha256: detail.document_sha256, instanceId: state.instanceId || null, signal}), value => {
            state.workflowText = JSON.stringify(value.export.workflow, null, 2); state.analysisSignature = null;
          })); templates.append(use);
        }
        if (detail.unresolved_declarations) templates.append(element("p", "creator-field-help", `${detail.unresolved_declarations} declaration(s) need manual source/category review.`));
        if (!detail.models.length) templates.append(element("p", "creator-field-help", "No supported Hugging Face declarations. This does not mean the workflow needs no models."));
        if (detail.models.length > 50) {
          const pages = element("select", "creator-input"); pages.setAttribute("aria-label", "Template model page");
          for (let i = 0; i < Math.ceil(detail.models.length / 50); i++) pages.append(new Option(`Models ${i * 50 + 1}–${Math.min(detail.models.length, (i + 1) * 50)}`, String(i)));
          pages.value = String(state.templateModelsPage); pages.addEventListener("change", () => { state.templateModelsPage = Number(pages.value); draw(); }); templates.append(pages);
        }
        for (const model of detail.models.slice(state.templateModelsPage * 50, (state.templateModelsPage + 1) * 50)) {
          const row = element("section", "creator-section"); row.append(element("p", "creator-field-help", `${model.category} · ${model.name} · ${model.repository_id} @ ${model.revision}`));
          const review = button("Review model source", "button secondary"); review.disabled = state.busy;
          review.addEventListener("click", () => deps.navigate?.("models", "library", {modelSource: {repository_id: model.repository_id, filename: model.filename, revision: model.revision}})); row.append(review); templates.append(row);
        }
      }
      editor.append(templates);

      const modelFiles = element("details", "creator-advanced");
      modelFiles.open = state.modelAssetsOpen;
      modelFiles.addEventListener("toggle", () => { state.modelAssetsOpen = modelFiles.open; });
      modelFiles.append(element("summary", "", "Model files"));
      modelFiles.append(element("p", "creator-field-help", "Download files in Models → Library, then add them to a Comfy category here. Files share storage; adding a file does not load it."));
      const refreshModels = button("Refresh model files", "button secondary");
      refreshModels.disabled = state.busy;
      const refreshModelAssets = (signal) => deps.comfyClient.modelAssets({ signal });
      const acceptModelAssets = (value) => { state.modelAssets = value; state.modelFileIndex = ""; state.modelBindingPlan = null; };
      refreshModels.addEventListener("click", () => runAction("Comfy model files", refreshModelAssets, acceptModelAssets));
      modelFiles.append(refreshModels);
      if (state.modelBindingNotice) modelFiles.append(element("p", "creator-runtime-status", state.modelBindingNotice));
      if (state.modelAssets) {
        const assets = state.modelAssets;
        const sourceField = fieldShell("Downloaded file", "Choose a completed model download. The category must match the loader used in your workflow.");
        const source = element("select", "creator-input");
        source.append(new Option("Choose a downloaded file", ""));
        assets.available.forEach((row, index) => source.append(new Option(`${row.source.repository_id || 'Downloaded file'} · ${row.source.filename}`, String(index))));
        source.value = state.modelFileIndex;
        source.disabled = state.busy;
        source.addEventListener("change", () => { state.modelFileIndex = source.value; state.modelBindingPlan = null; state.modelBindingNotice = ""; draw(); });
        sourceField.append(source);
        const categoryField = fieldShell("Model category", "For example: vae for a VAE, checkpoints for a complete checkpoint, or loras for a LoRA.");
        const category = element("select", "creator-input");
        assets.categories.forEach(value => category.append(new Option(readableName(value), value)));
        category.value = state.modelCategory;
        category.disabled = state.busy;
        category.addEventListener("change", () => { state.modelCategory = category.value; state.modelBindingPlan = null; state.modelBindingNotice = ""; draw(); });
        categoryField.append(category);
        modelFiles.append(sourceField, categoryField);
        const selected = state.modelFileIndex === "" ? null : assets.available[Number(state.modelFileIndex)];
        const check = button("Check model file", "button secondary");
        check.disabled = state.busy || !selected;
        check.addEventListener("click", () => runAction("Comfy model binding review", (signal) =>
          deps.comfyClient.bindModel(state.modelCategory, selected.source, { signal }), (value) => {
            state.modelBindingPlan = value;
            state.modelBindingNotice = "Ready to add. The file hash will be verified before it becomes available to Comfy.";
          }));
        const add = button("Add to Comfy", "button primary");
        add.disabled = state.busy || !state.modelBindingPlan;
        add.addEventListener("click", () => {
          const planned = state.modelBindingPlan.binding;
          runAction("Comfy model binding", (signal) => deps.comfyClient.bindModel(planned.category, planned.source, { dryRun: false, signal }), (value) => {
            state.modelBindingPlan = null;
            state.modelBindingNotice = `Added to ${value.binding.category}. Use the model name below in your workflow.`;
            assets.bindings = [...assets.bindings.filter(row => row.binding_id !== value.binding.binding_id), { ...value.binding, present: true }];
          });
        });
        const actions = element("div", "creator-actions"); actions.append(check, add); modelFiles.append(actions);
        if (!assets.available.length) modelFiles.append(element("p", "creator-field-help", "No compatible downloaded files. Search and download a model in Models → Library."));
        if (assets.has_more) modelFiles.append(element("p", "creator-field-help", "More models are available on other pages."));
        assets.bindings.forEach(binding => {
          const row = element("section", "creator-section");
          row.append(element("p", "creator-field-help", `${readableName(binding.category)} · ${binding.source.repository_id || 'Downloaded file'} · ${binding.source.filename}${binding.present ? "" : " · File missing"}`));
          const nameField = fieldShell("Workflow model name", "Use this name in the matching load setting.");
          const name = element("input", "creator-input"); name.value = binding.name; name.readOnly = true; nameField.append(name);
          const remove = button("Remove binding", "button secondary"); remove.disabled = state.busy || state.instances.length > 0 || Boolean(state.pendingStartId);
          remove.addEventListener("click", () => runAction("Comfy model binding removal", (signal) => deps.comfyClient.unbindModel(binding.binding_id, { signal }), () => {
            assets.bindings = assets.bindings.filter(item => item.binding_id !== binding.binding_id);
            state.modelBindingNotice = "Binding removed. The shared model download is retained.";
          }));
          row.append(nameField, remove); modelFiles.append(row);
        });
        if (assets.bindings.length) modelFiles.append(element("p", "creator-field-help", "Stop Comfy before removing a binding. Removing a binding keeps the downloaded file."));
      }
      editor.append(modelFiles);

      if (state.requirementsReport) {
        let stale = true;
        try { stale = state.requirementsSignature !== graphSignature(); } catch { /* Invalid graph stays blocked. */ }
        editor.append(renderComfyRequirements(state.requirementsReport, {
          findExtension: name => extensionsPanel.findNode(name),
          findCatalogModel: (name, category) => modelCatalogPanel.findModel(name, category),
          stale, busy: state.busy,
          search: query => deps.navigate?.("models", "library", {modelSearch: query}),
          prepareBinding: (requirement, candidate) => {
            runAction("Comfy requirement binding review", async signal => {
              if (graphSignature() !== state.requirementsSignature) throw new TypeError("Graph changed. Check requirements again.");
              const assets = await refreshModelAssets(signal);
              const index = assets.available.findIndex(row => JSON.stringify(row.source) === JSON.stringify(candidate.source));
              if (index < 0) throw new TypeError("Downloaded file changed. Check requirements again.");
              const plan = await deps.comfyClient.bindModel(requirement.category, candidate.source, {signal});
              return {assets, index, plan};
            }, ({assets, index, plan}) => {
              state.modelAssets = assets; state.modelCategory = requirement.category; state.modelFileIndex = String(index);
              state.modelBindingPlan = plan; state.modelAssetsOpen = true;
              state.modelBindingNotice = "Review the source and category above, then Add to Comfy. Check requirements again to use the new binding.";
            });
          },
          applyBinding: (requirement, binding) => {
            try {
              if (graphSignature() !== state.requirementsSignature) throw new TypeError("Graph changed. Check requirements again.");
              state.workflowText = JSON.stringify(applyRequirementBinding(parsedWorkflow(), requirement, binding), null, 2);
              state.analysisSignature = null; state.modelBindingNotice = "Binding applied to the draft. Analyze again before running.";
              draw();
            } catch (error) { state.error = error; draw(); }
          }
        }));
      }

      const discovery = element("details", "creator-advanced");
      discovery.append(element("summary", "", "Node, model, and workflow binding discovery"));
      discovery.append(element("p", "creator-empty-copy", "Inspect the selected ComfyUI instance. These checks do not load models or change its settings."));
      const discoveryGrid = element("div", "creator-form-grid two");
      const nodeField = fieldShell("Node query", "Search class type, display name, category, and aliases.");
      const nodeInput = element("input", "creator-input");
      nodeInput.value = state.nodeQuery;
      nodeInput.placeholder = "Example: SaveImage";
      nodeInput.addEventListener("input", () => { state.nodeQuery = nodeInput.value; });
      nodeField.append(nodeInput);
      const nodeModeField = fieldShell("Node result detail", "Exact matching and full schemas remain opt-in.");
      const nodeModes = element("div", "creator-truth-row");
      const exactLabel = element("label", "creator-check");
      const exact = element("input", "creator-checkbox"); exact.type = "checkbox"; exact.checked = state.nodeExact;
      exact.addEventListener("change", () => { state.nodeExact = exact.checked; });
      exactLabel.append(exact, element("span", "", "Exact class"));
      const schemaLabel = element("label", "creator-check");
      const schema = element("input", "creator-checkbox"); schema.type = "checkbox"; schema.checked = state.nodeSchema;
      schema.addEventListener("change", () => { state.nodeSchema = schema.checked; });
      schemaLabel.append(schema, element("span", "", "Include schema"));
      nodeModes.append(exactLabel, schemaLabel); nodeModeField.append(nodeModes);
      const folderField = fieldShell("Model folder", "Safe relative Comfy model category, such as checkpoints or vae.");
      const folder = element("input", "creator-input"); folder.value = state.modelFolder;
      folder.addEventListener("input", () => { state.modelFolder = folder.value; }); folderField.append(folder);
      const modelField = fieldShell("Model query", "Leave this empty to list the folder’s files, one page at a time.");
      const modelInput = element("input", "creator-input"); modelInput.value = state.modelQuery;
      modelInput.addEventListener("input", () => { state.modelQuery = modelInput.value; }); modelField.append(modelInput);
      discoveryGrid.append(nodeField, nodeModeField, folderField, modelField);
      discovery.append(discoveryGrid);
      const discoveryActions = element("div", "creator-actions");
      const discover = button("Inspect instance", "button secondary");
      const findNodes = button("Find nodes", "button secondary");
      const findModels = button("Find models", "button secondary");
      [discover, findNodes, findModels].forEach((control) => { control.disabled = state.busy || !state.instanceId; });
      discover.addEventListener("click", () => runAction("Comfy instance discovery", (signal) => deps.comfyClient.discover({ instanceId: state.instanceId, signal })));
      findNodes.addEventListener("click", () => runAction("Comfy node search", (signal) => deps.comfyClient.nodeSearch(
        state.instanceId, state.nodeQuery, { exact: state.nodeExact, includeSchema: state.nodeSchema, limit: 100, signal }
      )));
      findModels.addEventListener("click", () => runAction("Comfy model search", (signal) => deps.comfyClient.modelSearch(
        state.instanceId, state.modelFolder, { query: state.modelQuery, limit: 100, signal }
      )));
      discoveryActions.append(discover, findNodes, findModels);
      discovery.append(discoveryActions);

      const bindingField = fieldShell("Catalog bindings JSON", "Build a workflow draft from this template version. Choose the nodes and inputs to fill; this does not run it.");
      const bindingInput = element("textarea", "creator-input creator-code-editor compact");
      bindingInput.rows = 8; bindingInput.spellcheck = false; bindingInput.value = state.bindingsText;
      bindingInput.addEventListener("input", () => { state.bindingsText = bindingInput.value; }); bindingField.append(bindingInput);
      const materialize = button("Materialize selected workflow", "button secondary");
      materialize.disabled = state.busy || !state.selectedEntry;
      materialize.addEventListener("click", () => {
        try {
          const bindings = JSON.parse(state.bindingsText);
          if (!Array.isArray(bindings)) throw new TypeError("Bindings must be a JSON array.");
          runAction("Comfy workflow materialization", (signal) => deps.comfyClient.catalogMaterialize({
            workflowId: state.selectedEntry.workflow_id,
            expectedRevision: state.selectedEntry.revision,
            expectedChangeToken: state.selectedEntry.change_token,
            bindings,
            signal
          }), (result) => { state.workflowText = JSON.stringify(result.workflow, null, 2); state.analysisSignature = null; });
        } catch (error) {
          state.error = error;
          draw();
        }
      });
      discovery.append(bindingField, materialize);
      editor.append(discovery);

      const inspector = element("aside", "panel creator-inspector");
      inspector.append(element("span", "panel-kicker", "RESULTS"));
      if (state.busy) {
        const pending = element("p", "creator-runtime-status", "Working…");
        pending.setAttribute("role", "status");
        inspector.append(pending);
      }
      if (state.error) inspector.append(element("p", "inline-error", state.error.message || String(state.error)));
      if (state.result) {
        const result = state.result;
        const summary = element("p", "creator-runtime-status");
        summary.setAttribute("role", "status");
        if (result.analysis && typeof result.execution_ready === "boolean") {
          summary.textContent = result.execution_ready ? "Last analysis: ready to run."
            : result.analysis.valid ? "Last analysis: graph checked. Start or select a ready runtime, then analyze again."
              : "Last analysis: graph needs attention before it can run.";
          inspector.append(summary);
          for (const message of [...(result.analysis.blockers || []), ...(result.analysis.warnings || [])].slice(0, 20)) {
            inspector.append(element("p", "creator-field-help", message));
          }
          if (result.live_error) inspector.append(element("p", "inline-error", result.live_error));
        } else if (Array.isArray(result.nodes) && Number.isInteger(result.matched_total)) {
          summary.textContent = `${result.returned} of ${result.matched_total} matching nodes.`;
          inspector.append(summary);
          if (result.has_more) inspector.append(element("p", "creator-field-help", "Narrow the query to see the remaining matches."));
          if (result.nodes.length) {
            const matches = element("details", "creator-advanced");
            matches.append(element("summary", "", "Matching nodes"));
            const list = element("ul", "");
            result.nodes.forEach((node) => {
              const item = element("li", "creator-field-help");
              item.append(element("code", "", node.class_type));
              if (node.display_name !== node.class_type) item.append(element("span", "", ` — ${node.display_name}`));
              list.append(item);
            });
            matches.append(list);
            inspector.append(matches);
          }
        } else if (result.workflow_id && result.revision) {
          summary.textContent = result.deleted ? "Workflow deleted."
            : `${result.name || result.workflow_id} · revision ${result.revision}`;
          inspector.append(summary);
        }
        const details = element("details", "creator-advanced");
        details.append(element("summary", "", state.busy || state.error ? "Previous result details" : "Result details"));
        const pre = element("pre", "creator-json");
        pre.textContent = codeValue(result);
        details.append(pre);
        inspector.append(details);
      } else {
        inspector.append(element("p", "creator-empty-copy", "Choose a catalog workflow or paste a graph, then analyze it before running."));
      }
      const history = element("details", "creator-advanced");
      history.open = state.historyOpen;
      history.addEventListener("toggle", () => { state.historyOpen = history.open; });
      history.append(element("summary", "", "Saved runs"), element("p", "creator-field-help", "Browse saved workflow runs without starting or polling Comfy. Open a run to see its outputs, refresh status or cancel it."));
      const historyActions = element("div", "creator-actions");
      const readHistory = cursor => runAction("Comfy saved runs", signal => deps.comfyClient.history({ afterDocumentId: cursor, signal }), page => {
        state.historyPage = page; state.historySelected.clear(); state.historyCancellation = null; state.historyQueue = null;
      });
      const browseHistory = button("Browse runs", "button secondary");
      browseHistory.disabled = state.busy;
      browseHistory.addEventListener("click", () => readHistory(null));
      historyActions.append(browseHistory);
      if (state.historySelected.size && !state.historyQueue) {
        const cancelSelected = button(`Cancel selected (${state.historySelected.size})`, "button danger");
        cancelSelected.disabled = state.busy;
        cancelSelected.addEventListener("click", () => {
          const selected = [...state.historySelected];
          runAction("Comfy selected-run cancellation", signal => deps.comfyClient.cancelBatch(selected, { signal }), applyHistoryOutcomes);
        });
        historyActions.append(cancelSelected);
      }
      const queueIds = state.historySelected.size ? [...state.historySelected]
        : (state.historyPage?.operations ?? []).filter(item => !["completed", "failed", "cancelled"].includes(item.state)).map(item => item.operation_id);
      const checkQueue = button("Check queue", "button secondary");
      checkQueue.title = "Check selected runs, or the nonterminal runs on this page. Only listed runs can be affected.";
      checkQueue.disabled = state.busy || !queueIds.length;
      checkQueue.addEventListener("click", () => runAction("Comfy queue observation", signal => deps.comfyClient.queueState(queueIds, { signal }), page => {
        state.historyQueue = page; state.historyCancellation = null;
      }));
      historyActions.append(checkQueue);
      if (state.historyQueue) {
        const pendingIds = state.historyQueue.entries.filter(item => item.queue_state === "pending").map(item => item.operation_id);
        const activeIds = state.historyQueue.entries.filter(item => ["pending", "running"].includes(item.queue_state)).map(item => item.operation_id);
        const clear = button(`Clear pending (${pendingIds.length})`, "button secondary");
        clear.title = "Remove only these listed pending runs. Running and newly arriving jobs are untouched.";
        clear.disabled = state.busy || !pendingIds.length;
        clear.addEventListener("click", () => runAction("Comfy pending removal", signal => deps.comfyClient.clearPending(pendingIds, { signal }), applyHistoryOutcomes));
        const cancelListed = button(`Cancel listed (${activeIds.length})`, "button danger");
        cancelListed.title = "Cancel only the queued/running Agent Rocko runs in this observation.";
        cancelListed.disabled = state.busy || !activeIds.length;
        cancelListed.addEventListener("click", () => runAction("Comfy listed-run cancellation", signal => deps.comfyClient.cancelBatch(activeIds, { signal }), applyHistoryOutcomes));
        historyActions.append(clear, cancelListed);
      }
      const finishedIds = (state.historyPage?.operations ?? [])
        .filter(item => ["completed", "failed", "cancelled"].includes(item.state)).map(item => item.operation_id);
      if (finishedIds.length) {
        const forget = button(`Forget upstream history (${finishedIds.length})`, "button secondary");
        forget.title = "Remove ComfyUI's own history for the finished runs on this page. Agent Rocko keeps its saved runs and outputs.";
        forget.disabled = state.busy;
        forget.addEventListener("click", () => runAction("Comfy upstream history cleanup",
          signal => deps.comfyClient.forgetHistory(finishedIds, { signal }),
          batch => { applyHistoryOutcomes(batch); state.historyCancellation = { ...batch, action: "forget_history" }; }));
        historyActions.append(forget);
      }
      if (state.historyPage?.next_cursor) {
        const next = button("Next page", "button secondary"); next.disabled = state.busy;
        next.addEventListener("click", () => readHistory(state.historyPage.next_cursor)); historyActions.append(next);
      }
      history.append(historyActions);
      if (state.historyCancellation) {
        const results = element("div", "creator-field-help"); results.setAttribute("role", "status");
        const forgetting = state.historyCancellation.action === "forget_history";
        for (const item of state.historyCancellation.results) {
          const text = forgetting
            ? (item.error ? `History kept — ${item.error.message}` : item.forgotten ? "Upstream history removed" : `History kept (${readableName(item.reason)})`)
            : item.error ? `Not cancelled — ${item.error.message}` : item.cleared === false ? `Not removed (${readableName(item.reason)})` : readableName(item.operation.state);
          results.append(element("p", item.error ? "inline-error" : "creator-runtime-status", `${item.operation_id}: ${text}`));
        }
        history.append(results);
      }
      if (state.historyPage && !state.historyPage.operations.length) history.append(element("p", "creator-empty-copy", "No saved runs on this page."));
      for (const saved of state.historyPage?.operations ?? []) {
        const row = element("div", "creator-saved-run-row");
        const select = element("input", "creator-checkbox"); select.type = "checkbox";
        select.setAttribute("aria-label", `Select run ${saved.operation_id}`);
        select.checked = state.historySelected.has(saved.operation_id);
        select.disabled = state.busy || ["completed", "failed", "cancelled"].includes(saved.state);
        select.addEventListener("change", () => { if (select.checked) state.historySelected.add(saved.operation_id); else state.historySelected.delete(saved.operation_id); state.historyQueue = null; draw(); });
        const queueEntry = state.historyQueue?.entries.find(entry => entry.operation_id === saved.operation_id);
        const open = button(`${saved.operation_id} · ${queueEntry ? `Queue: ${readableName(queueEntry.queue_state)}` : readableName(saved.state)}`, "button secondary creator-saved-run");
        open.disabled = state.busy;
        open.addEventListener("click", () => { state.operationId = saved.operation_id; state.generation = saved.generation; state.operation = saved; state.result = { operation: saved }; state.waitResult = null; draw(); });
        row.append(select, open); history.append(row);
      }
      inspector.append(history);
      if (state.operationId) {
        const operation = state.operation;
        previewPanel.update(operation);
        inspector.append(previewPanel.element);
        const waitResult = state.waitResult?.operation?.operation_id === state.operationId ? state.waitResult : null;
        const observed = waitResult?.observation;
        const observedTerminal = observed && ["completed", "failed", "cancelled"].includes(observed.state);
        const terminal = operation && ["completed", "failed", "cancelled"].includes(operation.state);
        if (operation) {
          const progress = element("p", "creator-runtime-status", observed ? `Last observed: ${readableName(observed.state)}` : `${readableName(operation.state)} · ${readableName(operation.phase)}`);
          progress.setAttribute("role", "status");
          inspector.append(progress);
          if (operation.failure?.message) inspector.append(element("p", "inline-error", operation.failure.message));
          const outputIds = [...new Set((operation.jobs || []).flatMap(job => job.output_artifact_ids || []))];
          if (outputIds.length) {
            inspector.append(element("p", "creator-field-help", `${outputIds.length} output${outputIds.length === 1 ? "" : "s"} saved in Media.`));
            if (typeof deps.navigate === "function") {
              const outputs = element("div", "creator-actions");
              outputIds.slice(0, 64).forEach((artifactId, index) => {
                const open = button(outputIds.length === 1 ? "Open output" : `Open output ${index + 1}`, "button secondary");
                open.addEventListener("click", () => deps.navigate("media", "player", { artifactId }));
                outputs.append(open);
              });
              inspector.append(outputs);
              if (outputIds.length > 64) inspector.append(element("p", "creator-field-help", "Showing the first 64 outputs. All identities remain in Result details."));
            }
          }
        }
        const operationActions = element("div", "creator-actions");
        const needsCollection = waitResult?.refresh_required === true && observed?.state === "completed";
        const status = button(needsCollection ? "Collect outputs" : "Refresh status", "button secondary");
        const events = button("Read events", "button secondary");
        const cancel = button("Cancel", "button danger");
        [status, events, cancel].forEach((control) => { control.disabled = state.busy; });
        cancel.disabled = state.busy || Boolean(terminal) || Boolean(observedTerminal);
        status.addEventListener("click", () => runAction("Comfy workflow status", (signal) => deps.comfyClient.status(state.operationId, { refresh: true, signal })));
        events.addEventListener("click", () => runAction("Comfy workflow events", (signal) => deps.comfyClient.events(state.operationId, {
          afterCursor: 0,
          limit: 200,
          generation: state.generation,
          signal
        })));
        cancel.addEventListener("click", () => runAction("Comfy workflow cancellation", (signal) => deps.comfyClient.cancel(state.operationId, { signal })));
        const wait = button(state.waiting ? "Stop waiting" : "Wait for run", "button secondary");
        wait.disabled = !state.waiting && (state.busy || state.supervisorBusy || Boolean(terminal) || Boolean(observedTerminal));
        wait.addEventListener("click", () => {
          if (state.waiting) { stopWaiting(); return; }
          state.waiting = true;
          runAction("Comfy workflow wait", signal => deps.comfyClient.wait(state.operationId, {
            timeoutSeconds: state.waitSeconds, pollIntervalSeconds: state.waitInterval, signal
          }));
        });
        const waitOptions = element("div", "creator-actions");
        for (const [label, key, options] of [["Wait limit", "waitSeconds", [5, 10, 20, 25, 60, 120, 300, 600]], ["Check interval", "waitInterval", [0.5, 1, 2, 5, 10]]]) {
          const field = element("label", "creator-field");
          const select = element("select", "creator-input");
          select.setAttribute("aria-label", label);
          options.forEach(seconds => { const option = element("option", "", `${seconds}s`); option.value = String(seconds); option.selected = seconds === state[key]; select.append(option); });
          select.disabled = state.busy;
          select.addEventListener("change", () => { state[key] = Number(select.value); });
          field.append(element("span", "creator-label", label), select); waitOptions.append(field);
        }
        const notice = state.waiting ? `Watching this run for up to ${state.waitSeconds}s. Stop waiting leaves the run active.`
          : needsCollection ? "Run finished. Collect outputs to save them in Media."
          : observed ? (waitResult.reason === "timeout" ? `Wait ended. Last observed: ${readableName(observed.state)}. The run was not cancelled.`
          : waitResult.reason === "indeterminate" ? "Runtime status could not be confirmed. Check the instance and refresh status."
          : `Runtime reports ${readableName(observed.state)}. Refresh status to reconcile the saved run.`) : "Waiting observes the run without collecting outputs or cancelling it.";
        const feedback = element("p", "creator-runtime-status", notice);
        feedback.setAttribute("role", "status");
        operationActions.append(status, events, cancel, wait);
        inspector.append(operationActions, waitOptions, feedback);
      }

      const main = element("div", "creator-workflows-layout");
      main.append(browser, editor, inspector);
      stack.append(main);
      labelCreatorFields(stack); panel.append(stack);
    }

    function load() {
      state.status = "loading";
      state.error = null;
      draw();
      if (deps.applicationClient) hardwareLifecycle.run("Comfy GPU names",signal=>deps.applicationClient.invoke("/resources?action=hardware",{readOnly:true,timeoutMs:5000,signal}),value=>{
        const devices=readSetupHardware(value).gpu.devices||[];
        state.hostGpus=devices.map(device=>({id:device.id,name:device.name,totalBytes:device.vram_total_bytes}));
        const focused=document.activeElement;
        if (!(deps.panel().contains?.(focused) && focused?.matches?.("input,select,textarea,[contenteditable=true]"))) draw();
      },()=>{state.hostGpus=[];draw();});
      lifecycle.run("Comfy workflow workspace load", (signal) => Promise.all([
        deps.comfyClient.instances({ signal }),
        deps.comfyClient.catalogList({ limit: 100, signal })
      ]), ([instances, catalog]) => {
        state.instances = instances.instances;
        state.workflows = catalog.workflows;
        state.catalogNextCursor = catalog.next_cursor;
        state.catalogHasMore = catalog.has_more;
        state.catalogSearch = null;
        if (!state.instances.some((entry) => entry.instance_id === state.instanceId)) {
          state.instanceId = state.instances[0]?.instance_id ?? null;
        }
        state.status = "ready";
        draw();
      }, (error) => {
        state.status = "error";
        state.error = error;
        draw();
      });
    }

    load();
    return {
      dispose: () => {
        draft = Object.fromEntries(["workflowText", "placementPolicy", "symbolicText", "catalogWorkflowId", "catalogName", "catalogDescription", "catalogTags", "instanceId"].map(key => [key, state[key]]));
        lifecycle.dispose(); supervisorLifecycle.dispose(); hardwareLifecycle.dispose(); previewPanel.dispose(); extensionsPanel.dispose(); modelCatalogPanel.dispose();
      },
      suspend: () => {
        lifecycle.suspend();
        supervisorLifecycle.suspend();
        hardwareLifecycle.suspend();
        previewPanel.suspend();
        extensionsPanel.suspend();
        modelCatalogPanel.suspend();
        state.waiting = false;
        state.busy = false;
        state.supervisorBusy = false;
      },
      resume: () => {
        lifecycle.resume();
        supervisorLifecycle.resume();
        hardwareLifecycle.resume();
        previewPanel.resume();
        extensionsPanel.resume();
        modelCatalogPanel.resume();
        load();
      },
      // Supervisor status has its own control; keep pending Start/Stop attached.
      onProductState() {}
    };
  };
}

function createAudioSuiteRenderer(deps) {
  return function renderAudioSuite() {
    let selected = "engines";
    let activeMount = null;
    let disposed = false;
    let suspended = false;

    function mount() {
      if (disposed || suspended) return;
      activeMount?.dispose?.();
      activeMount = null;
      const panel = deps.panel();
      panel.replaceChildren();
      const shell = element("div", "creator-audio-suite");
      const tabs = localTabs([
        { id: "engines", label: "AI Engines" },
        { id: "composer", label: "Soundtrack Composer" },
        { id: "beats", label: "Beat Analysis" },
        { id: "transcription", label: "Project Transcription" }
      ], selected, (next) => {
        if (next === selected) return;
        selected = next;
        mount();
      });
      tabs.setAttribute("aria-label", "Music and audio tools");
      const host = element("div", "creator-audio-suite-host");
      shell.append(tabs, host);
      panel.append(shell);

      if (selected === "engines") {
        activeMount = createOmniRenderer({ ...deps, panel: () => host }, "audio")();
      } else {
        const vme = createVMECreatorWorkspaceRenderers({
          panel: () => host,
          client: deps.vmeClient,
          selectedArtifactId: deps.selectedArtifactId,
          navigate: deps.navigate,
          makeIdentity: deps.makeIdentity,
          notify: deps.notify,
          reportError: deps.reportError
        });
        activeMount = vme[selected]();
      }
    }

    mount();
    return {
      dispose() {
        disposed = true;
        activeMount?.dispose?.();
        activeMount = null;
      },
      suspend() {
        suspended = true;
        activeMount?.suspend?.();
      },
      resume() {
        if (disposed) return;
        suspended = false;
        if (activeMount) activeMount.resume?.();
        else mount();
      },
      onProductState(value) {
        activeMount?.onProductState?.(value);
      }
    };
  };
}

export function createCreativeWorkspaceRenderers(dependencies) {
  const required = [
    "panel", "apiClient", "ttsClient", "ttsLimits", "omniClient", "comfyClient", "vmeClient",
    "makeIdentity", "notify", "reportError"
  ];
  for (const name of required) {
    if (dependencies?.[name] === null || dependencies?.[name] === undefined) {
      throw new TypeError(`creative workspace dependency ${name} is required`);
    }
  }
  if (typeof dependencies.panel !== "function" || typeof dependencies.makeIdentity !== "function" ||
      typeof dependencies.notify !== "function" || typeof dependencies.reportError !== "function" ||
      typeof dependencies.apiClient.discover !== "function") {
    throw new TypeError("creative workspace callbacks are invalid");
  }
  return Object.freeze({
    speech: createSpeechRenderer(dependencies),
    visual: createOmniRenderer(dependencies, "visual"),
    audio: createAudioSuiteRenderer(dependencies),
    text: createOmniRenderer(dependencies, "text"),
    workflows: createWorkflowsRenderer(dependencies)
  });
}
