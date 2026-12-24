"use strict";
import { validateASRRequest, restrictASRTaskOptions } from "./asr-validation.js";

import { ASR_SIZES, isASRChoice, isASRReceiptChoice } from "./asr-choices.js";

import {
  TimelineEditHistory, clipTiming, deleteCommand, nudgeCommand, snapCandidates, snapMoveStart, snapTime,
  splitCommand, trimCommand, waveformPath
} from "./vme-timeline-edits.js";
import {
  LAYER_BLEND_MODES, LAYER_QUALITIES, addLayerCommand, canDeleteLayer, formatVolume, isClipLocked,
  layerAudibility, layerClipCount, layerDeleteCommand, layerDisplayName, layerDuplicateCommand, layerMix,
  layerMoveCommand, layerSettingsCommand, layerToggleCommand, orderedLayers
} from "./vme-layers.js";
import { createClipCurveEditor } from "./vme-curve-editor.js";
import { createDonorProjectImport, createDonorRelinkPanel } from "./vme-project-import.js";
import { createTimelineSpeechPanel } from "./vme-speech-panel.js";
import { createCreatorProductionPanel } from "./creator-production-panel.js";
import { TTSClient } from "./tts-client.js";
import { addTextClipCommand, createTextStyleInspector } from "./vme-text-style.js";
import {
  MEDIA_DRAG_TYPE, mediaClipType, mediaPlacementCommand, placedClipIds, placementDuration, probeMediaDuration
} from "./vme-media-placement.js";
import { beatToolTimes, createBeatToolsPanel, montageCommand } from "./vme-beat-tools.js";
import { applyTransformCommand, createMotionPresetPanel } from "./vme-motion-presets.js";
import {
  DEFAULT_EDIT_MODE, EDIT_MODES, deleteClipsCommand, editModeGroupMoveCommand, rangeSelection, toggleSelection
} from "./vme-edit-modes.js";
import {
  clearTimelineCommand, createEffectClipboardRow, pasteClipEffectsCommand, pasteLayerEffectsCommand
} from "./vme-effect-clipboard.js";

import { mountLivePreview } from "./vme-live-preview.js";
import { artifactName, artifactTitle, artifactTypeLabel, artifactSizeLabel, mediaTypeIcon } from "./ui-presentation.js";
import { createMediaThumbnails } from "./media-thumbnails.js";

import {canonicalProjectDifference, createProjectJsonStudio, removeProjectDraft} from "./vme-json-studio.js";
export {canonicalProjectDifference} from "./vme-json-studio.js";

const SNAP_PIXELS = 8;

const MAX_WAVEFORM_ARTIFACTS = 32;
const WAVEFORM_BUCKETS = 1024;

function clipWaveform(clip, waveform) {
  if (!waveform || typeof document.createElementNS !== "function") return null;
  const timing = clipTiming(clip);
  const out = timing.outTime ?? timing.inTime + timing.duration;
  const path = waveformPath(waveform.peaks, waveform.duration, timing.inTime, out);
  if (!path) return null;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "vme-clip-waveform");
  svg.setAttribute("viewBox", "0 0 100 100");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("aria-hidden", "true");
  const shape = document.createElementNS("http://www.w3.org/2000/svg", "path");
  shape.setAttribute("d", path);
  svg.append(shape);
  return svg;
}

const MAX_VISIBLE_TIMELINE_CLIPS = 2000;
const MAX_VISIBLE_MEDIA_ITEMS = 120;
const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const VME_PRODUCTION_SCHEMA = "agent-rocko.vme.production/1";
const TIMELINE_ZOOM_MIN = 1;
const TIMELINE_ZOOM_MAX = 8;
const VME_RENDER_CAPABILITY_ID = "vme.render";
const VME_RENDER_BROKER_UNAVAILABLE_REASON =
  "VME project rendering is blocked: vme.render.global_resource_broker_unavailable";
const VME_RENDER_SAVED_RENDERS_UNREADABLE_REASON =
  "VME project rendering is blocked: vme.render.saved_operations_unreadable";
// Known render outages: editing stays available and the page says what to do. Any other blocker fails the load.
const VME_RENDER_KNOWN_OUTAGES = new Map([
  [VME_RENDER_BROKER_UNAVAILABLE_REASON,
    "Rendering is unavailable because the resource manager is unavailable. Editing is still available."],
  [VME_RENDER_SAVED_RENDERS_UNREADABLE_REASON,
    "Rendering is unavailable because Agent Rocko could not read its saved render history when it started. " +
    "Editing is still available. To render again, close Agent Rocko, remove jobs/vme-render-operations.sqlite3 " +
    "from its state folder (past render records go with it) and start Agent Rocko again."]
]);
const CLIP_BLEND_MODES = ["normal", "multiply", "screen", "overlay", "darken", "lighten"];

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

function field(label, help = "") {
  const shell = element("label", "creator-field");
  shell.append(element("span", "creator-field-label", label));
  if (help) shell.append(element("small", "creator-field-help", help));
  return shell;
}

function input(type = "text") {
  const node = element("input", "creator-input");
  node.type = type;
  return node;
}

function readable(value) {
  return String(value).replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function finiteTimelineNumber(value, fallback = 0) {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

export function timelineExtent(project, minimum = 1) {
  const clips = Array.isArray(project?.timeline?.clips) ? project.timeline.clips : [];
  return Math.max(minimum, ...clips.map((clip) => {
    if (clip && typeof clip === "object" && typeof clip.id === "string" && clip.id) {
      return clipTiming(clip).end;
    }
    const start = Math.max(0, finiteTimelineNumber(clip?.timeline_start ?? clip?.start_at, 0));
    const inTime = Math.max(0, finiteTimelineNumber(clip?.in_time ?? clip?.start, 0));
    const hasOut = typeof clip?.out_time === "number" && Number.isFinite(clip.out_time);
    const duration = hasOut
      ? Math.max(0, clip.out_time - inTime)
      : Math.max(0, finiteTimelineNumber(clip?.duration, 0));
    return start + duration;
  }));
}

export function clampTimelinePosition(value, extent) {
  const maximum = Math.max(0, finiteTimelineNumber(extent, 0));
  return Math.min(maximum, Math.max(0, finiteTimelineNumber(Number(value), 0)));
}

// The client validates the operation/artifact contract; the editor must also
// match the loaded project and distinguish an older render from current edits.
export function renderedVideoPreview(loaded, operation) {
  if (!loaded?.selector || !operation?.selector || operation.state !== "completed" ||
      selectorKey(loaded.selector) !== selectorKey(operation.selector)) return null;
  const artifact = operation.result?.output_artifact;
  if (!ARTIFACT_ID.test(artifact?.artifact_id ?? "") || !artifact.media_type?.startsWith("video/")) return null;
  return {
    artifact_id: artifact.artifact_id,
    media_type: artifact.media_type,
    display_name: `Rendered revision ${operation.project_revision}`,
    stale: loaded.revision !== operation.project_revision || loaded.change_token !== operation.project_change_token
  };
}

export function clipMoveCommand(clip, timelineStart, track = clip?.track) {
  if (!clip || typeof clip.id !== "string" || !clip.id) throw new TypeError("clip must expose an identity");
  const selectedTrack = Number(track);
  if (!Number.isSafeInteger(selectedTrack) || selectedTrack < 0 || selectedTrack > 200) {
    throw new TypeError("track must be a supported integer");
  }
  return {
    type: "move_clip",
    clip_id: clip.id,
    timeline_start: clampTimelinePosition(timelineStart, 86_400),
    track: selectedTrack
  };
}

export function renderFailureMessage(operation) {
  if (operation?.state !== "failed" || !operation.failure_code) return null;
  if (operation.failure_code === "vme.render.execution_failed") {
    return operation.plan_descriptor == null
      ? "Preparation failed before encoding; no output was produced."
      : "Render execution failed; no verified output was produced.";
  }
  if (operation.failure_code === "vme.render.preparation_failed") {
    return "Preparation failed before encoding; no output was produced.";
  }
  if (operation.failure_code === "vme.render.encoding_failed") {
    return "Encoding could not complete; no verified video was produced.";
  }
  if (operation.failure_code.startsWith("vme.render.ffmpeg_")) {
    return "Encoding stopped before a verified video was produced.";
  }
  return "Render failed. Read the saved events before retrying.";
}

// A refused Recover (vme.render.output_not_recoverable): why, by the diagnostic's reason_code, and what to do.
const VME_RENDER_NOT_RECOVERABLE = "vme.render.output_not_recoverable";
const VME_RENDER_RECOVERY_REFUSALS = new Map([
  ["encode_completion_not_recorded",
    "The kept video was not imported: there is no record that its encode finished, so it may be cut short."],
  ["output_shorter_than_plan",
    "The kept video was not imported: it is shorter than planned, so it may be cut short."]
]);
// The page cannot tell whether the kept file was cleaned since, so the words hold either way.
const VME_RENDER_KEPT_FILE_REMOVAL =
  "If the kept file is still on disk, it can be removed in Settings > System > Storage (Kept files of ended video renders).";
const VME_RENDER_KEPT_FILE_CHOICES = `Render the project again for a complete video. ${VME_RENDER_KEPT_FILE_REMOVAL}`;

export function renderRecoveryRefusalMessage(operation) {
  if (operation?.state !== "indeterminate" || operation.failure_code !== VME_RENDER_NOT_RECOVERABLE) return null;
  const diagnostic = operation.result?.diagnostic;
  const words = VME_RENDER_RECOVERY_REFUSALS.get(diagnostic?.reason_code);
  if (words) {
    const planned = diagnostic.planned_duration_seconds;
    const measured = diagnostic.measured_duration_seconds;
    const lengths = diagnostic.reason_code === "output_shorter_than_plan" && Number.isFinite(planned) &&
      Number.isFinite(measured) ? ` It is ${measured.toFixed(1)} s long; the render planned ${planned.toFixed(1)} s.` : "";
    return `${words}${lengths} ${VME_RENDER_KEPT_FILE_CHOICES}`;
  }
  if (typeof diagnostic?.guidance === "string" && diagnostic.guidance.trim()) {
    return `${diagnostic.guidance.trim()} ${VME_RENDER_KEPT_FILE_REMOVAL}`;
  }
  // No diagnostic: Recover found no kept file (none was left, or it was removed).
  return "There is no kept video file to import. Render the project again for a complete video.";
}

export function prepareSubtitleTranscription(loaded, settings, placement, makeIdentity) {
  const media = loaded.project.media_bin.find(item => item.artifact_id === settings.inputArtifactId);
  if (!media?.media_type.startsWith("audio/") || !ARTIFACT_ID.test(media.artifact_id)) {
    throw new TypeError("Choose an audio item from this project's media bin.");
  }
  if (!ASR_SIZES.includes(settings.whisperSize)) {
    throw new TypeError("Choose a supported Whisper size.");
  }
  if (!["transcribe", "translate"].includes(settings.task)) throw new TypeError("Choose a transcription task.");
  validateASRRequest(settings.whisperSize, settings.task, settings.language);
  const language = String(settings.language || "").trim();
  if (new TextEncoder().encode(language).length > 32 || /[\u0000-\u001f\u007f]/u.test(language)) {
    throw new TypeError("Language must be a short language code, such as en.");
  }
  const track = Number(placement.subtitleTrack);
  const offset = Number(placement.subtitleOffsetSeconds);
  if (!Number.isSafeInteger(track) || track < 0 || track > 200 ||
      !Number.isFinite(offset) || Math.abs(offset) > 86400) {
    throw new TypeError("Choose a valid text track and subtitle offset.");
  }
  const proof = concurrency(loaded);
  return Object.freeze({
    action: "transcribe_to_subtitles", input_artifact_id: media.artifact_id,
    operation_id: makeIdentity("vme-transcription"),
    idempotency_key: makeIdentity("vme-transcription-idempotency"),
    project: Object.freeze({ ...loaded.selector }),
    ...(loaded.selector.kind === "current"
      ? { expected_change_token: proof.expectedChangeToken }
      : { expected_revision: proof.expectedRevision }),
    whisper_size: settings.whisperSize, language: language || null, task: settings.task,
    track, start_offset_seconds: offset, replace_existing: placement.subtitleReplace === true
  });
}

const SUBTITLE_REQUEST_STORAGE_KEY = "agent-rocko.vme.pending-subtitles.v1";
const MEDIA_UPLOAD_STORAGE_KEY = "agent-rocko.vme.pending-media-upload.v1";

function savedMediaUpload(value) {
  const fields = ["upload_id", "project_key", "file_name", "file_size", "media_type", "last_modified_ms", "sample_sha256"];
  if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).length !== fields.length + 1 || value.version !== 1 ||
      fields.some((key) => !Object.hasOwn(value, key)) ||
      !/^vme-upload-[0-9a-f]{32}$/u.test(value.upload_id) ||
      typeof value.project_key !== "string" ||
      !(value.project_key === "current" || /^named:.{1,96}$/u.test(value.project_key)) ||
      typeof value.file_name !== "string" || !value.file_name || value.file_name.length > 255 ||
      !Number.isSafeInteger(value.file_size) || value.file_size <= 5 * 1048576 || value.file_size > 8589934592 ||
      typeof value.media_type !== "string" || !/^(audio|image|video)\/[A-Za-z0-9.+-]{1,120}$/u.test(value.media_type) ||
      !Number.isSafeInteger(value.last_modified_ms) || value.last_modified_ms < 0 ||
      typeof value.sample_sha256 !== "string" || !/^[0-9a-f]{64}$/u.test(value.sample_sha256)) {
    throw new Error("Saved media upload is malformed.");
  }
  return {
    uploadId: value.upload_id, projectKey: value.project_key, fileName: value.file_name,
    fileSize: value.file_size, mediaType: value.media_type,
    lastModifiedMs: value.last_modified_ms, sampleSha256: value.sample_sha256,
    file: null, registration: null
  };
}

export function readSavedMediaUpload(storage) {
  const raw = storage.getItem(MEDIA_UPLOAD_STORAGE_KEY);
  if (raw === null) return null;
  if (raw.length > 2048) throw new Error("Saved media upload exceeds its bound.");
  return savedMediaUpload(JSON.parse(raw));
}

export function saveMediaUpload(storage, pending) {
  if (pending === null) return storage.removeItem(MEDIA_UPLOAD_STORAGE_KEY);
  const value = {
    version: 1, upload_id: pending.uploadId, project_key: pending.projectKey,
    file_name: pending.fileName, file_size: pending.fileSize,
    media_type: pending.mediaType, last_modified_ms: pending.lastModifiedMs,
    sample_sha256: pending.sampleSha256
  };
  savedMediaUpload(value);
  storage.setItem(MEDIA_UPLOAD_STORAGE_KEY, JSON.stringify(value));
}

export function readSavedSubtitleTranscription(storage) {
  const raw = storage.getItem(SUBTITLE_REQUEST_STORAGE_KEY);
  if (raw === null) return null;
  if (raw.length > 8192) throw new Error("Saved subtitle request exceeds its bound.");
  const saved = JSON.parse(raw);
  const request = saved?.request;
  const fields = ["action", "input_artifact_id", "operation_id", "idempotency_key", "project",
    "whisper_size", "language", "task", "track", "start_offset_seconds", "replace_existing"];
  if (!saved || typeof saved !== "object" || Array.isArray(saved) || saved.version !== 1 ||
      Object.keys(saved).length !== 2 || !request || typeof request !== "object" || Array.isArray(request) ||
      Object.keys(request).length !== fields.length + 1 || fields.some(key => !Object.hasOwn(request, key))) {
    throw new Error("Saved subtitle request is malformed.");
  }
  const project = request.project;
  const current = project?.kind === "current";
  const concurrencyKey = current ? "expected_change_token" : "expected_revision";
  const validIdentity = (value, maximum) => typeof value === "string" && value.length <= maximum &&
    /^[A-Za-z0-9][A-Za-z0-9._:/-]*$/u.test(value);
  if (request.action !== "transcribe_to_subtitles" || !ARTIFACT_ID.test(request.input_artifact_id) ||
      !validIdentity(request.operation_id, 160) || !validIdentity(request.idempotency_key, 256) ||
      !project || typeof project !== "object" || Array.isArray(project) ||
      (current ? Object.keys(project).length !== 1 :
        project.kind !== "named" || Object.keys(project).length !== 2 ||
        typeof project.name !== "string" || !project.name.trim() || project.name.length > 96) ||
      !Object.hasOwn(request, concurrencyKey) ||
      (current ? !validIdentity(request.expected_change_token, 256) :
        !Number.isSafeInteger(request.expected_revision) || request.expected_revision < 0) ||
      !isASRReceiptChoice(request.whisper_size) ||
      !["transcribe", "translate"].includes(request.task) ||
      (request.language !== null && (typeof request.language !== "string" ||
        new TextEncoder().encode(request.language).length > 32 || /[\u0000-\u001f\u007f]/u.test(request.language))) ||
      !Number.isSafeInteger(request.track) || request.track < 0 || request.track > 200 ||
      !Number.isFinite(request.start_offset_seconds) || Math.abs(request.start_offset_seconds) > 86400 ||
      typeof request.replace_existing !== "boolean") {
    throw new Error("Saved subtitle request contains invalid settings.");
  }
  return Object.freeze({ ...request, project: Object.freeze({ ...project }) });
}

export function saveSubtitleTranscription(storage, request) {
  if (request === null) storage.removeItem(SUBTITLE_REQUEST_STORAGE_KEY);
  else {
    const raw = JSON.stringify({ version: 1, request });
    if (raw.length > 8192) throw new Error("Subtitle request exceeds its storage bound.");
    storage.setItem(SUBTITLE_REQUEST_STORAGE_KEY, raw);
  }
}

export function createSubtitleTranscriptionInspector({ loaded, state, busy = false, onSubmit, onEdit, onCancel = null }) {
  const panel = element("details", "vme-import-section");
  panel.open = state.open === true;
  panel.append(element("summary", "", "Create subtitles from audio"));
  panel.addEventListener("toggle", () => { state.open = panel.open; });
  panel.append(element("p", "creator-field-help", "Uses shared Whisper and the text track, offset and replacement settings above. Install and load Whisper in Speech / Runtime first."));
  const frozen = state.pending !== null;
  const fields = element("div", "creator-form-grid two");
  const audioField = field("Audio source", "Transcribes the whole audio item.");
  const audio = element("select", "creator-input");
  audio.setAttribute("aria-label", "Transcription audio source");
  const placeholder = element("option", "", "Choose audio");
  placeholder.value = "";
  audio.append(placeholder);
  for (const item of loaded.project.media_bin.filter(item => item.media_type.startsWith("audio/"))) {
    const option = element("option", "", item.display_name || item.media_id);
    option.value = item.artifact_id;
    audio.append(option);
  }
  audio.value = state.inputArtifactId;
  audio.disabled = busy || frozen;
  audio.addEventListener("change", () => {
    state.inputArtifactId = audio.value;
    submit.disabled = busy || !audio.value;
  });
  audioField.append(audio);
  const modelField = field("Whisper size");
  const model = element("select", "creator-input");
  model.setAttribute("aria-label", "Subtitle Whisper size");
  for (const value of ASR_SIZES) {
    const option = element("option", "", readable(value));
    option.value = value;
    model.append(option);
  }
  model.value = state.whisperSize;
  model.disabled = busy || frozen;
  model.addEventListener("change", () => {
    state.whisperSize = model.value;
    restrictASRTaskOptions(task, model.value);
    state.task = task.value;
    language.placeholder = model.value === "underdog" ? "English only (en)" : "Automatic";
  });
  modelField.append(model);
  const languageField = field("Language", "Leave blank to detect. Use a language code, such as en or es.");
  const language = input();
  language.setAttribute("aria-label", "Subtitle language");
  language.placeholder = "Automatic";
  language.maxLength = 32;
  language.value = state.language;
  language.disabled = busy || frozen;
  language.addEventListener("input", () => { state.language = language.value; });
  languageField.append(language);
  const taskField = field("Task");
  const task = element("select", "creator-input");
  task.setAttribute("aria-label", "Subtitle transcription task");
  for (const [value, label] of [["transcribe", "Keep spoken language"], ["translate", "Translate to English"]]) {
    const option = element("option", "", label);
    option.value = value;
    task.append(option);
  }
  task.value = state.task;
  restrictASRTaskOptions(task, state.whisperSize);
  task.disabled = busy || frozen;
  task.addEventListener("change", () => { state.task = task.value; });
  taskField.append(task);
  fields.append(audioField, modelField, languageField, taskField);
  const actions = element("div", "creator-actions");
  const submit = button(busy ? "Working…" : frozen ? "Retry saved request" : "Create subtitles", "button primary");
  const sameProject = !frozen || selectorKey(state.pending.project) === selectorKey(loaded.selector);
  submit.disabled = busy || Boolean(state.recoveryError) || !sameProject || (!frozen && !state.inputArtifactId);
  submit.addEventListener("click", onSubmit);
  actions.append(submit);
  if (busy && onCancel) {
    const stop = button("Stop waiting", "button secondary");
    stop.addEventListener("click", onCancel);
    actions.append(stop);
  }
  if (frozen || state.recoveryError) {
    const message = element("p", "inline-notice", state.recoveryError || (sameProject
      ? "Retry uses the original audio, settings and project revision. Editing settings starts a separate request; retry first if the outcome is uncertain."
      : `This unfinished request belongs to ${state.pending.project.name || "the current project"}. Reopen it to retry, or edit settings for a new request.`));
    message.setAttribute("role", "status");
    panel.append(message);
    const edit = button("Edit settings", "button secondary");
    edit.disabled = busy;
    edit.addEventListener("click", onEdit);
    actions.append(edit);
  }
  panel.append(fields, actions);
  if (state.lastResult) {
    const { cueCount, track, revision } = state.lastResult;
    const notice = element("p", "inline-notice",
      `${cueCount} subtitle clip${cueCount === 1 ? "" : "s"} added to text track ${track}. Project revision ${revision}.`);
    notice.setAttribute("role", "status");
    panel.append(notice);
  }
  return panel;
}

const LIGHT_FLASH_NUMBERS = Object.freeze([
  ["strength", "Strength", 1, 0, 2], ["rate", "Flashes / second", 6, 0.5, 30],
  ["duty", "Pulse width", 0.18, 0.02, 0.8], ["phase", "Phase", 0, 0, 1],
  ["decay", "Decay", 0.4, 0, 1], ["brightness", "Brightness", 0.45, -0.8, 0.8],
  ["color_mix", "Color mix", 0.35, 0, 1]
]);

export function createLightFlashInspector({ clip, state, busy = false, onPrepare }) {
  if (!clip?.id || ["audio", "text"].includes(clip.type)) throw new TypeError("Light flash needs a visual clip");
  const effects = clip.effects ?? [];
  if (!Array.isArray(effects)) throw new TypeError("Clip effects must be a list");
  const signature = JSON.stringify(effects);
  const isFlash = effect => String(effect?.type || "").toLowerCase() === "light_flash";
  const indices = effects.flatMap((effect, index) => isFlash(effect) ? [index] : []);
  if (state.clipId && state.clipId !== clip.id) throw new TypeError("Effect draft belongs to another clip");
  const reset = () => {
    state.clipId = clip.id; state.signature = signature; state.dirty = false;
    state.selected = indices.length ? String(indices[0]) : "new"; state.drafts = new Map();
  };
  if (!state.clipId || (state.signature !== signature && !state.dirty)) reset();
  const root = element("details", "vme-light-flash"); root.open = state.open === true;
  root.append(element("summary", "", "Light flash"));
  root.addEventListener("toggle", () => { if (root.isConnected) state.open = root.open; });
  const content = element("div", "work-stack"); root.append(content);
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "This clip's effects changed. Your draft is retained; reload effects before preparing another edit."));
      const reload = button("Reload effects", "button secondary"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    const pickField = field("Flash instance", "Choose the effect to edit, or add another flash.");
    const pick = element("select", "creator-input"); pick.setAttribute("aria-label", "Flash instance");
    for (const [ordinal, index] of indices.entries()) {
      const option = element("option", "", `Flash ${ordinal + 1} (effect ${index + 1})`);
      option.value = String(index); pick.append(option);
    }
    const add = element("option", "", "New light flash"); add.value = "new"; pick.append(add);
    pick.value = state.selected; pick.disabled = busy;
    pick.addEventListener("change", () => { state.selected = pick.value; draw(); });
    pickField.append(pick); content.append(pickField);
    if (!state.drafts.has(state.selected)) {
      const original = state.selected === "new" ? {} : effects[Number(state.selected)];
      state.drafts.set(state.selected, { enabled: original.enabled !== false,
        flash_mode: original.flash_mode ?? "white", flash_color: original.flash_color ?? "#ffffff",
        ...Object.fromEntries(LIGHT_FLASH_NUMBERS.map(([key, _label, fallback]) => [key, String(original[key] ?? fallback)])) });
    }
    const draft = state.drafts.get(state.selected);
    const grid = element("div", "creator-form-grid two");
    const enabled = input("checkbox"); enabled.className = ""; enabled.checked = draft.enabled; enabled.disabled = busy;
    enabled.setAttribute("aria-label", "Enable light flash");
    enabled.addEventListener("change", () => { draft.enabled = enabled.checked; state.dirty = true; error.hidden = true; });
    const enabledField = element("label", "creator-check"); enabledField.append(enabled, element("span", "", "Enable light flash")); grid.append(enabledField);
    const mode = element("select", "creator-input"); mode.setAttribute("aria-label", "Flash mode");
    for (const key of ["white", "black", "color", "invert"]) {
      const option = element("option", "", readable(key)); option.value = key; mode.append(option);
    }
    mode.value = draft.flash_mode; mode.disabled = busy;
    mode.addEventListener("change", () => { draft.flash_mode = mode.value; state.dirty = true; error.hidden = true; });
    const modeField = field("Mode"); modeField.append(mode); grid.append(modeField);
    for (const [key, label, _fallback, minimum, maximum] of LIGHT_FLASH_NUMBERS) {
      const shell = field(label, `${minimum} to ${maximum}`), control = input("number");
      control.min = String(minimum); control.max = String(maximum); control.step = "any";
      control.value = draft[key]; control.disabled = busy; control.setAttribute("aria-label", label);
      control.addEventListener("input", () => { draft[key] = control.value; state.dirty = true; error.hidden = true; });
      shell.append(control); grid.append(shell);
    }
    const color = input("color"); color.value = draft.flash_color; color.disabled = busy;
    color.setAttribute("aria-label", "Flash color");
    color.addEventListener("input", () => { draft.flash_color = color.value; state.dirty = true; error.hidden = true; });
    const colorField = field("Color", "Used by Color mode."); colorField.append(color); grid.append(colorField);
    const error = element("p", "inline-error"); error.setAttribute("role", "alert"); error.hidden = true;
    const prepare = button("Prepare flash", "button primary"); prepare.disabled = busy;
    prepare.addEventListener("click", () => {
      error.textContent = ""; error.hidden = true;
      try {
        const values = { enabled: draft.enabled, flash_mode: draft.flash_mode, flash_color: draft.flash_color };
        if (!["white", "black", "color", "invert"].includes(values.flash_mode)) throw new TypeError("Choose a supported flash mode.");
        if (!/^#[0-9a-f]{6}$/i.test(values.flash_color)) throw new TypeError("Choose a six-digit flash color.");
        for (const [key, label, _fallback, minimum, maximum] of LIGHT_FLASH_NUMBERS) {
          const value = Number(draft[key]);
          if (!String(draft[key]).trim() || !Number.isFinite(value) || value < minimum || value > maximum) {
            throw new TypeError(`${label} must be between ${minimum} and ${maximum}.`);
          }
          values[key] = value;
        }
        const next = structuredClone(effects);
        if (state.selected === "new") next.push({ type: "light_flash", ...values });
        else {
          const index = Number(state.selected);
          if (!Number.isSafeInteger(index) || !isFlash(next[index])) throw new TypeError("Choose an existing light flash.");
          next[index] = { ...next[index], ...values };
        }
        onPrepare({ type: "update_clip", clip_id: clip.id, patch: { effects: next } });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    content.append(grid, error, prepare);
  }
  draw();
  return { element: root, capture: () => { state.open = root.open; } };
}

const TEXTURE_EFFECTS = Object.freeze({
  ...Object.fromEntries([
    ["cinematic", "Cinematic", -0.3, 0.3], ["matte", "Matte", -0.3, 0.3],
    ["brightness_contrast", "Brightness and contrast", -0.6, 0.6]
  ].map(([type, label, low, high]) => [type, { label, numbers: [
    ["strength", "Strength", 1, 0, 2], ["brightness", "Brightness", "", low, high],
    ["contrast", "Contrast", "", 0.1, 3],
    ...(type === "brightness_contrast" ? [] : [["saturation", "Saturation", "", 0, 4]])
  ], optionalNumbers: type === "brightness_contrast" ? ["brightness", "contrast"] : ["brightness", "contrast", "saturation"],
  help: "Leave an adjustment blank to follow strength. Contrast and saturation 1 are neutral; brightness 0 is neutral." }])),
  ...Object.fromEntries([["film_warm", "Warm film", 0.6], ["film_cool", "Cool film", -0.6]].map(([type, label, shift]) => [type, {
    label, numbers: [["strength", "Strength", 1, 0, 2], ["contrast", "Contrast", "", 0.1, 3],
      ["saturation", "Saturation", "", 0, 4], ["temperature_shift", "Temperature", shift, -1, 1]],
    optionalNumbers: ["contrast", "saturation"], help: "Blank contrast and saturation follow strength. Negative temperature cools the picture; positive warms it."
  }])),
  ...Object.fromEntries([
    ["saturate", "Saturation", "saturation", "Saturation", 0, 4, "1 preserves the original saturation."],
    ["exposure", "Exposure", "brightness", "Brightness", -0.8, 0.8, "0 is neutral; negative values darken the picture."],
    ["gamma", "Gamma", "gamma", "Gamma", 0.1, 3, "1 is neutral; larger values brighten midtones."],
    ["hue_shift", "Hue shift", "degrees", "Hue (degrees)", -360, 360, "0 preserves the original colors."]
  ].map(([type, label, key, caption, low, high, help]) => [type, {
    label, numbers: [["strength", "Strength", 1, 0, 2], [key, caption, "", low, high]],
    optionalNumbers: [key], help: `${help} Leave the adjustment blank to follow strength.`
  }])),
  ...Object.fromEntries([["grayscale", "Grayscale"], ["sepia", "Sepia"], ["invert", "Invert colors"]].map(([type, label]) => [type, {
    label, numbers: [], help: "Use Enabled to switch this effect on or off."
  }])),
  temperature: { label: "Temperature and tint", numbers: [
    ["strength", "Strength", 1, 0, 2], ["temperature_shift", "Temperature", "", -1, 1], ["tint", "Tint", 0, -1, 1]
  ], optionalNumbers: ["temperature_shift"], help: "Negative temperature is cooler; positive is warmer. Negative tint adds magenta; positive adds green. Blank temperature follows strength." },
  blur: { label: "Blur", numbers: [
    ["strength", "Strength", 1, 0, 2], ["radius", "Radius", 5, 0, 32], ["passes", "Passes", 1, 1, 3],
    ["angle", "Angle (degrees)", 45, 0, 360], ["center_x", "Horizontal center", 0.5, 0, 1], ["center_y", "Vertical center", 0.5, 0, 1]
  ], choice: ["blur_mode", "Blur style", [["box", "Box"], ["gaussian", "Gaussian"], ["directional", "Directional"], ["zoom", "Zoom"], ["radial", "Radial"]]],
  help: "Radius is pixels. Passes affect Box and Gaussian. Angle sets direction; Zoom and Radial derive it from an off-center position." },
  sharpen: { label: "Sharpen", numbers: [
    ["strength", "Strength", 1, 0, 2], ["sharpness", "Sharpness", "", 0.1, 3],
    ["kernel", "Kernel size", 5, 3, 11], ["chroma", "Color sharpness", 0, 0, 3], ["threshold", "Attenuation", 0, 0, 1]
  ], optionalNumbers: ["sharpness"],
  help: "Blank sharpness follows strength. Kernel size is rounded to an odd number of pixels; larger kernels affect wider edges. Attenuation reduces both sharpening amounts." },
  grain: { label: "Grain", numbers: [
    ["strength", "Strength", 1, 0, 2], ["noise", "Noise amount", "", 0, 30],
    ["blend_opacity", "Opacity", 1, 0, 1], ["seed", "Seed", 0, 0, 999999]
  ], optionalNumbers: ["noise"], toggles: [["temporal", "Change each frame", 1], ["uniform", "Uniform noise", 1]],
  help: "Blank noise amount follows strength. A nonzero seed repeats the noise. Static noise uses the uniform distribution." },
  glow: { label: "Glow", numbers: [
    ["strength", "Strength", 1, 0, 2], ["glow_radius", "Radius", 10, 0, 32],
    ["glow_intensity", "Intensity", 0.65, 0, 2], ["color_mix", "Color mix", 0, 0, 1]
  ], color: ["glow_color", "Glow color", "#ffffff"], help: "Radius softens the picture; intensity brightens it. Color mix adds the selected tint." },
  vignette: { label: "Vignette", numbers: [
    ["strength", "Strength", 1, 0, 2], ["intensity", "Intensity", 1, 0, 2], ["angle", "Angle", "", 0.35, 1.25],
    ["center_x", "Horizontal center", 0.5, 0, 1], ["center_y", "Vertical center", 0.5, 0, 1], ["color_mix", "Color mix", 0, 0, 1]
  ], optionalNumbers: ["angle"], color: ["vignette_color", "Vignette color", "#000000"],
  choice: ["vignette_mode", "Vignette style", [["dark", "Dark"], ["spotlight", "Spotlight"], ["light", "Light"]]],
  help: "Blank angle follows strength and intensity. Strength animation also controls angle. Centers range from 0 to 1; color mix tints the picture." },
  chromatic_aberration: { label: "Chromatic aberration", numbers: [
    ["strength", "Strength", 1, 0, 2], ["offset", "Color separation", 8, 0, 48], ["angle", "Angle (degrees)", 0, -180, 180],
    ["red_scale", "Red amount", 1, 0, 2], ["blue_scale", "Blue amount", 1, 0, 2],
    ["jitter", "Pulse fraction", 0, 0, 1], ["jitter_rate", "Pulses per second", 12, 1, 30]
  ], choice: ["edge_wrap", "Edges", [[0, "Extend edge"], [1, "Wrap around"]]],
  help: "Separation is pixels. A zero pulse fraction keeps the separation steady." },
  pixelate: { label: "Pixelate", numbers: [
    ["strength", "Strength", 1, 0, 2], ["pixel_size", "Pixel size", 16, 1, 128], ["mix", "Amount", 1, 0, 1]
  ], choice: ["pixel_mode", "Pixel color", [["avg", "Average"], ["min", "Darkest"], ["max", "Brightest"]]],
  help: "Pixel size is scaled by strength and amount." },
  posterize: { label: "Posterize", numbers: [
    ["strength", "Strength", 1, 0, 2], ["levels", "Color levels", 32, 2, 256], ["mix", "Amount", 1, 0, 1],
    ["steps", "Refinement steps", 2, 1, 8], ["seed", "Seed", 0, 0, 999999]
  ], choice: ["posterize_mode", "Palette", [["color", "Color"], ["luma", "Grayscale"]]],
  help: "Fewer levels simplify the palette. More refinement steps take longer; seed controls palette repeatability." },
  edge_detect: { label: "Edge detection", numbers: [
    ["strength", "Strength", 1, 0, 2], ["low_threshold", "Low threshold", "", 0.01, 0.5],
    ["high_threshold", "High threshold", 0.42, 0.05, 1], ["mix", "Contrast amount", 1, 0, 1]
  ], optionalNumbers: ["low_threshold", "high_threshold"],
  choice: ["edge_mode", "Edge style", [["wires", "Wires"], ["color", "Color"], ["canny", "Canny"]]],
  help: "Blank thresholds follow strength. High threshold is at least the low threshold. Contrast amount adjusts the resulting edges." },
  emboss: { label: "Emboss", numbers: [
    ["strength", "Strength", 1, 0, 2], ["low_threshold", "Low threshold", 0.08, 0.01, 0.5],
    ["high_threshold", "High threshold", 0.36, 0.05, 1], ["contrast", "Contrast", 1.12, 0.1, 3], ["mix", "Contrast amount", 1, 0, 1]
  ], choice: ["edge_mode", "Edge style", [["color", "Color"], ["wires", "Wires"], ["canny", "Canny"]]],
  help: "Highlights edges with the selected style and contrast. High threshold is at least the low threshold." },
  lens_distortion: { label: "Lens distortion", numbers: [
    ["strength", "Strength", 1, 0, 2], ["distortion", "Distortion", 0.25, 0, 1], ["edge_stretch", "Edge stretch", 0, -1, 1],
    ["center_x", "Horizontal center", 0.5, 0, 1], ["center_y", "Vertical center", 0.5, 0, 1]
  ], choice: ["lens_mode", "Lens style", [["barrel", "Barrel"], ["pincushion", "Pincushion"]]],
  help: "Bend around the selected center. Negative edge stretch reverses the edge correction." },
  mirror: { label: "Mirror", numbers: [["strength", "Strength", 1, 0, 2], ["split_center", "Split position", 0.5, 0, 1]],
    choice: ["mirror_mode", "Mirror direction", [["horizontal", "Horizontal"], ["vertical", "Vertical"], ["quadrant", "Four quadrants"]]],
    help: "Split position runs from 0 to 1 along the selected axis. Any positive strength enables mirroring." },
  ...Object.fromEntries([
    ["camera_push_in", "Push in"], ["camera_push_out", "Pull out"],
    ["camera_pan_left", "Pan left"], ["camera_pan_right", "Pan right"],
    ["camera_pan_up", "Pan up"], ["camera_pan_down", "Pan down"]
  ].map(([type, label]) => [type, { label, numbers: [
    ["zoom", "Zoom amount", 0.14, 0, 0.5], ["center_x", "Horizontal center", 0.5, 0, 1],
    ["center_y", "Vertical center", 0.5, 0, 1], ["smear", "Motion trails", 0, 0, 1]
  ], choice: ["easing", "Easing", [["linear", "Linear"], ["ease_in", "Ease in"], ["ease_out", "Ease out"], ["ease_in_out", "Ease in and out"]]],
  help: "Motion spans the clip. Zoom 0.1 adds 10%; centers range from 0 (left/top) to 1 (right/bottom). A pan moves along its selected axis." }])),
  camera_shake: { label: "Camera shake", numbers: [
    ["strength", "Strength", 1, 0, 2], ["rate", "Shakes per second", 8, 0.5, 30],
    ["amplitude", "Movement", 8, 0, 32], ["smear", "Motion trails", 0, 0, 1]
  ], help: "Movement is pixels, limited to the frame margin. A small crop prevents exposed edges." },
  zoom_blur: { label: "Zoom blur", numbers: [
    ["strength", "Strength", 1, 0, 2], ["zoom", "Zoom amount", 0.14, 0, 0.5],
    ["radius", "Blur radius", 8, 0, 32], ["pulse", "Pulse amount", 0, 0, 1],
    ["pulse_rate", "Pulses per second", 4, 0.5, 30],
    ["center_x", "Horizontal center", 0.5, 0, 1], ["center_y", "Vertical center", 0.5, 0, 1]
  ], help: "Zoom toward the selected center, soften the image and optionally pulse the zoom. Centers range from 0 to 1." },
  strobe: { label: "Strobe", numbers: [
    ["strength", "Strength", 1, 0, 2], ["rate", "Flashes per second", 6, 0.5, 30],
    ["duty", "Flash fraction", 0.18, 0.02, 0.8], ["phase", "Cycle offset", 0, 0, 1],
    ["high_brightness", "Peak brightness", "", -0.95, 0.95],
    ["low_brightness", "Between flashes", 0, -0.95, 0.95], ["flicker", "Flicker", 0, 0, 1]
  ], optionalNumbers: ["high_brightness"], color: ["flash_color", "Flash color", "#ffffff"],
  choice: ["flash_mode", "Flash style", [["white", "White"], ["black", "Black"], ["color", "Color"], ["invert", "Invert"]]],
  help: "Leave peak brightness blank to follow strength and flash style. A negative brightness darkens the picture. Color applies to the Color style." },
  glitch: { label: "Glitch", numbers: [
    ["strength", "Strength", 1, 0, 2], ["rate", "Bursts per second", 9, 0.5, 30],
    ["seed", "Seed", 0, 0, 999999], ["line_tears", "Burst fraction", 0.45, 0, 1],
    ["chroma_shift", "Color separation", 12, 0, 64], ["block_shift", "Band height", 18, 0, 64],
    ["dropout", "Noise amount", 0.25, 0, 1]
  ], help: "Moving bands and color bursts. Seed makes the noise repeatable; band height and color separation are pixels." },
  vhs_damage: { label: "VHS damage", numbers: [
    ["strength", "Strength", 1, 0, 2], ["noise", "Noise amount", 12, 0, 30],
    ["line_opacity", "Line opacity", 0.18, 0, 0.8], ["roll_speed", "Roll speed", 12, -60, 60],
    ["chroma_smear", "Color smear", 10, 0, 64], ["tape_wobble", "Tracking speed", 0.35, 0, 1],
    ["tracking_bars", "Tracking bands", 0.25, 0, 1]
  ], help: "Roll speed is pixels per second; negative values reverse the lines. Tracking speed controls the moving bright bands." },
  scanlines: { label: "Scanlines", numbers: [
    ["spacing", "Line spacing", 4, 2, 24],
    ["thickness", "Line width", 1, 1, 6], ["line_opacity", "Line opacity", 0.16, 0, 0.8],
    ["scroll_speed", "Scroll speed", 0, -60, 60], ["flicker", "Flicker", 0, 0, 1],
    ["rgb_split", "Color separation", 0, 0, 16]
  ], help: "Scroll speed is pixels per second; negative values move upward. Spacing and width are pixels; opacity sets how dark the lines appear." },
  rgb_jitter: { label: "RGB jitter", numbers: [
    ["strength", "Strength", 1, 0, 2], ["split_amount", "Color separation", 12, 0, 48],
    ["jitter_rate", "Pulses per second", 12, 1, 30], ["burst_width", "Pulse fraction", 0.35, 0.02, 1]
  ], choice: ["edge_wrap", "Edges", [[0, "Extend edge"], [1, "Wrap around"]]],
  help: "Separate color channels during each pulse. Pulse fraction sets how much of each cycle is active." },
  echo_trails: { label: "Echo trails", numbers: [
    ["strength", "Strength", 1, 0, 2], ["frames", "Trail frames", 5, 2, 12],
    ["decay", "Persistence", 0.65, 0, 1], ["mix", "Trail mix", 0.75, 0, 1]
  ], choice: ["trail_mode", "Trail style", [["mix", "Blend"], ["ghost", "Ghost"], ["darken", "Light persistence"]]],
  help: "Blend up to 12 recent frames. Higher persistence retains older frames; duration and audio timing stay unchanged." }
});

export function createTextureEffectInspector({ clip, state = {}, busy = false, onPrepare }) {
  if (!clip?.id || ["audio", "text"].includes(clip.type)) throw new TypeError("Visual effects need a visual clip");
  const effects = clip.effects ?? [];
  if (!Array.isArray(effects)) throw new TypeError("Clip effects must be a list");
  const signature = JSON.stringify(effects);
  const effectType = effect => String(effect?.type || "").toLowerCase();
  const indices = effects.flatMap((effect, index) => Object.hasOwn(TEXTURE_EFFECTS, effectType(effect)) ? [index] : []);
  if (state.clipId && state.clipId !== clip.id) throw new TypeError("Effect draft belongs to another clip");
  const reset = () => {
    state.clipId = clip.id; state.signature = signature; state.dirty = false;
    state.selected = indices.length ? String(indices[0]) : "new:scanlines"; state.drafts = new Map();
  };
  if (!state.clipId || (state.signature !== signature && !state.dirty)) reset();
  const root = element("details", "vme-texture-effects"); root.open = state.open === true;
  root.append(element("summary", "", "Visual effects"));
  root.addEventListener("toggle", () => { if (root.isConnected) state.open = root.open; });
  const content = element("div", "work-stack"); root.append(content);
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "This clip's effects changed. Reload to edit the saved version."));
      const reload = button("Reload effects", "button secondary"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    const shell = field("Effect"), select = element("select", "creator-input");
    select.setAttribute("aria-label", "Visual effect"); select.disabled = busy;
    for (const index of indices) {
      const option = element("option", "", `${TEXTURE_EFFECTS[effectType(effects[index])].label} (effect ${index + 1})`);
      option.value = String(index); select.append(option);
    }
    for (const [type, spec] of Object.entries(TEXTURE_EFFECTS)) {
      const option = element("option", "", `Add ${spec.label.toLowerCase()}`); option.value = `new:${type}`; select.append(option);
    }
    select.value = state.selected;
    select.addEventListener("change", () => { state.selected = select.value; draw(); });
    shell.append(select); content.append(shell);
    const adding = state.selected.startsWith("new:");
    const original = adding ? { type: state.selected.slice(4) } : effects[Number(state.selected)];
    const type = effectType(original);
    const spec = Object.hasOwn(TEXTURE_EFFECTS, type) ? TEXTURE_EFFECTS[type] : null;
    if (!spec) throw new TypeError("Choose a supported visual effect");
    if (!state.drafts.has(state.selected)) {
      const draft = { enabled: original.enabled !== false,
        ...Object.fromEntries(spec.numbers.map(([key, _label, fallback]) => [key, String(original[key] ?? fallback)])) };
      if (type === "scanlines" && original.line_opacity == null) {
        draft.line_opacity = String(Math.max(0, Math.min(0.35, Number(original.strength ?? 1) * 0.16)));
      }
      if (type.startsWith("camera_") && type !== "camera_shake" && original.zoom == null) {
        const value = Number(original.strength ?? 1), strength = Number.isFinite(value) ? Math.max(0, Math.min(2, value)) : 1;
        draft.zoom = String(Number(Math.max(0, Math.min(0.5, 0.04 + strength * 0.10)).toFixed(6)));
      }
      if (spec.choice) draft[spec.choice[0]] = String(original[spec.choice[0]] ?? spec.choice[2][0][0]);
      if (spec.color) draft[spec.color[0]] = /^#[0-9a-f]{6}$/i.test(original[spec.color[0]] || "") ? original[spec.color[0]] : spec.color[2];
      for (const [key, _label, fallback] of spec.toggles || []) draft[key] = Number(original[key] ?? fallback) >= 0.5;
      state.drafts.set(state.selected, draft);
    }
    const draft = state.drafts.get(state.selected);
    const grid = element("div", "creator-form-grid two");
    const error = element("p", "inline-error"); error.setAttribute("role", "alert"); error.hidden = true;
    const changed = () => { state.dirty = true; error.hidden = true; };
    const enabled = input("checkbox"); enabled.className = ""; enabled.checked = draft.enabled; enabled.disabled = busy;
    enabled.setAttribute("aria-label", "Enable texture effect");
    enabled.addEventListener("change", () => { draft.enabled = enabled.checked; changed(); });
    const check = element("label", "creator-check"); check.append(enabled, element("span", "", "Enabled")); grid.append(check);
    for (const [key, label] of spec.toggles || []) {
      const control = input("checkbox"), row = element("label", "creator-check");
      control.className = ""; control.checked = draft[key]; control.disabled = busy; control.setAttribute("aria-label", label);
      control.addEventListener("change", () => { draft[key] = control.checked; changed(); });
      row.append(control, element("span", "", label)); grid.append(row);
    }
    if (spec.choice) {
      const [key, label, options] = spec.choice, choice = element("select", "creator-input");
      choice.setAttribute("aria-label", label); choice.disabled = busy;
      for (const [value, caption] of options) { const option = element("option", "", caption); option.value = String(value); choice.append(option); }
      choice.value = draft[key];
      choice.addEventListener("change", () => { draft[key] = choice.value; changed(); });
      const row = field(label); row.append(choice); grid.append(row);
    }
    if (spec.color) {
      const [key, label] = spec.color, control = input("color"), row = field(label);
      control.value = draft[key]; control.disabled = busy; control.setAttribute("aria-label", label);
      control.addEventListener("input", () => { draft[key] = control.value; changed(); });
      row.append(control); grid.append(row);
    }
    for (const [key, label, _fallback, minimum, maximum] of spec.numbers) {
      const control = input("number"), row = field(label, `${minimum} to ${maximum}${spec.optionalNumbers?.includes(key) ? "; blank: automatic" : ""}`);
      control.value = draft[key]; control.min = String(minimum); control.max = String(maximum);
      control.step = ["spacing", "thickness", "frames", "split_amount", "rgb_split", "seed", "noise", "chroma_shift", "block_shift", "chroma_smear", "passes", "levels", "steps", "pixel_size", "kernel"].includes(key) ? "1" : "any";
      control.disabled = busy; control.setAttribute("aria-label", label);
      control.addEventListener("input", () => { draft[key] = control.value; changed(); }); row.append(control); grid.append(row);
    }
    const prepare = button("Prepare effect", "button primary"); prepare.disabled = busy;
    prepare.addEventListener("click", () => {
      error.hidden = true;
      try {
        const values = { type, enabled: draft.enabled };
        for (const [key] of spec.toggles || []) values[key] = draft[key] ? 1 : 0;
        for (const [key, label, _fallback, minimum, maximum] of spec.numbers) {
          if (spec.optionalNumbers?.includes(key) && !String(draft[key]).trim()) continue;
          const value = Number(draft[key]);
          if (!String(draft[key]).trim() || !Number.isFinite(value) || value < minimum || value > maximum) {
            throw new TypeError(`${label} must be between ${minimum} and ${maximum}.`);
          }
          values[key] = value;
        }
        if (spec.choice) {
          const option = spec.choice[2].find(([value]) => String(value) === draft[spec.choice[0]]);
          if (!option) throw new TypeError(`Choose a supported ${spec.choice[1].toLowerCase()}.`);
          values[spec.choice[0]] = option[0];
        }
        if (spec.color) {
          const [key, label] = spec.color;
          if (!/^#[0-9a-f]{6}$/i.test(draft[key])) throw new TypeError(`Choose a valid ${label.toLowerCase()}.`);
          values[key] = draft[key];
        }
        const next = structuredClone(effects);
        if (adding) {
          const keyIndex = next.findIndex(effect => effect?.enabled !== false && effectType(effect) === "key_color");
          next.splice(keyIndex < 0 ? next.length : keyIndex, 0, values);
        } else {
          next[Number(state.selected)] = { ...original, ...values };
          for (const key of spec.optionalNumbers || []) {
            if (!String(draft[key]).trim()) delete next[Number(state.selected)][key];
          }
        }
        onPrepare({ type: "update_clip", clip_id: clip.id, patch: { effects: next } });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    content.append(grid, element("p", "creator-field-help", spec.help), error, prepare);
  }
  draw();
  return { element: root, capture: () => { state.open = root.open; } };
}

const KEY_COLOR_NUMBERS = Object.freeze([
  ["similarity", "Color tolerance", 0.25, 0.01, 1],
  ["blend", "Edge softness", 0.05, 0, 1],
  ["spill_suppression", "Spill suppression", 0, 0, 1]
]);
const KEY_COLOR_MODES = Object.freeze({ transparent: "Remove color", invert: "Keep color", matte: "Matte", inverse_matte: "Inverse matte" });
const KEY_COLOR_ANIMATION = new Set([
  "opacity", "transform.opacity", "transform.x", "transform.y",
  "brightness_contrast.strength", "exposure.strength",
  "saturate.strength", "hue_shift.strength"
]);

export function createKeyColorInspector({ clip, state = {}, busy = false, onPrepare }) {
  if (!clip?.id || !["video", "image"].includes(clip.type)) throw new TypeError("Color key needs an image or video clip");
  const effects = clip.effects ?? [];
  if (!Array.isArray(effects)) throw new TypeError("Clip effects must be a list");
  const signature = JSON.stringify(effects);
  const indices = effects.flatMap((effect, index) => String(effect?.type).toLowerCase() === "key_color" ? [index] : []);
  if (state.clipId && state.clipId !== clip.id) throw new TypeError("Color-key draft belongs to another clip");
  const reset = () => { state.clipId = clip.id; state.signature = signature; state.dirty = false;
    state.selected = indices.length ? String(indices[0]) : "new"; state.drafts = new Map(); };
  if (!state.clipId || (state.signature !== signature && !state.dirty)) reset();
  const root = element("details", "vme-color-key"); root.open = state.open === true;
  root.append(element("summary", "", "Color key"));
  root.addEventListener("toggle", () => { if (root.isConnected) state.open = root.open; });
  const content = element("div", "work-stack"); root.append(content);
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "This clip's effects changed. Your draft is retained; reload before preparing another edit."));
      const reload = button("Reload color keys"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    const pickField = field("Color-key instance"), pick = element("select", "creator-input");
    pick.setAttribute("aria-label", "Color-key instance"); pick.disabled = busy;
    for (const [value, label] of [...indices.map((index, ordinal) => [String(index), `Key ${ordinal + 1} (effect ${index + 1})`]), ["new", "New color key"]]) {
      const option = element("option", "", label); option.value = value; pick.append(option);
    }
    pick.value = state.selected; pick.addEventListener("change", () => { state.selected = pick.value; draw(); });
    pickField.append(pick); content.append(pickField);
    const original = state.selected === "new" ? {} : effects[Number(state.selected)];
    if (!state.drafts.has(state.selected)) state.drafts.set(state.selected, {
      enabled: original.enabled !== false, key_mode: original.key_mode ?? "transparent", color: original.color ?? "#00ff00",
      ...Object.fromEntries(KEY_COLOR_NUMBERS.map(([key, _label, fallback]) => [key, String(original[key] ?? fallback)]))
    });
    const draft = state.drafts.get(state.selected), grid = element("div", "creator-form-grid two");
    const error = element("p", "inline-error"); error.hidden = true; error.setAttribute("role", "alert");
    const set = (key, value) => { draft[key] = value; state.dirty = true; error.hidden = true; };
    const modeField = field("Mode"), mode = element("select", "creator-input"); mode.setAttribute("aria-label", "Key mode"); mode.disabled = busy;
    for (const [value, label] of Object.entries(KEY_COLOR_MODES)) { const option = element("option", "", label); option.value = value; mode.append(option); }
    mode.value = draft.key_mode; mode.addEventListener("change", () => set("key_mode", mode.value)); modeField.append(mode); grid.append(modeField);
    const colorField = field("Key color"), color = input("color"); color.value = draft.color; color.disabled = busy; color.setAttribute("aria-label", "Key color");
    color.addEventListener("input", () => set("color", color.value)); colorField.append(color); grid.append(colorField);
    for (const [key, label, _fallback, minimum, maximum] of KEY_COLOR_NUMBERS) {
      const shell = field(label, `${minimum} to ${maximum}`), control = input("number");
      control.value = draft[key]; control.min = String(minimum); control.max = String(maximum);
      control.step = ["spacing", "thickness", "frames", "split_amount", "rgb_split"].includes(key) ? "1" : "any";
      control.disabled = busy; control.setAttribute("aria-label", label);
      control.addEventListener("input", () => set(key, control.value)); shell.append(control); grid.append(shell);
    }
    const enabledField = element("label", "creator-check"), enabled = input("checkbox"); enabled.className = "";
    enabled.checked = draft.enabled; enabled.disabled = busy; enabled.setAttribute("aria-label", "Enable color key");
    enabled.addEventListener("change", () => set("enabled", enabled.checked)); enabledField.append(enabled, element("span", "", "Enable color key")); grid.append(enabledField);
    const prepare = button("Prepare color key", "button primary"); prepare.disabled = busy;
    prepare.addEventListener("click", () => {
      error.hidden = true;
      try {
        if (!Object.hasOwn(KEY_COLOR_MODES, draft.key_mode)) throw new TypeError("Choose a supported key mode.");
        if (!/^#[0-9a-f]{6}$/i.test(draft.color)) throw new TypeError("Choose a six-digit key color.");
        const values = { type: "key_color", strength: 1, enabled: draft.enabled, key_mode: draft.key_mode, color: draft.color };
        for (const [key, label, _fallback, minimum, maximum] of KEY_COLOR_NUMBERS) {
          const value = Number(draft[key]);
          if (!String(draft[key]).trim() || !Number.isFinite(value) || value < minimum || value > maximum) throw new TypeError(`${label} must be between ${minimum} and ${maximum}.`);
          values[key] = value;
        }
        if (Object.keys(original).some(key => !Object.hasOwn(values, key))) throw new TypeError("This key has advanced fields. They are preserved; inspect them in JSON Studio.");
        const next = structuredClone(effects), index = state.selected === "new" ? next.length : Number(state.selected);
        if (state.selected !== "new" && !indices.includes(index)) throw new TypeError("Choose an existing color key.");
        if (values.enabled && (next.slice(index + 1).some(effect => effect?.enabled !== false) ||
          next.slice(0, index).some(effect => effect?.enabled !== false && String(effect?.type).toLowerCase() === "key_color"))) {
          throw new TypeError("Only one color key can be enabled, as the final effect. Disable or remove the other key/effects first.");
        }
        if (values.enabled && clip.keyframes?.some(group => !KEY_COLOR_ANIMATION.has(String(group?.property).toLowerCase()))) throw new TypeError("Color key supports opacity, position and grade animation only.");
        next[index] = { ...original, ...values };
        onPrepare({ type: "update_clip", clip_id: clip.id, patch: { effects: next } });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    const actions = element("div", "creator-actions"); actions.append(prepare);
    if (state.selected !== "new") { const remove = button("Prepare key removal", "button secondary"); remove.disabled = busy;
      remove.addEventListener("click", () => onPrepare({ type: "update_clip", clip_id: clip.id,
        patch: { effects: structuredClone(effects.filter((_effect, index) => index !== Number(state.selected))) } })); actions.append(remove); }
    content.append(grid, element("p", "creator-field-help", "Remove color makes matching pixels transparent; Keep color retains them. Matte modes show the mask. Tolerance widens the color match; softness smooths its edge; spill reduces the key-color cast. Keying supports clip blend modes, opacity, position and grade animation, opacity and position beat bindings, and cut or opacity-fade endpoints. Render preflight verifies composition."), error, actions);
  }
  draw(); return { element: root, capture: () => { state.open = root.open; } };
}

const MANUAL_BEAT_TARGET_LABELS = Object.freeze({
  "light_flash.strength": "Light flash", "highlight_pop.strength": "Highlight pop (dark-safe)", "vignette.radius": "Vignette radius",
  "brightness_contrast.strength": "Brightness / contrast", "exposure.strength": "Exposure",
  "saturate.strength": "Saturation", "hue_shift.strength": "Hue shift",
  "strobe.strength": "Strobe", "vignette.strength": "Vignette strength", "rgb_jitter.strength": "RGB jitter",
  "blur.strength": "Blur pulse", "grain.strength": "Grain pulse",
  "scanlines.line_opacity": "Scanline pulse", "pixelate.strength": "Pixelate pulse", "glow.strength": "Glow pulse",
  "glitch.strength": "Glitch pulse", "vhs_damage.strength": "VHS pulse",
  "camera_shake.strength": "Camera shake", "camera_shake.amount": "Shake pixels",
  "camera_push_in.strength": "Push in", "camera_push_in.amount": "Push amount",
  "camera_push_out.strength": "Push out", "chromatic_aberration.strength": "Color split",
  "chromatic_aberration.offset": "Split pixels", "zoom_blur.strength": "Zoom blur",
  "echo_trails.strength": "Echo trails",
  "opacity": "Clip opacity", "transform.opacity": "Transform opacity", "transform.scale": "Scale",
  "transform.x": "Horizontal position", "transform.y": "Vertical position", "transform.rotation": "Rotation"
});
const BEAT_TARGET_DEFAULTS = Object.freeze({
  "light_flash.strength": [0, 1, 0, 1.5], "highlight_pop.strength": [0, 0.55, 0, 1.6], "vignette.radius": [0, 1, 0, 2],
  "brightness_contrast.strength": [1, 0.32, 0, 2], "exposure.strength": [1, 0.35, 0, 2],
  "saturate.strength": [0.2, 0.35, 0, 2], "hue_shift.strength": [1, 0.25, 0, 2],
  "strobe.strength": [0, 1.1, 0, 2], "vignette.strength": [0, 1.1, 0, 2],
  "blur.strength": [0, 1.1, 0, 1.6], "grain.strength": [0, 1.15, 0, 1.8],
  "scanlines.line_opacity": [0, 0.35, 0, 0.65], "pixelate.strength": [0, 1, 0, 1.5],
  "glow.strength": [0, 1, 0, 1.6],
  "glitch.strength": [0, 1.2, 0, 2], "vhs_damage.strength": [0, 1, 0, 1.6],
  "camera_shake.strength": [0, 1.05, 0, 2], "camera_shake.amount": [0, 8, 0, 18],
  "camera_push_in.strength": [0, 0.85, 0, 1.5], "camera_push_in.amount": [0, 0.12, 0, 0.32],
  "camera_push_out.strength": [0, 1, 0, 1], "chromatic_aberration.strength": [0, 1.2, 0, 2],
  "chromatic_aberration.offset": [0, 18, 0, 32], "zoom_blur.strength": [0, 1, 0, 1.5],
  "echo_trails.strength": [0, 1, 0, 1.5],
  // The qualified donor jitter uses a fixed peak and burst; timing remains editable.
  "rgb_jitter.strength": [0, 1.1, 0, 1.7],
  "background.opacity": [0, 0.65, 0, 1], "background.pattern_opacity": [0.2, 0.45, 0, 1],
  "opacity": [1, -0.18, 0.2, 1], "transform.opacity": [1, -0.25, 0, 1],
  "transform.scale": [1, 0.18, 0.5, 1.6], "transform.x": [0.5, 0.08, -2, 3],
  "transform.y": [0.5, -0.08, -2, 3], "transform.rotation": [0, 5, -45, 45],
  "text.opacity": [0.82, 0.18, 0, 1], "text.scale": [1, 0.22, 0.5, 1.8]
});
const BEAT_TARGET_BOUNDS = Object.freeze({
  "scanlines.line_opacity": [0, 0.8],
  "camera_shake.amount": [0, 32], "camera_push_in.amount": [0, 0.5],
  "chromatic_aberration.offset": [0, 48],
  "opacity": [0, 1], "transform.opacity": [0, 1], "text.opacity": [0, 1],
  "transform.scale": [0.01, 8], "text.scale": [0.25, 3],
  "transform.x": [-2, 3], "transform.y": [-2, 3], "transform.rotation": [-720, 720],
  "background.opacity": [0, 1], "background.pattern_opacity": [0, 1]
});
const beatTargetDefaultMix = property => ["transform.scale", "transform.opacity"].includes(property) ? "multiply" :
  ["transform.x", "transform.y", "transform.rotation"].includes(property) ? "add" : "override";
const BEAT_VALUE_KEYS = ["base", "amount", "min", "max"];
const beatTargetDefaults = property => Object.fromEntries(BEAT_VALUE_KEYS.map((key, index) =>
  [key, String(BEAT_TARGET_DEFAULTS[property][index])]));
const beatTargetMixModes = property => ["light_flash.strength", "vignette.radius", "rgb_jitter.strength",
  "blur.strength", "grain.strength", "scanlines.line_opacity", "pixelate.strength", "glow.strength",
  "glitch.strength", "vhs_damage.strength",
  "camera_shake.strength", "camera_shake.amount", "camera_push_in.strength", "camera_push_in.amount",
  "camera_push_out.strength", "chromatic_aberration.strength", "chromatic_aberration.offset", "zoom_blur.strength",
  "echo_trails.strength",
  "background.opacity", "background.pattern_opacity"].includes(property) ? ["override"] : ["override", "add", "multiply"];

const EFFECT_ANIMATION_EASINGS = ["linear", "hold", "ease_in", "ease_out", "ease_in_out"];

export function createClipFadeInspector({ clip, state = {}, busy = false, onPrepare }) {
  if (!clip?.id || !["video", "image"].includes(clip.type)) throw new TypeError("Clip fades need a visual clip");
  const root = element("details", "vme-clip-fades"); root.open = state.open === true;
  root.append(element("summary", "", "Clip fades"));
  const capture = () => { state.open = root.open; };
  root.addEventListener("toggle", () => { if (root.isConnected) capture(); });
  const content = element("div", "work-stack"); root.append(content);
  const signature = JSON.stringify([clip.intro, clip.outro, clip.duration, clip.effects, clip.track_effects]);
  const reset = () => {
    state.clipId = clip.id; state.signature = signature; state.dirty = false;
    state.draft = Object.fromEntries(["intro", "outro"].map(key => [key, {
      type: String(clip[key]?.type ?? "cut").toLowerCase(),
      duration: String(clip[key]?.duration ?? 0.5)
    }]));
  };
  if (state.clipId !== clip.id || (state.signature !== signature && !state.dirty)) reset();
  const keyed = [...(clip.effects ?? []), ...(clip.track_effects ?? [])].some(effect =>
    effect?.enabled !== false && String(effect?.type ?? "").toLowerCase() === "key_color");
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "The clip changed. Your fade draft is retained; reload before preparing an edit."));
      const reload = button("Reload fades", "button secondary"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    content.append(element("p", "creator-field-help", keyed
      ? "Fade changes transparency. Black/white fades color the subject while lower tracks stay visible."
      : "Fade duration is 0.04 to 5 seconds and is capped by the clip length."));
    const grid = element("div", "creator-form-grid two");
    for (const [key, label] of [["intro", "In"], ["outro", "Out"]]) {
      const draft = state.draft[key];
      const mode = element("select", "creator-input"); mode.setAttribute("aria-label", `${label} fade`);
      for (const [value, name] of [["cut", "Cut"], ["fade", "Fade"],
        ["fadeblack", "Fade black"], ["fadewhite", "Fade white"]]) {
        const option = element("option", "", name); option.value = value;
        option.disabled = false;
        mode.append(option);
      }
      mode.value = draft.type; mode.disabled = busy;
      const duration = input("number"); duration.min = "0.04"; duration.max = "5"; duration.step = "0.01";
      duration.value = draft.duration; duration.disabled = busy || draft.type === "cut";
      duration.setAttribute("aria-label", `${label} duration (seconds)`);
      mode.addEventListener("change", () => { draft.type = mode.value; duration.disabled = busy || draft.type === "cut"; state.dirty = true; });
      duration.addEventListener("input", () => { draft.duration = duration.value; state.dirty = true; });
      const modeField = field(`${label} fade`); modeField.append(mode);
      const durationField = field(`${label} duration`); durationField.append(duration);
      grid.append(modeField, durationField);
    }
    const error = element("p", "inline-error"); error.setAttribute("role", "alert"); error.hidden = true;
    const prepare = button("Prepare fades", "button primary"); prepare.disabled = busy;
    prepare.addEventListener("click", () => {
      try {
        const patch = {};
        for (const key of ["intro", "outro"]) {
          const draft = state.draft[key];
          if (!["cut", "fade", "fadeblack", "fadewhite"].includes(draft.type))
            throw new TypeError("Fade type is unsupported.");
          if (draft.type === "cut") { patch[key] = { type: "cut" }; continue; }
          const seconds = Number(draft.duration);
          if (!String(draft.duration).trim() || !Number.isFinite(seconds) || seconds < 0.04 || seconds > 5)
            throw new TypeError("Fade duration must be between 0.04 and 5 seconds.");
          patch[key] = { type: draft.type, duration: seconds };
        }
        error.hidden = true;
        onPrepare({ type: "update_clip", clip_id: clip.id, patch });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    content.append(grid, error, prepare);
  }
  draw();
  return { element: root, capture };
}

const CLIP_TRANSFORM_NUMBERS = Object.freeze([
  ["x", "Horizontal position", 0.5, -2, 3],
  ["y", "Vertical position", 0.5, -2, 3],
  ["scale", "Size", 1, 0.01, 8],
  ["rotation", "Rotation (degrees)", 0, -720, 720],
  ["opacity", "Transform opacity", 1, 0, 1],
  ["scale_x", "Width scale", 1, 0.01, 8],
  ["scale_y", "Height scale", 1, 0.01, 8],
  ["anchor_x", "Horizontal anchor", 0.5, 0, 1],
  ["anchor_y", "Vertical anchor", 0.5, 0, 1],
  ["crop_left", "Crop left", 0, 0, 0.95],
  ["crop_right", "Crop right", 0, 0, 0.95],
  ["crop_top", "Crop top", 0, 0, 0.95],
  ["crop_bottom", "Crop bottom", 0, 0, 0.95]
]);
const CLIP_TRANSFORM_ALIASES = Object.freeze({
  fit: ["fit_mode", "mode"], x: ["position_x", "pos_x"], y: ["position_y", "pos_y"],
  scale: ["zoom"], rotation: ["rotate"], opacity: ["alpha"],
  scale_x: ["scaleX"], scale_y: ["scaleY"], anchor_x: ["anchorX"], anchor_y: ["anchorY"],
  crop_left: ["cropLeft"], crop_right: ["cropRight"], crop_top: ["cropTop"], crop_bottom: ["cropBottom"]
});
const CLIP_TRANSFORM_FITS = Object.freeze([
  ["output", "Project fit"], ["contain", "Contain"], ["cover", "Cover"],
  ["stretch", "Stretch"], ["original", "Original size"], ["manual", "Manual size"]
]);

export function createClipTransformInspector({ clip, state = {}, busy = false, onPrepare }) {
  if (!clip?.id || !["video", "image"].includes(clip.type)) throw new TypeError("Clip transform needs a visual clip");
  const root = element("details", "vme-clip-transform"); root.open = state.open === true;
  root.append(element("summary", "", "Clip transform"));
  const content = element("div", "work-stack"); root.append(content);
  const raw = clip.transform ?? {};
  let advanced;
  const capture = () => { state.open = root.open; if (advanced) state.advancedOpen = advanced.open; };
  root.addEventListener("toggle", () => { if (root.isConnected) capture(); });
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    content.append(element("p", "inline-notice", "This saved transform cannot be edited here. Use JSON Studio; its data is preserved."));
    return { element: root, capture };
  }
  const sourceValue = key => [key, ...(CLIP_TRANSFORM_ALIASES[key] ?? [])]
    .map(name => raw[name]).find(value => value !== undefined && value !== null);
  const signature = JSON.stringify(raw);
  const reset = () => {
    state.clipId = clip.id; state.signature = signature; state.dirty = false;
    const savedFit = String(sourceValue("fit") ?? "output").toLowerCase();
    state.draft = { fit: ({ auto: "output", global: "output", letterbox: "contain", fill: "cover" })[savedFit] ?? savedFit,
      ...Object.fromEntries(CLIP_TRANSFORM_NUMBERS.map(([key, _label, fallback]) =>
        [key, String(sourceValue(key) ?? fallback)])) };
  };
  if (state.clipId !== clip.id || (state.signature !== signature && !state.dirty)) reset();
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "The clip changed. Your transform draft is retained; reload before preparing an edit."));
      const reload = button("Reload transform", "button secondary"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    content.append(element("p", "creator-field-help",
      "Position and anchors use the frame as 0–1. Original and Manual keep source size; Project fit follows the output setting."));
    const fit = element("select", "creator-input"); fit.setAttribute("aria-label", "Clip fit"); fit.disabled = busy;
    for (const [value, label] of CLIP_TRANSFORM_FITS) {
      const option = element("option", "", label); option.value = value; fit.append(option);
    }
    fit.value = state.draft.fit;
    fit.addEventListener("change", () => { state.draft.fit = fit.value; state.dirty = true; });
    const fitField = field("Clip fit"); fitField.append(fit); content.append(fitField);
    const main = element("div", "creator-form-grid two");
    advanced = element("details", "vme-transform-advanced"); advanced.open = state.advancedOpen === true;
    advanced.append(element("summary", "", "Size, anchor and crop"));
    advanced.addEventListener("toggle", () => { if (advanced.isConnected) state.advancedOpen = advanced.open; });
    const extra = element("div", "creator-form-grid two"); advanced.append(extra);
    for (const [key, label, _fallback, minimum, maximum] of CLIP_TRANSFORM_NUMBERS) {
      const shell = field(label, `${minimum} to ${maximum}`), control = input("number");
      control.min = String(minimum); control.max = String(maximum); control.step = "any";
      control.value = state.draft[key]; control.disabled = busy; control.setAttribute("aria-label", label);
      control.addEventListener("input", () => { state.draft[key] = control.value; state.dirty = true; });
      shell.append(control);
      (main.children.length < 5 ? main : extra).append(shell);
    }
    const error = element("p", "inline-error"); error.setAttribute("role", "alert"); error.hidden = true;
    const prepare = button("Prepare transform", "button primary"); prepare.disabled = busy;
    prepare.addEventListener("click", () => {
      try {
        if (!CLIP_TRANSFORM_FITS.some(([value]) => value === state.draft.fit)) throw new TypeError("Choose a supported clip fit.");
        const next = { ...structuredClone(raw), fit: state.draft.fit };
        for (const [key, label, _fallback, minimum, maximum] of CLIP_TRANSFORM_NUMBERS) {
          const value = Number(state.draft[key]);
          if (!String(state.draft[key]).trim() || !Number.isFinite(value) || value < minimum || value > maximum) {
            throw new TypeError(`${label} must be between ${minimum} and ${maximum}.`);
          }
          next[key] = value;
        }
        if (next.crop_left + next.crop_right >= 0.98 || next.crop_top + next.crop_bottom >= 0.98) {
          throw new TypeError("Opposite crop edges must leave at least 2% of the frame.");
        }
        error.hidden = true;
        onPrepare({ type: "update_clip", clip_id: clip.id, patch: { transform: next } });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    content.append(main, advanced, error, prepare);
  }
  draw();
  return { element: root, capture };
}

// Whole presets accepted by the compiler; their numeric targets stay server-owned.
const VISUAL_BEAT_PRESETS = ["studio_punch", "neon_pop", "smooth_breathe", "club_flash", "club_strobe", "drop_flash", "focus_blur", "grain_kick",
  "soft_pulse", "kick_flash", "bass_bounce", "kick_punch_zoom", "snare_slide", "wobble", "offscreen_hit", "beat_fade"];
const effectAnimationId = value => String(value?.effect_id ?? value?.effectId ?? value?.id ?? "");

const EFFECT_ANIMATION_TYPES = Object.freeze({
  light_flash: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Animation replaces cyclic flashing; the curve controls brightness and gates Color/Invert mode. Color mix stays fixed." },
  vignette: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "The curve controls vignette radius; static angle is replaced. Strength at or below 0.025 disables it." },
  strobe: { parameter: "rate", label: "Flash rate", min: 0.5, max: 30, initial: 2, final: 8,
    help: "Rate is flashes per second. The curve changes the cycle frequency; brightness and flash style stay fixed.",
    alternates: [{ parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
      help: "Animates the default flash brightness. An explicit peak brightness remains fixed." }] },
  zoom_blur: { parameter: "zoom", label: "Zoom", min: 0, max: 0.5, initial: 0, final: 0.3,
    help: "Zoom 0.1 adds 10% before strength scaling. Blur, center and any pulse stay fixed.",
    alternates: [{ parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
      help: "Animates zoom amount and gates its blur. Center and pulse settings stay fixed." }] },
  glow: { parameter: "glow_intensity", label: "Intensity", min: 0, max: 2, initial: 0, final: 0.65,
    help: "The curve changes brightness and contrast. Radius, color and strength stay fixed.",
    alternates: [{ parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
      help: "Animates brightness and contrast while gating the saved blur and color. Radius stays fixed." }] },
  blur: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Turns the blur on above zero. Its radius uses the highest saved strength." },
  grain: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Turns the grain on above zero. Its amount uses the highest saved strength." },
  pixelate: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Turns pixelation on above zero. Its block size uses the highest saved strength." },
  glitch: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Gates the saved glitch bursts. Their severity uses the highest saved strength." },
  vhs_damage: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Turns the saved VHS effects on above zero. Their severity uses the highest saved strength." },
  rgb_jitter: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Gates the saved color-shift bursts. Shift size uses the highest saved strength." },
  echo_trails: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Turns the saved trails on above zero. Mix uses the highest saved strength." },
  camera_push_in: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Moves from original size toward a closer crop. This curve replaces the static push ramp." },
  camera_push_out: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Moves from a closer crop at 0 toward original size at 1. This curve replaces the static pull ramp." },
  camera_shake: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
    help: "Animates shake amplitude. At zero, the frame returns to its original crop." },
  chromatic_aberration: { parameter: "offset", label: "Split pixels", min: 0, max: 48, initial: 0, final: 18,
    help: "Animated color shifts use per-frame sampling; a fixed color split renders faster. Wrap and jitter remain active.",
    alternates: [
      { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1,
        help: "Scales the color split from zero to twice its saved offset. Wrap and jitter remain active." },
      { parameter: "angle", label: "Angle", min: -180, max: 180, initial: 0, final: 90,
        help: "Rotates the red and blue shifts in degrees. Wrap and jitter remain active." }
    ] },
  brightness_contrast: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 1, final: 1.5, colorKeyCompatible: true,
    help: "Strength 1 keeps the original image. The curve replaces fixed brightness and contrast settings." },
  exposure: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 1, final: 1.5, colorKeyCompatible: true,
    help: "Strength 1 keeps the original exposure. The curve replaces fixed brightness." },
  saturate: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 0, final: 1, colorKeyCompatible: true,
    help: "Strength 0 keeps the original colors; 1 doubles saturation. The curve replaces fixed saturation." },
  hue_shift: { parameter: "strength", label: "Strength", min: 0, max: 2, initial: 1, final: 1.5, colorKeyCompatible: true,
    help: "Strength 1 keeps the original hue; 0 and 2 shift it by 180 degrees. The curve replaces fixed degrees." }
});

export function createEffectAnimationInspector({ clip, state = {}, busy = false, onPrepare }) {
  if (!clip?.id || !["video", "image"].includes(clip.type)) throw new TypeError("Effect animation needs a visual clip");
  const root = element("details", "vme-effect-animation"); root.open = state.open === true;
  root.append(element("summary", "", "Effect animation"));
  root.addEventListener("toggle", () => { if (root.isConnected) state.open = root.open; });
  const content = element("div", "work-stack"); root.append(content);
  const effects = clip.effects ?? [], trackEffects = clip.track_effects ?? [], groups = clip.keyframes ?? [];
  const end = clip.out_time ?? clip.end;
  const duration = end == null ? clip.duration : end - (clip.in_time ?? clip.start ?? 0);
  if (![effects, trackEffects, groups].every(Array.isArray) || !Number.isFinite(duration) || duration <= 0 || duration > 86400) {
    content.append(element("p", "inline-notice", "This clip's saved animation data cannot be edited here. It has been preserved."));
    return { element: root, capture: () => { state.open = root.open; } };
  }
  const choices = [["effects", effects], ["track_effects", trackEffects]].flatMap(([field, items]) => items.flatMap((effect, index) =>
    Object.hasOwn(EFFECT_ANIMATION_TYPES, String(effect?.type).toLowerCase())
      ? [{ key: `${field}:${index}`, field, index, effect, type: String(effect.type).toLowerCase() }] : []));
  const signature = JSON.stringify([effects, trackEffects, groups, duration]);
  if (state.clipId && state.clipId !== clip.id) throw new TypeError("Animation draft belongs to another clip");
  const reset = () => { state.clipId = clip.id; state.signature = signature; state.dirty = false;
    state.selected = choices[0]?.key ?? "new:light_flash"; state.parameter = ""; state.drafts = new Map(); };
  if (!state.clipId || (state.signature !== signature && !state.dirty)) reset();
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "The clip changed. Your animation draft is retained; reload before preparing an edit."));
      const reload = button("Reload animation", "button secondary"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    const pick = element("select", "creator-input"); pick.setAttribute("aria-label", "Animated effect"); pick.disabled = busy;
    for (const choice of choices) { const option = element("option", "", `${readable(choice.type)} ${choice.index + 1}${choice.field === "track_effects" ? " (track effect)" : ""}`);
      option.value = choice.key; pick.append(option); }
    for (const type of Object.keys(EFFECT_ANIMATION_TYPES)) { const option = element("option", "", `New ${readable(type).toLowerCase()}`); option.value = `new:${type}`; pick.append(option); }
    pick.value = state.selected; pick.addEventListener("change", () => { state.selected = pick.value; draw(); });
    const shell = field("Effect", "Animate this effect. Other effects and animation curves stay unchanged."); shell.append(pick); content.append(shell);
    const choice = choices.find(item => item.key === state.selected);
    const type = choice?.type ?? state.selected.split(":")[1], baseSpec = EFFECT_ANIMATION_TYPES[type];
    if (!baseSpec) return;
    const specs = [baseSpec, ...(baseSpec.alternates ?? [])];
    if (!specs.some(item => item.parameter === state.parameter)) state.parameter = baseSpec.parameter;
    const spec = specs.find(item => item.parameter === state.parameter);
    if (specs.length > 1) {
      const parameter = element("select", "creator-input"); parameter.setAttribute("aria-label", "Animation parameter");
      for (const item of specs) { const option = element("option", "", item.label); option.value = item.parameter; parameter.append(option); }
      parameter.value = spec.parameter; parameter.disabled = busy;
      parameter.addEventListener("change", () => { state.parameter = parameter.value; draw(); });
      const parameterField = field("Animate", "Choose a property of this effect. Other animation curves stay unchanged.");
      parameterField.append(parameter); content.append(parameterField);
    }
    const activeKey = effect => effect?.enabled !== false && String(effect?.type || "").toLowerCase() === "key_color";
    const keyNotice = [...effects, ...trackEffects].some(activeKey) && !spec.colorKeyCompatible
      ? "This animation cannot be combined with an active color key. Disable the key first."
      : !choice && trackEffects.some(activeKey)
        ? "An inherited color key must remain the last effect. Edit an existing track effect or disable that key first."
        : "";
    if (keyNotice) content.append(element("p", "inline-notice", keyNotice));
    const property = `${type}.${spec.parameter}`;
    const identity = choice ? effectAnimationId(choice.effect) : "";
    const sameType = choices.filter(item => item.type === type);
    const matches = groups.flatMap((group, index) => String(group?.property).toLowerCase() === property &&
      (group.effect_id ?? group.effectId ?? "") === identity ? [index] : []);
    const unbound = groups.flatMap((group, index) => String(group?.property).toLowerCase() === property && !(group.effect_id ?? group.effectId) ? [index] : []);
    const selectedGroups = choice ? (matches.length ? matches : (sameType.length === 1 ? unbound : [])) : [];
    const groupIndex = selectedGroups[0] ?? -1, saved = groups[groupIndex];
    if ((unbound.length && (sameType.length > 1 || (!choice && sameType.length > 0))) || selectedGroups.length > 1 ||
        (identity && (!/^[A-Za-z0-9._:-]{1,96}$/.test(identity) || choices.filter(item => item.type === type && effectAnimationId(item.effect) === identity).length !== 1)) ||
        (saved && (!Array.isArray(saved.points) || !saved.points.length || saved.points.length > 64 || saved.points.some(point =>
          !point || typeof point !== "object" || Array.isArray(point) || typeof point.time !== "number" || typeof point.value !== "number" ||
          !EFFECT_ANIMATION_EASINGS.includes(point.ease ?? "linear"))))) {
      content.append(element("p", "inline-notice", "This saved curve has ambiguous or unsupported controls. Its data is preserved; use JSON Studio to resolve it.")); return;
    }
    const draftKey = `${state.selected}:${spec.parameter}`;
    if (!state.drafts.has(draftKey)) state.drafts.set(draftKey, { points: (saved?.points ?? [
      { time: 0, value: spec.initial, ease: "linear" }, { time: duration, value: spec.final, ease: "linear" }
    ]).map(point => ({ ...structuredClone(point), time: String(point.time), value: String(point.value), ease: point.ease ?? "linear" })) });
    const draft = state.drafts.get(draftKey);
    content.append(element("p", "creator-field-help", `${spec.label} ${spec.min} to ${spec.max}; time is seconds from this clip's start (0 to ${duration}). Up to 64 points. ${spec.help}`));
    if (choice?.effect.enabled === false) content.append(element("p", "inline-notice", "This effect is disabled. The curve is saved but will not render until the effect is enabled."));
    const error = element("p", "inline-error"); error.setAttribute("role", "alert"); error.hidden = true;
    draft.points.forEach((point, index) => {
      const row = element("div", "creator-form-grid vme-animation-point");
      for (const [key, label, maximum] of [["time", "Time", duration], ["value", spec.label, spec.max]]) {
        const control = input("number"); control.min = String(key === "time" ? 0 : spec.min); control.max = String(maximum); control.step = key === "time" ? "0.001" : "any";
        control.value = point[key]; control.disabled = busy; control.setAttribute("aria-label", `${label} ${index + 1}`);
        control.addEventListener("input", () => { point[key] = control.value; state.dirty = true; error.hidden = true; });
        const fieldNode = field(`${label} ${index + 1}`); fieldNode.append(control); row.append(fieldNode);
      }
      const easing = element("select", "creator-input"); easing.disabled = busy; easing.setAttribute("aria-label", `Easing ${index + 1}`);
      for (const name of EFFECT_ANIMATION_EASINGS) { const option = element("option", "", readable(name)); option.value = name; easing.append(option); }
      easing.value = point.ease; easing.addEventListener("change", () => { point.ease = easing.value; state.dirty = true; error.hidden = true; });
      easing.title = "How this point moves toward the next one.";
      const easingField = field("Easing"); easingField.append(easing); row.append(easingField);
      const remove = button(`Remove point ${index + 1}`, "button secondary"); remove.disabled = busy;
      remove.addEventListener("click", () => { draft.points.splice(index, 1); state.dirty = true; draw(); }); row.append(remove); content.append(row);
    });
    const actions = element("div", "creator-actions");
    const add = button("Add point", "button secondary"); add.disabled = busy || draft.points.length >= 64;
    add.addEventListener("click", () => { const ordered = draft.points.map(point => Number(point.time)).filter(Number.isFinite).sort((a, b) => a - b);
      const spans = [0, ...ordered, duration]; let widest = [0, duration]; let gap = -1;
      for (let i = 1; i < spans.length; i++) if (spans[i] - spans[i - 1] > gap) { gap = spans[i] - spans[i - 1]; widest = [spans[i - 1], spans[i]]; }
      draft.points.push({ time: String(Math.round((widest[0] + widest[1]) * 500) / 1000), value: String(spec.final), ease: "linear" });
      draft.points.sort((a, b) => Number(a.time) - Number(b.time)); state.dirty = true; draw(); });
    const prepare = button("Prepare animation", "button primary"); prepare.disabled = busy || Boolean(keyNotice);
    prepare.addEventListener("click", () => {
      if (keyNotice) return;
      error.hidden = true;
      try {
        if (!draft.points.length || draft.points.length > 64) throw new TypeError("Add 1–64 points, or remove the animation.");
        const times = new Set();
        const points = draft.points.map(point => { const time = Number(point.time), value = Number(point.value);
          if (!String(point.time).trim() || !Number.isFinite(time) || time < 0 || time > duration) throw new TypeError(`Time must be between 0 and ${duration} seconds.`);
          if (!String(point.value).trim() || !Number.isFinite(value) || value < spec.min || value > spec.max) throw new TypeError(`${spec.label} must be between ${spec.min} and ${spec.max}.`);
          const rounded = Math.round(time * 1000) / 1000;
          if (times.has(rounded)) throw new TypeError("Point times must be distinct to the millisecond."); times.add(rounded);
          if (!EFFECT_ANIMATION_EASINGS.includes(point.ease)) throw new TypeError("Choose a supported easing.");
          return { ...point, time, value };
        }).sort((a, b) => a.time - b.time);
        const nextGroups = structuredClone(groups), fieldName = choice?.field ?? "effects";
        const nextEffects = structuredClone(fieldName === "effects" ? effects : trackEffects);
        const nextEffect = choice ? nextEffects[choice.index] : { type, strength: 1 };
        let nextId = identity;
        if (!nextId) { const ids = new Set([...effects, ...trackEffects, ...groups].map(effectAnimationId)); let ordinal = 1;
          while (ids.has(`animated-${type}-${ordinal}`)) ordinal++; nextId = `animated-${type}-${ordinal}`; nextEffect.effect_id = nextId; }
        if (!choice) {
          const keyIndex = nextEffects.findIndex(effect => effect?.enabled !== false && String(effect?.type || "").toLowerCase() === "key_color");
          nextEffects.splice(keyIndex < 0 ? nextEffects.length : keyIndex, 0, nextEffect);
        }
        const nextGroup = { ...(saved ? structuredClone(saved) : {}), property, effect_id: nextId, points };
        if (groupIndex >= 0) nextGroups[groupIndex] = nextGroup; else nextGroups.push(nextGroup);
        if (nextGroups.length > 64) throw new TypeError("This clip already has 64 animation curves.");
        onPrepare({ type: "update_clip", clip_id: clip.id, patch: { [fieldName]: nextEffects, keyframes: nextGroups } });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    const remove = button("Prepare remove animation", "button secondary"); remove.disabled = busy || groupIndex < 0;
    remove.addEventListener("click", () => { if (groupIndex < 0) return;
      onPrepare({ type: "update_clip", clip_id: clip.id, patch: { keyframes: groups.filter((_group, index) => index !== groupIndex) } }); });
    actions.append(add, prepare, remove); content.append(error, actions);
  }
  draw();
  return { element: root, capture: () => { state.open = root.open; } };
}

export function createManualBeatInspector(options) {
  return createBeatInspector(options, false);
}

export function createBackgroundBeatInspector(options) {
  return createBeatInspector({ ...options, clip: { id: "background", type: "image" } }, true);
}

export function createBackgroundInspector({ project, state = {}, busy = false, onPrepare }) {
  const root = element("details", "vme-background"); root.open = state.open === true;
  root.append(element("summary", "", "Background"));
  const capture = () => { state.open = root.open; };
  root.addEventListener("toggle", () => { if (root.isConnected) capture(); });
  const content = element("div", "work-stack"); root.append(content);
  const saved = project.timeline.background ?? {}, duration = timelineExtent(project, 0);
  const signature = JSON.stringify([saved, duration]);
  const curveNames = ["background.opacity", "background.pattern_opacity"];
  const reset = () => {
    state.signature = signature; state.dirty = false;
    state.values = { color: saved.color ?? "#000000", opacity: String(saved.opacity ?? 1),
      pattern: saved.pattern ?? "none", pattern_opacity: String(saved.pattern_opacity ?? 0.2),
      grain: String(saved.grain ?? 0), animation: saved.animation ?? "none", speed: String(saved.speed ?? 0.35) };
    state.curves = curveNames.map(property => {
      const group = (saved.keyframes ?? []).find(item => item?.property === property);
      return { property, enabled: !!group, points: structuredClone(group?.points ?? [
        { time: 0, value: Number(state.values[property.split(".")[1]]), ease: "linear" },
        { time: duration, value: Number(state.values[property.split(".")[1]]), ease: "linear" }
      ]).map(point => ({ ...point, time: String(point.time), value: String(point.value), ease: point.ease ?? "linear" })) };
    });
  };
  const groups = saved.keyframes ?? [];
  if (!Array.isArray(groups) || groups.length > 2 || groups.some(group => !curveNames.includes(group?.property) || !Array.isArray(group.points)) ||
      new Set(groups.map(group => group.property)).size !== groups.length) {
    content.append(element("p", "inline-notice", "This background has unsupported animation data. It is preserved; inspect it in JSON Studio."));
    return { element: root, capture };
  }
  if (!state.signature || (state.signature !== signature && !state.dirty)) reset();
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "The background or duration changed. Your draft is retained; reload before preparing it."));
      const reload = button("Reload background", "button secondary"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    const error = element("p", "inline-notice"); error.hidden = true; error.setAttribute("role", "alert");
    const changed = () => { state.dirty = true; error.hidden = true; };
    const grid = element("div", "creator-field-grid");
    for (const [key, label, choices] of [
      ["pattern", "Pattern", ["none", "grid", "diagonal", "dots", "checker", "scanlines"]],
      ["animation", "Motion", ["none", "slow_drift", "horizontal_scroll", "vertical_scroll", "pulse", "shimmer"]]
    ]) {
      const control = element("select", "creator-input"); control.setAttribute("aria-label", label); control.disabled = busy;
      for (const value of choices) { const option = element("option", "", readable(value)); option.value = value; control.append(option); }
      control.value = state.values[key]; control.addEventListener("change", () => { state.values[key] = control.value; changed(); });
      const shell = field(label); shell.append(control); grid.append(shell);
    }
    const numbers = [["opacity", "Base opacity", 0, 1], ["pattern_opacity", "Pattern opacity", 0, 1],
      ["grain", "Grain", 0, 1], ["speed", "Motion speed", 0.05, 2]];
    for (const [key, label, min, max] of [["color", "Background color"], ...numbers]) {
      const control = input(key === "color" ? "color" : "number"); control.value = state.values[key];
      control.setAttribute("aria-label", label); control.disabled = busy;
      if (key !== "color") { control.min = String(min); control.max = String(max); control.step = "0.01"; }
      control.addEventListener("input", () => { state.values[key] = control.value; changed(); });
      const shell = field(label, key === "speed" ? "0.05–2. Lower values move more slowly." : ""); shell.append(control); grid.append(shell);
    }
    content.append(element("p", "creator-field-help", "Visible behind clips and transparent areas. Prepare, preview and apply; render to see the result."), grid);
    const curves = element("details", "vme-background-curves"); curves.open = state.curvesOpen === true;
    curves.append(element("summary", "", "Opacity animation"));
    curves.addEventListener("toggle", () => { if (curves.isConnected) state.curvesOpen = curves.open; });
    state.curves.forEach((curve, curveIndex) => {
      const label = curveIndex === 0 ? "Background" : "Pattern";
      const enabled = input("checkbox"); enabled.checked = curve.enabled; enabled.disabled = busy;
      enabled.setAttribute("aria-label", `Animate ${label.toLowerCase()} opacity`);
      enabled.addEventListener("change", () => { curve.enabled = enabled.checked; state.curvesOpen = curves.open; changed(); draw(); });
      const shell = field(`Animate ${label.toLowerCase()} opacity`); shell.append(enabled); curves.append(shell);
      if (!curve.enabled) return;
      curve.points.forEach((point, index) => {
        const row = element("div", "vme-animation-point creator-field-grid");
        for (const [key, title, max] of [["time", "Time (s)", duration], ["value", "Opacity", 1]]) {
          const control = input("number"); control.min = "0"; control.max = String(max); control.step = key === "time" ? "0.001" : "0.01";
          control.value = point[key]; control.disabled = busy; control.setAttribute("aria-label", `${label} point ${index + 1} ${key}`);
          control.addEventListener("input", () => { point[key] = control.value; changed(); });
          const shell = field(title); shell.append(control); row.append(shell);
        }
        const easing = element("select", "creator-input"); easing.disabled = busy; easing.setAttribute("aria-label", `${label} point ${index + 1} easing`);
        for (const value of EFFECT_ANIMATION_EASINGS) { const option = element("option", "", readable(value)); option.value = value; easing.append(option); }
        easing.value = point.ease; easing.addEventListener("change", () => { point.ease = easing.value; changed(); });
        const easeField = field("Easing"); easeField.append(easing); row.append(easeField);
        const remove = button(`Remove ${label.toLowerCase()} point ${index + 1}`, "button secondary"); remove.disabled = busy;
        remove.addEventListener("click", () => { curve.points.splice(index, 1); state.curvesOpen = curves.open; changed(); draw(); }); row.append(remove); curves.append(row);
      });
      const add = button(`Add ${label.toLowerCase()} point`, "button secondary"); add.disabled = busy || curve.points.length >= 64;
      add.addEventListener("click", () => {
        const times = [0, ...curve.points.map(point => Number(point.time)).filter(Number.isFinite), duration].sort((a, b) => a - b);
        let start = 0, end = 0;
        for (let i = 1; i < times.length; i++) if (times[i] - times[i - 1] > end - start) [start, end] = [times[i - 1], times[i]];
        curve.points.push({ time: String(Math.round((start + end) * 500) / 1000), value: "1", ease: "linear" });
        curve.points.sort((a, b) => Number(a.time) - Number(b.time)); state.curvesOpen = curves.open; changed(); draw();
      }); curves.append(add);
    });
    const prepare = button("Prepare background", "button primary"); prepare.disabled = busy;
    prepare.addEventListener("click", () => {
      try {
        const values = { ...state.values };
        if (!/^#[0-9a-f]{6}$/i.test(values.color)) throw new TypeError("Choose a background color.");
        if (!["none", "grid", "diagonal", "dots", "checker", "scanlines"].includes(values.pattern) ||
            !["none", "slow_drift", "horizontal_scroll", "vertical_scroll", "pulse", "shimmer"].includes(values.animation)) throw new TypeError("Choose a supported pattern and motion.");
        for (const [key, label, min, max] of numbers) {
          const value = Number(values[key]);
          if (!String(values[key]).trim() || !Number.isFinite(value) || value < min || value > max) throw new TypeError(`${label} must be between ${min} and ${max}.`);
          values[key] = value;
        }
        const keyframes = state.curves.filter(curve => curve.enabled).map(curve => {
          if (!curve.points.length || curve.points.length > 64) throw new TypeError("Each animation needs 1–64 points.");
          const times = new Set();
          const points = curve.points.map(point => {
            const time = Number(point.time), value = Number(point.value), rounded = Math.round(time * 1000) / 1000;
            if (!String(point.time).trim() || !Number.isFinite(time) || time < 0 || time > duration || times.has(rounded)) throw new TypeError(`Point times must be distinct and within 0–${duration} seconds.`);
            times.add(rounded);
            if (!String(point.value).trim() || !Number.isFinite(value) || value < 0 || value > 1 || !EFFECT_ANIMATION_EASINGS.includes(point.ease)) throw new TypeError("Point opacity must be 0–1 with a supported easing.");
            return { ...point, time: rounded, value };
          }).sort((a, b) => a.time - b.time);
          return { ...structuredClone(groups.find(group => group.property === curve.property) ?? {}), property: curve.property, points };
        });
        const background = { ...structuredClone(saved), ...values };
        if (keyframes.length || Object.hasOwn(saved, "keyframes")) background.keyframes = keyframes;
        onPrepare({ type: "replace_timeline", timeline: { ...structuredClone(project.timeline), background } });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    content.append(curves, error, prepare);
  }
  draw();
  return { element: root, capture };
}

function createBeatInspector({ clip, project, state, busy = false, onPrepare }, background) {
  const owner = background ? project.timeline : clip;
  const keyed = !background && [clip?.track_effects, clip?.effects].some(effects =>
    Array.isArray(effects) && effects.some(effect =>
      String(effect?.type ?? "").toLowerCase() === "key_color" && effect.enabled !== false));
  const targetLabels = background ? {
    "background.opacity": "Brightness pulse", "background.pattern_opacity": "Color pulse"
  } : clip?.type === "text" ? { "text.opacity": "Text opacity", "text.scale": "Text scale" }
    : keyed ? { "opacity": "Clip opacity", "transform.opacity": "Transform opacity",
      "transform.x": "Horizontal position", "transform.y": "Vertical position" }
    : MANUAL_BEAT_TARGET_LABELS;
  const scope = background ? "background" : "clip";
  const presets = background ? ["background_pulse"] : clip?.type === "text" ? ["text_bounce"] : keyed ? [] : VISUAL_BEAT_PRESETS;
  const prepareCommand = patch => onPrepare(background
    ? { type: "replace_timeline", timeline: { ...structuredClone(project.timeline), ...patch } }
    : { type: "update_clip", clip_id: clip.id, patch });
  if (!clip?.id || !["video", "image", "text"].includes(clip.type)) throw new TypeError("Beat effects need a visual or text clip");
  const sources = Object.hasOwn(owner, "beat_sources") ? owner.beat_sources : [];
  const reactors = Object.hasOwn(owner, "beat_reactors") ? owner.beat_reactors : [];
  const root = element("details", "vme-beat-effects"); root.open = state.open === true;
  root.append(element("summary", "", background ? "Background pulses" : "Beat effects"));
  root.addEventListener("toggle", () => { if (root.isConnected) state.open = root.open; });
  let advancedPanel = null;
  const capture = () => {
    state.open = root.open;
    if (advancedPanel) state.advancedOpen = advancedPanel.open;
  };
  if (!Array.isArray(sources) || !Array.isArray(reactors)) {
    root.append(element("p", "inline-notice", "This scope has legacy beat data. It is preserved; use JSON Studio to inspect it."));
    return { element: root, capture };
  }
  const sourceIndices = sources.flatMap((source, index) => source?.mode === "manual_bpm" && typeof source.id === "string" ? [index] : []);
  const analyzedSources = (Array.isArray(project?.timeline?.beat_sources) ? project.timeline.beat_sources : []).filter(source =>
    ((source?.mode === "audio_track" && Array.isArray(source.attachments)) || (background && source?.mode === "audio_clip")) && typeof source.id === "string");
  const analyzedFor = reactor => analyzedSources.find(source => source.id === reactor?.source_id);
  const editableTarget = reactor => Array.isArray(reactor.targets) && reactor.targets.length === 1 &&
    Object.hasOwn(targetLabels, reactor.targets[0]?.property || "") &&
    ["base", "amount", "min", "max"].every(key => !Object.hasOwn(reactor.targets[0], key) ||
      (typeof reactor.targets[0][key] === "number" && Number.isFinite(reactor.targets[0][key]))) &&
    beatTargetMixModes(reactor.targets[0].property).includes(reactor.targets[0].mix_mode ?? beatTargetDefaultMix(reactor.targets[0].property)) &&
    (reactor.targets[0].property !== "rgb_jitter.strength" || ((reactor.response?.intensity ?? 1) === 1 && BEAT_VALUE_KEYS.every((key, index) =>
      reactor.targets[0][key] === BEAT_TARGET_DEFAULTS["rgb_jitter.strength"][index])));
  const editable = reactor => reactor && reactor.scope === scope &&
    (!reactor.target_clip_id || reactor.target_clip_id === clip.id) &&
    (sourceIndices.some(index => sources[index].id === reactor.source_id) || analyzedFor(reactor)) &&
    (reactor.preset ? presets.includes(reactor.preset) && (reactor.targets === undefined ||
      (Array.isArray(reactor.targets) && reactor.targets.length === 0)) &&
      (reactor.preset !== "club_strobe" || (reactor.response?.intensity ?? 1) === 1) : editableTarget(reactor)) &&
    (analyzedFor(reactor) ? (reactor.triggers?.division ?? "beat") !== "half" :
      ["all", "downbeat", "bar"].includes(reactor.triggers?.beat_filter ?? "all") && (reactor.triggers?.min_strength ?? 0) === 0) &&
    (reactor.response?.smooth ?? 0.2) === 0.2 && (reactor.response?.randomness ?? 0) === 0;
  const indices = reactors.flatMap((reactor, index) => editable(reactor) ? [index] : []);
  const signature = JSON.stringify([sources, reactors, analyzedSources]);
  if (state.clipId && state.clipId !== clip.id) throw new TypeError("Beat draft belongs to another clip");
  const reset = () => {
    state.clipId = clip.id; state.signature = signature; state.dirty = false;
    state.selected = indices.length ? String(indices[0]) : "new"; state.drafts = new Map();
  };
  if (!state.clipId || (state.signature !== signature && !state.dirty)) reset();
  const content = element("div", "work-stack"); root.append(content);
  function draw() {
    if (advancedPanel) state.advancedOpen = advancedPanel.open;
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "Beat data changed. Your draft is retained; reload it before preparing another edit."));
      const reload = button("Reload beat data"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    content.append(element("p", "creator-field-help", background ? "Pulse the background brightness or color to a tempo or audio track. These pulses do not change transparency." : keyed ? "A keyed clip can pulse its opacity or position. Other beat effects are preserved but cannot be prepared here." : "Sync this effect to a tempo or audio track. Prepare the change, then preview and apply it."));
    if (indices.length !== reactors.length || sourceIndices.length !== sources.length) {
      content.append(element("p", "inline-notice", "Unsupported sources, presets and advanced bindings are preserved unchanged."));
    }
    const choose = (label, value, choices, change) => {
      const shell = field(label), control = element("select", "creator-input");
      for (const [key, title] of choices) { const option = element("option", "", title); option.value = String(key); control.append(option); }
      control.value = String(value); control.disabled = busy; control.setAttribute("aria-label", label);
      control.addEventListener("change", () => change(control.value)); shell.append(control); return shell;
    };
    content.append(choose("Beat binding", state.selected,
      [...indices.map(index => [String(index), `${reactors[index].id} · ${reactors[index].preset ? readable(reactors[index].preset) : targetLabels[reactors[index].targets[0].property]}`]), ["new", "Add a binding"]],
      value => { state.selected = value; draw(); }));
    if (!state.drafts.has(state.selected)) {
      const original = state.selected === "new" ? {} : reactors[Number(state.selected)];
      const sourceIndex = sourceIndices.find(index => sources[index].id === original.source_id) ?? sourceIndices[0];
      const source = sources[sourceIndex] ?? {}, target = original.targets?.[0] ?? {};
      const property = target.property ?? Object.keys(targetLabels)[0];
      const defaults = beatTargetDefaults(property);
      state.drafts.set(state.selected, {
        sourceKey: analyzedFor(original) ? `track:${original.source_id}` : sourceIndex === undefined ? "new" : String(sourceIndex),
        bpm: String(source.bpm ?? 120), offset: String(source.offset ?? 0),
        beatsPerBar: String(source.time_signature?.[0] ?? 4), sourceDuration: String(source.duration ?? 0),
        property, preset: original.preset ?? "", enabled: original.enabled !== false,
        inheritance: original.mix_mode ?? "stack", mix: target.mix_mode ?? beatTargetDefaultMix(property),
        ...Object.fromEntries(BEAT_VALUE_KEYS.map(key => [key, String(target[key] ?? defaults[key])])),
        attack: String(original.response?.attack ?? 0.025), release: String(original.response?.release ?? 0.18),
        intensity: String(original.response?.intensity ?? 1),
        beatFilter: original.triggers?.beat_filter ?? "all", division: original.triggers?.division ?? "beat",
        phase: String(original.triggers?.phase_offset ?? 0), threshold: String(original.triggers?.min_strength ?? 0)
      });
    }
    const draft = state.drafts.get(state.selected), grid = element("div", "creator-form-grid two");
    const advanced = element("details", "vme-beat-advanced"), advancedGrid = element("div", "creator-form-grid two");
    advancedPanel = advanced;
    advanced.open = state.advancedOpen === true;
    advanced.append(element("summary", "", "Timing and response"), advancedGrid);
    advanced.addEventListener("toggle", () => { if (advanced.isConnected) state.advancedOpen = advanced.open; });
    const advancedFields = new Set(["offset", "beatsPerBar", "sourceDuration", "min", "max", "attack", "release", "intensity", "phase"]);
    const analyzedSource = analyzedSources.find(source => `track:${source.id}` === draft.sourceKey);
    const set = (key, value) => { draft[key] = value; state.dirty = true; error.hidden = true; };
    grid.append(choose(analyzedSources.length ? "Beat source" : "Manual source", draft.sourceKey,
      [...sourceIndices.map(index => [String(index), sources[index].id]), ["new", "New manual source"],
        ...analyzedSources.map(source => [`track:${source.id}`, `${source.id} · Track events`])], value => {
        set("sourceKey", value); const source = sources[Number(value)];
        draft.bpm = String(source?.bpm ?? 120); draft.offset = String(source?.offset ?? 0);
        draft.beatsPerBar = String(source?.time_signature?.[0] ?? 4); draft.sourceDuration = String(source?.duration ?? 0);
        draft.beatFilter = "all"; draft.division = "beat"; draft.threshold = "0"; draw();
      }));
    const [targetMinimum, targetMaximum] = BEAT_TARGET_BOUNDS[draft.property] ?? [0, 2];
    const amountLimit = Math.max(Math.abs(targetMinimum), Math.abs(targetMaximum), 1);
    grid.append(choose("Beat pattern", draft.preset, [["", "Single effect"], ...presets.map(name => [name, readable(name)])], value => {
      if (value && !presets.includes(value)) return;
      draft.patternIntensities ??= new Map();
      draft.patternIntensities.set(draft.preset, draft.intensity);
      draft.intensity = value === "club_strobe" ? "1" : draft.patternIntensities.get(value) ?? "1";
      set("preset", value); draw();
    }));
    const numberFields = [
      ...(analyzedSource ? [["threshold", "Minimum beat strength", 0, 1]] :
        [["bpm", "Tempo (BPM)", 20, 320], ["offset", "Beat offset (s)", -3600, 86400],
          ["beatsPerBar", "Beats per bar", 1, 32], ["sourceDuration", "Source cutoff (s)", 0, 86400]]),
      ...(!draft.preset ? [["base", "Base value", targetMinimum, targetMaximum], ["amount", "Beat amount", -amountLimit, amountLimit],
        ["min", "Minimum value", targetMinimum, targetMaximum], ["max", "Maximum value", targetMinimum, targetMaximum]] : []),
      ["attack", "Attack (s)", 0.001, 2], ["release", "Release (s)", 0.001, 5],
      ["intensity", "Response intensity", 0, 2], ["phase", "Beat phase offset", -8, 8]
    ];
    if (!draft.preset) grid.append(choose(background ? "Background pulse" : "Beat effect", draft.property, Object.entries(targetLabels), value => {
      if (!Object.hasOwn(targetLabels, value)) return;
      draft.targetDrafts ??= new Map();
      draft.targetDrafts.set(draft.property, { ...Object.fromEntries(BEAT_VALUE_KEYS.map(key => [key, draft[key]])), mix: draft.mix, intensity: draft.intensity });
      Object.assign(draft, draft.targetDrafts.get(value) ?? { ...beatTargetDefaults(value), mix: beatTargetDefaultMix(value),
        intensity: value === "rgb_jitter.strength" ? "1" : draft.intensity });
      set("property", value); draw();
    }));
    const fixedJitter = !draft.preset && draft.property === "rgb_jitter.strength";
    const fixedIntensity = fixedJitter || draft.preset === "club_strobe";
    const mixModes = beatTargetMixModes(draft.property);
    if (!background && !draft.preset) {
      const mixField = choose("Combine", draft.mix, mixModes.map(value => [value, readable(value)]), value => set("mix", value));
      grid.append(mixField);
    }
    for (const [key, label, minimum, maximum] of numberFields) {
      const shell = field(label, `${minimum} to ${maximum}`), control = input("number");
      control.value = draft[key]; control.min = String(minimum); control.max = String(maximum); control.step = key === "beatsPerBar" ? "1" : "any";
      control.disabled = busy || (fixedJitter && BEAT_VALUE_KEYS.includes(key)) || (fixedIntensity && key === "intensity"); control.setAttribute("aria-label", label);
      control.addEventListener("input", () => set(key, control.value)); shell.append(control);
      (advancedFields.has(key) ? advancedGrid : grid).append(shell);
    }
    const filters = analyzedSource ? ["all", "strong", "downbeat", "bar"] : ["all", "downbeat", "bar"];
    const divisions = analyzedSource ? ["beat", "two_beats", "bar"] : ["beat", "half", "two_beats", "bar"];
    advancedGrid.append(choose("Beat filter", draft.beatFilter, filters.map(value => [value, readable(value)]), value => set("beatFilter", value)),
      choose("Beat division", draft.division, [["beat", "Each beat"], ["half", "Half beat"], ["two_beats", "Every two beats"], ["bar", "Each bar"]].filter(([value]) => divisions.includes(value)), value => set("division", value)));
    if (!background) advancedGrid.append(choose("Track bindings", draft.inheritance,
      [["stack", "Keep track beats"], ["override_track", "Replace track beats"]], value => set("inheritance", value)));
    const enabledField = element("label", "creator-check"), enabled = input("checkbox"); enabled.className = ""; enabled.checked = draft.enabled;
    enabled.disabled = busy; enabled.setAttribute("aria-label", "Enable beat binding");
    enabled.addEventListener("change", () => set("enabled", enabled.checked)); enabledField.append(enabled, element("span", "", "Enable beat binding")); grid.append(enabledField);
    const error = element("p", "inline-error"); error.hidden = true; error.setAttribute("role", "alert");
    const prepare = button(background ? "Prepare background pulse" : "Prepare beat effect", "button primary"); prepare.disabled = busy;
    prepare.addEventListener("click", () => {
      error.hidden = true;
      try {
        const values = {};
        for (const [key, label, minimum, maximum] of numberFields) {
          const value = Number(draft[key]);
          if (!String(draft[key]).trim() || !Number.isFinite(value) || value < minimum || value > maximum) throw new TypeError(`${label} must be between ${minimum} and ${maximum}.`);
          values[key] = value;
        }
        if (values.min > values.max) throw new TypeError("Minimum value must not exceed Maximum value.");
        if (!analyzedSource && !Number.isInteger(values.beatsPerBar)) throw new TypeError("Beats per bar must be a whole number.");
        if (!(background ? ["stack"] : ["stack", "override_track"]).includes(draft.inheritance)) throw new TypeError("Choose how this binding combines with track effects.");
        if (!draft.preset && !mixModes.includes(draft.mix)) throw new TypeError("Choose a supported Combine setting.");
        if (draft.preset && !presets.includes(draft.preset)) throw new TypeError("Choose a supported beat pattern.");
        if (fixedIntensity && values.intensity !== 1) throw new TypeError("RGB jitter uses the fixed donor pulse with intensity 1. Adjust its timing.");
        if (fixedJitter && (values.intensity !== 1 || BEAT_VALUE_KEYS.some((key, index) => values[key] !== BEAT_TARGET_DEFAULTS[draft.property][index]))) {
          throw new TypeError("RGB jitter uses the fixed donor pulse with intensity 1. Adjust its timing.");
        }
        if (!Object.hasOwn(targetLabels, draft.property) || !filters.includes(draft.beatFilter) || !divisions.includes(draft.division)) throw new TypeError("Choose supported beat controls.");
        const nextSources = structuredClone(sources), nextReactors = structuredClone(reactors);
        const containers = [project?.timeline, ...(project?.timeline?.tracks ?? []), ...(project?.timeline?.clips ?? [clip])].filter(Boolean);
        const allSources = containers.flatMap(item => Array.isArray(item.beat_sources) ? item.beat_sources : []);
        const allReactors = containers.flatMap(item => Array.isArray(item.beat_reactors) ? item.beat_reactors : []);
        let sourceId;
        if (analyzedSource) {
          sourceId = analyzedSource.id;
        } else if (draft.sourceKey === "new") {
          if (allSources.length >= 16) throw new TypeError("This project already has the maximum 16 beat sources. Reuse a source.");
          sourceId = nextEntityId("manual-beat", allSources.map(item => item?.id));
          nextSources.push({ id: sourceId, mode: "manual_bpm", bpm: values.bpm, offset: values.offset, time_signature: [values.beatsPerBar, 4], duration: values.sourceDuration });
        } else {
          const index = Number(draft.sourceKey);
          if (!sourceIndices.includes(index)) throw new TypeError("Choose an available manual source.");
          sourceId = sources[index].id;
          nextSources[index] = { ...nextSources[index], bpm: values.bpm, offset: values.offset,
            time_signature: [values.beatsPerBar, nextSources[index].time_signature?.[1] ?? 4], duration: values.sourceDuration };
        }
        const original = state.selected === "new" ? {} : nextReactors[Number(state.selected)];
        if (state.selected !== "new" && !editable(original)) throw new TypeError("Choose a supported beat binding.");
        const ownerBindingCount = background ? nextReactors.filter(reactor => reactor?.scope === "background" ||
          (reactor?.scope === "project" && reactor.targets?.some(target => Object.hasOwn(targetLabels, target.property)))).length : nextReactors.length;
        if (state.selected === "new" && (ownerBindingCount >= 16 || allReactors.length >= 64)) throw new TypeError("Beat binding limit reached: 16 per editing scope and 64 per project.");
        const changed = { ...original, id: original.id ?? nextEntityId("beat-effect", allReactors.map(item => item?.id)),
          enabled: draft.enabled, source_id: sourceId, scope, mix_mode: draft.inheritance,
          targets: draft.preset ? [] : [{ ...original.targets?.[0], property: draft.property, base: values.base, amount: values.amount, min: values.min, max: values.max, mix_mode: draft.mix }],
          response: { ...original.response, attack: values.attack, release: values.release, intensity: values.intensity },
          triggers: { ...original.triggers, beat_filter: draft.beatFilter, division: draft.division, phase_offset: values.phase, min_strength: analyzedSource ? values.threshold : 0 }
        };
        if (draft.preset) changed.preset = draft.preset;
        else delete changed.preset;
        if (state.selected === "new") nextReactors.push(changed); else nextReactors[Number(state.selected)] = changed;
        prepareCommand({ beat_sources: nextSources, beat_reactors: nextReactors });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    const actions = element("div", "creator-actions"); actions.append(prepare);
    if (draft.preset) content.append(element("p", "creator-field-help", "This preset combines its saved effects. Adjust the beat source, timing and response below. Choose Single effect to use individual controls."));
    if (fixedIntensity) content.append(element("p", "creator-field-help", "RGB jitter uses a fixed 20 px horizontal / 6 px vertical pulse with intensity 1. Timing remains adjustable."));
    if (!draft.preset && ["blur.strength", "grain.strength", "scanlines.line_opacity", "pixelate.strength", "glitch.strength", "vhs_damage.strength", "echo_trails.strength"].includes(draft.property)) content.append(element("p", "creator-field-help", "Maximum sets the pulse amount. Beat timing switches it on and off; Base, Amount and Intensity do not change this effect's peak."));
    if (!draft.preset && draft.property === "glow.strength") content.append(element("p", "creator-field-help", "Maximum sets the blur radius. The beat curve controls brightness, contrast and saturation; a nonzero Base also changes the image between beats."));
    if (!draft.preset && ["transform.x", "transform.y"].includes(draft.property)) content.append(element("p", "creator-field-help", "Position uses frame proportions: 0 is the left/top edge, 0.5 the center, and 1 the right/bottom edge. Add applies the beat amount to the existing position."));
    if (!draft.preset && draft.property === "transform.rotation") content.append(element("p", "creator-field-help", "Rotation is in degrees. Add applies the beat amount to the existing angle."));
    if (!draft.preset && ["transform.scale", "text.scale"].includes(draft.property)) content.append(element("p", "creator-field-help", "Scale is a factor: 1 is the original size; 0.5 is half-size and 2 is double-size."));
    if (state.selected !== "new") {
      const remove = button("Prepare binding removal", "button danger"); remove.disabled = busy;
      remove.addEventListener("click", () => prepareCommand({ beat_reactors: structuredClone(reactors.filter((_item, index) => index !== Number(state.selected))) }));
      actions.append(remove);
    }
    advanced.append(element("p", "creator-field-help", background
      ? "The first enabled binding for each background pulse is used."
      : "Flash, vignette-radius, blur, grain, scanline, pixelate and glow bindings stack independently. Other repeated effects use Combine."));
    advanced.append(element("p", "creator-field-help", analyzedSource
      ? "Track events use verified analysis with each audio clip's trim and placement. Half-beat interpolation is unavailable. Adjust the track and analysis attachments below. Smoothing stays 0.2 and randomness stays 0."
      : "Beats per bar controls bar and downbeat timing. A source cutoff of 0 keeps the source active throughout. Editing a shared source affects all its bindings. Strength filtering needs analyzed audio. Smoothing is 0.2 and randomness is 0. Animated effects and generated/mixed sources are not supported here."));
    content.append(grid, advanced);
    if (!analyzedSource && draft.sourceKey !== "new") content.append(element("p", "creator-field-help", "Changing this tempo updates every binding that uses this source."));
    content.append(error, actions);
  }
  draw(); return { element: root, capture };
}

export function createTrackBeatInspector({ project, state, busy = false, onPrepare }) {
  const root = element("details", "vme-track-beats"); root.open = state.open === true;
  root.append(element("summary", "", "Track beat events"));
  const capture = () => { state.open = root.open; };
  root.addEventListener("toggle", () => { if (root.isConnected) capture(); });
  const timeline = project.timeline;
  const sources = timeline.beat_sources ?? [];
  if (!Array.isArray(sources)) {
    root.append(element("p", "inline-notice", "Legacy timeline beat data is preserved. Inspect it in JSON Studio before adding a source."));
    return { element: root, capture };
  }
  const tracks = timeline.tracks.filter(track => track.type === "audio");
  const indices = sources.flatMap((source, index) => source?.mode === "audio_track" && Array.isArray(source.attachments) ? [index] : []);
  const signature = JSON.stringify([sources, tracks, timeline.clips.map(clip =>
    [clip.id, clip.type, clip.track, clip.media_id, clip.placeholder, clip.timeline_start, clip.in_time, clip.out_time, clip.duration])]);
  const reset = () => { state.signature = signature; state.dirty = false; state.selected = indices.length ? String(indices[0]) : "new"; state.drafts = new Map(); };
  if (!state.signature || (!state.dirty && state.signature !== signature)) reset();
  const content = element("div", "work-stack"); root.append(content);
  function draw() {
    content.replaceChildren();
    if (state.signature !== signature) {
      content.append(element("p", "inline-notice", "Track or beat data changed. Reload before preparing this retained draft."));
      const reload = button("Reload track events"); reload.disabled = busy;
      reload.addEventListener("click", () => { reset(); draw(); }); content.append(reload); return;
    }
    content.append(element("p", "creator-field-help", "Combine verified beat events from every clip on an audio track. This does not analyze a mixed waveform. First analyze each clip's audio artifact in Beat Analysis, then paste its map and receipt IDs here. Generated audio works the same way after import; the donor Generated and Mix source modes are unavailable."));
    if (!tracks.length) { content.append(element("p", "inline-notice", "Add an audio track before creating a track event source.")); return; }
    const choose = (label, value, choices, change) => {
      const shell = field(label), control = element("select", "creator-input");
      for (const [key, title] of choices) { const option = element("option", "", title); option.value = String(key); control.append(option); }
      control.value = String(value); control.disabled = busy; control.setAttribute("aria-label", label);
      control.addEventListener("change", () => change(control.value)); shell.append(control); return shell;
    };
    content.append(choose("Track event source", state.selected,
      [...indices.map(index => [String(index), sources[index].id]), ["new", "Add a track source"]],
      value => { state.selected = value; draw(); }));
    if (!state.drafts.has(state.selected)) {
      const original = state.selected === "new" ? {} : sources[Number(state.selected)];
      const containers = [timeline, ...timeline.tracks, ...timeline.clips];
      state.drafts.set(state.selected, { id: original.id ?? nextEntityId("track-events", containers.flatMap(item => Array.isArray(item.beat_sources) ? item.beat_sources.map(source => source?.id) : [])),
        track: String(original.audio_track ?? tracks[0].track), offset: String(original.offset ?? 0),
        members: new Map((original.attachments ?? []).map(member => [member.audio_clip_id, { map: member.beat_map_artifact_id, receipt: member.processing_receipt_artifact_id }])) });
    }
    const draft = state.drafts.get(state.selected), grid = element("div", "creator-form-grid two");
    const textField = (label, value, update, type = "text", disabled = false) => {
      const shell = field(label), control = input(type); control.value = value; control.disabled = busy || disabled;
      control.setAttribute("aria-label", label); control.addEventListener("input", () => { update(control.value); state.dirty = true; error.hidden = true; });
      shell.append(control); return shell;
    };
    grid.append(textField("Source ID", draft.id, value => { draft.id = value; }, "text", state.selected !== "new"),
      choose("Audio track", draft.track, tracks.map(track => [String(track.track), `${track.track} · ${track.name || "Audio"}`]),
        value => { draft.track = value; state.dirty = true; draw(); }),
      textField("Track beat offset (s)", draft.offset, value => { draft.offset = value; }, "number"));
    const clips = timeline.clips.filter(clip => clip.track === Number(draft.track));
    const unavailable = clips.length > 16 || clips.some(clip => clip.type !== "audio" || clip.placeholder != null || !clip.media_id);
    if (unavailable) content.append(element("p", "inline-notice", "This track needs 16 or fewer concrete audio clips. Resolve placeholders before attaching analysis."));
    for (const clip of clips.slice(0, 16)) {
      if (!draft.members.has(clip.id)) draft.members.set(clip.id, { map: "", receipt: "" });
      const member = draft.members.get(clip.id), row = element("div", "creator-form-grid two");
      row.append(textField(`Beat map for ${clip.id}`, member.map, value => { member.map = value; }),
        textField(`Analysis receipt for ${clip.id}`, member.receipt, value => { member.receipt = value; }));
      grid.append(row);
    }
    if (!clips.length) content.append(element("p", "inline-notice", "This valid empty track produces no beat effects. Adding a clip later requires its verified analysis."));
    const error = element("p", "inline-error"); error.hidden = true; error.setAttribute("role", "alert");
    const prepare = button("Prepare track events", "button primary"); prepare.disabled = busy || unavailable;
    prepare.addEventListener("click", () => {
      error.hidden = true;
      try {
        if (unavailable || !tracks.some(track => track.track === Number(draft.track))) throw new TypeError("Choose a supported audio track.");
        if (!/^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$/.test(draft.id)) throw new TypeError("Source ID must use 1–96 letters, numbers, dots, colons, underscores or hyphens.");
        const offset = Number(draft.offset);
        if (!draft.offset.trim() || !Number.isFinite(offset) || offset < -3600 || offset > 86400) throw new TypeError("Track beat offset must be between -3600 and 86400 seconds.");
        const attachments = clips.map(clip => {
          const member = draft.members.get(clip.id);
          if (![member.map, member.receipt].every(value => /^sha256:[0-9a-f]{64}$/.test(value)) || member.map === member.receipt) throw new TypeError(`Provide distinct valid map and receipt IDs for ${clip.id}.`);
          return { audio_clip_id: clip.id, beat_map_artifact_id: member.map, processing_receipt_artifact_id: member.receipt };
        });
        const changed = { id: draft.id, mode: "audio_track", audio_track: Number(draft.track), offset, attachments };
        const next = structuredClone(timeline), nextSources = structuredClone(sources);
        if (state.selected === "new") {
          const allSources = [timeline, ...timeline.tracks, ...timeline.clips].flatMap(item => Array.isArray(item.beat_sources) ? item.beat_sources : []);
          if (allSources.length >= 16 || allSources.some(source => source?.id === draft.id)) throw new TypeError("Use a unique source ID within the maximum 16 beat sources.");
          nextSources.push(changed);
        } else nextSources[Number(state.selected)] = changed;
        const attachmentCount = nextSources.reduce((count, source) => count + (Array.isArray(source?.attachments) ? source.attachments.length : source?.beat_map_artifact_id ? 1 : 0), 0);
        if (attachmentCount > 16) throw new TypeError("The project supports at most 16 verified analysis attachments.");
        next.beat_sources = nextSources;
        onPrepare({ type: "replace_timeline", timeline: next });
      } catch (failure) { error.textContent = failure.message || String(failure); error.hidden = false; }
    });
    content.append(grid, element("p", "creator-field-help", "Preview and apply the prepared change. Then choose this track source in Beat effects above. Every clip's trim, placement and analysis lineage are verified again for rendering; no first-clip fallback."), error, prepare);
  }
  draw(); return { element: root, capture };
}

function bytesToBase64(bytes) {
  let binary = "";
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, Math.min(bytes.length, offset + chunkSize)));
  }
  return globalThis.btoa(binary);
}

async function mediaFileSample(file, signal) {
  const sampleBytes = 65536;
  const middleOffset = Math.max(0, Math.floor((file.size - sampleBytes) / 2));
  const first = new Uint8Array(await file.slice(0, sampleBytes).arrayBuffer());
  const middle = new Uint8Array(await file.slice(middleOffset, middleOffset + sampleBytes).arrayBuffer());
  const last = new Uint8Array(await file.slice(Math.max(0, file.size - sampleBytes)).arrayBuffer());
  if (signal.aborted) throw new DOMException("Media upload was stopped.", "AbortError");
  const sample = new Uint8Array(first.length + middle.length + last.length);
  sample.set(first);
  sample.set(middle, first.length);
  sample.set(last, first.length + middle.length);
  const digest = new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", sample));
  return [...digest].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function inlineMediaPayload(file, maximumBytes) {
  if (!(file instanceof globalThis.Blob)) throw new TypeError("Choose one local media file.");
  if (!Number.isSafeInteger(file.size) || file.size < 1 || file.size > maximumBytes) {
    throw new RangeError(`Media must contain 1 to ${maximumBytes.toLocaleString()} bytes.`);
  }
  const bytes = new Uint8Array(await file.arrayBuffer());
  const digest = new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes));
  const sha256 = [...digest].map((value) => value.toString(16).padStart(2, "0")).join("");
  return Object.freeze({
    size_bytes: bytes.byteLength,
    sha256,
    content: bytesToBase64(bytes)
  });
}

function displayJson(value, maximum = 32_768) {
  const text = JSON.stringify(value, null, 2);
  return text.length > maximum ? `${text.slice(0, maximum)}\n… bounded display` : text;
}

function resultPanel(label, value) {
  const panel = element("details", "panel creator-result-panel");
  panel.append(element("summary", "", readable(label.toLowerCase())));
  panel.append(element("pre", "creator-json", displayJson(value)));
  return panel;
}

function selectorKey(selector) {
  return selector.kind === "named" ? `named:${selector.name}` : "current";
}

// S4-P2-03: a committed timeline edit is anchored to its server receipt, in
// the same `selector|revision|change_token` form the editor builds from a
// project load, so undo history survives a failed post-commit reload.
export function vmeReceiptAnchor(receipt) {
  if (!receipt?.project || !Number.isInteger(receipt.revision) || typeof receipt.change_token !== "string") return null;
  return `${selectorKey(receipt.project)}|${receipt.revision}|${receipt.change_token}`;
}

// History is reset only when the loaded project moved somewhere other than our
// own commit. While the view still shows the snapshot from just before a commit
// whose reload failed, the history anchored to that commit stays valid.
export function vmeHistoryNeedsReset(historyAnchor, currentAnchor, pendingCommit = null) {
  if (historyAnchor === null || historyAnchor === currentAnchor) return false;
  return !(pendingCommit && pendingCommit.anchor === historyAnchor && pendingCommit.staleAnchor === currentAnchor);
}

// Reload after a committed mutation. Failure is non-fatal: the edit is saved,
// so the caller is told through onSyncError and live updates catch up later.
export async function reloadAfterVmeCommit({ reload, apply, onSyncError = () => {}, attempts = 2, signal = null }) {
  let lastError = null;
  for (let attempt = 0; attempt < Math.max(1, attempts); attempt += 1) {
    if (signal?.aborted) return false;
    try {
      apply(await reload());
      return true;
    } catch (error) {
      if (error?.name === "AbortError" || signal?.aborted) return false;
      lastError = error;
    }
  }
  onSyncError(lastError);
  return false;
}

// Commit, record history from the receipt at once, then reload separately.
export async function commitVmeTimelineEdit({ commit, onCommitted = null, reload, apply, onSyncError, attempts = 2, signal = null }) {
  const receipt = await commit();
  if (!receipt) return receipt;
  onCommitted?.(receipt);
  await reloadAfterVmeCommit({ reload, apply, onSyncError, attempts, signal });
  return receipt;
}

function projectLabel(selector) {
  return selector.kind === "named" ? selector.name : "Current project";
}

function concurrency(load) {
  if (!load) throw new TypeError("Load the selected project first.");
  return load.selector.kind === "current"
    ? { expectedChangeToken: load.change_token, expectedRevision: null }
    : { expectedChangeToken: null, expectedRevision: load.revision };
}

function requestFields(load) {
  const proof = concurrency(load);
  return load.selector.kind === "current"
    ? { expected_change_token: proof.expectedChangeToken }
    : { expected_revision: proof.expectedRevision };
}

function createLifecycle(reportError) {
  let active = true;
  let suspended = false;
  let epoch = 0;
  let controller = null;
  return {
    run(context, operation, onSuccess, onFailure) {
      controller?.abort();
      const requestController = new AbortController();
      controller = requestController;
      epoch += 1;
      const requestEpoch = epoch;
      Promise.resolve()
        .then(() => operation(requestController.signal))
        .then((value) => {
          if (active && !suspended && requestEpoch === epoch) onSuccess(value);
        })
        .catch((error) => {
          if (error?.name === "AbortError" || !active || suspended || requestEpoch !== epoch) return;
          reportError(context, error);
          onFailure(error);
        });
    },
    isActive: () => active && !suspended,
    cancel() {
      epoch += 1;
      controller?.abort();
      controller = null;
    },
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
    resume() { if (active) suspended = false; }
  };
}

function workspaceHeader(title, description, chips = []) {
  const header = element("header", "project-workspace-header");
  const copy = element("div", "project-workspace-heading");
  copy.append(
    element("h2", "", title),
    element("p", "", description)
  );
  const row = element("div", "creator-chip-row");
  chips.forEach(({ label, tone = "" }) => row.append(element("span", `status-chip${tone ? ` ${tone}` : ""}`, label)));
  header.append(copy, row);
  return header;
}

function loadInitialSelector(fallback = { kind: "current" }) {
  try {
    const requested = new URLSearchParams(globalThis.location?.search || "").get("vme_project");
    if (!requested) return { ...fallback };
    if (requested === "current") return { kind: "current" };
    return { kind: "named", name: requested };
  } catch (_error) {
    return { ...fallback };
  }
}

export function defaultTimelineCommand(project) {
  return {
    type: "set_output",
    output: structuredClone(project?.output ?? {
      width: 1920,
      height: 1080,
      fps: 30,
      filename: "video.mp4"
    })
  };
}

function nextEntityId(prefix, values) {
  const used = new Set(values.map((value) => String(value)));
  for (let index = 1; index <= 10_000; index += 1) {
    const candidate = `${prefix}-${index}`;
    if (!used.has(candidate)) return candidate;
  }
  throw new RangeError(`No bounded ${prefix} identity is available.`);
}

function compatibleTrack(project, media, fallback = 0) {
  const family = String(media?.media_type || "video/").split("/", 1)[0];
  const expected = family === "image" ? "video" : family;
  return project.timeline.tracks.find((track) => track.type === expected)?.track ?? fallback;
}

export function projectTransitionCount(timeline) {
  return (Array.isArray(timeline?.transitions) ? timeline.transitions.length : 0)
    + (Array.isArray(timeline?.transition_pairs) ? timeline.transition_pairs.length : 0);
}

export function isVmeImportableMediaType(mediaType) {
  const normalized = String(mediaType || "").trim().toLowerCase();
  return normalized.startsWith("video/") || normalized.startsWith("audio/") || normalized.startsWith("image/");
}

export function timelineCommandTemplate(
  type,
  project,
  { selectedMediaId = null, selectedClipId = null, selectedArtifactId = null, selectedArtifact = null } = {}
) {
  if (!project?.timeline || !Array.isArray(project.media_bin)) {
    throw new TypeError("project must expose a VME timeline and media bin");
  }
  const media = project.media_bin.find((item) => item.media_id === selectedMediaId) ?? project.media_bin[0] ?? null;
  const externalArtifactId = ARTIFACT_ID.test(String(selectedArtifactId || "")) &&
    !project.media_bin.some((item) => item.artifact_id === selectedArtifactId)
    ? selectedArtifactId
    : null;
  const preferredArtifactId = externalArtifactId ?? media?.artifact_id ?? "sha256:" + "0".repeat(64);
  const preferredMediaId = externalArtifactId
    ? `media-${externalArtifactId.slice("sha256:".length, "sha256:".length + 20)}`
    : media?.media_id ?? "media-1";
  const clip = project.timeline.clips.find((item) => item.id === selectedClipId) ?? project.timeline.clips[0] ?? null;
  const track = project.timeline.tracks.find((item) => item.track === clip?.track) ?? project.timeline.tracks[0] ?? { track: 0, type: "video", name: "Video" };
  const transition = [...project.timeline.transitions, ...project.timeline.transition_pairs][0] ?? null;
  const visualClips = project.timeline.clips.filter((item) => ["video", "image"].includes(item.type))
    .sort((left, right) => left.track - right.track ||
      (left.timeline_start ?? left.start_at ?? 0) - (right.timeline_start ?? right.start_at ?? 0) ||
      left.id.localeCompare(right.id));
  const firstVisual = visualClips[0] ?? null;
  const nextVisual = firstVisual
    ? visualClips.find((item) => item.track === firstVisual.track && item.id !== firstVisual.id) ?? null
    : null;
  const nextClipId = nextEntityId("clip", project.timeline.clips.map((item) => item.id));
  const nextTransitionId = nextEntityId(
    "transition",
    [...project.timeline.transitions, ...project.timeline.transition_pairs].map((item) => item.id)
  );
  const usedTracks = new Set(project.timeline.tracks.map((item) => item.track));
  const nextTrack = Array.from({ length: 201 }, (_value, index) => index).find((index) => !usedTracks.has(index)) ?? 200;
  const mediaType = String(media?.media_type || "video/").split("/", 1)[0];
  const clipType = mediaType === "image" ? "image" : ["audio", "video"].includes(mediaType) ? mediaType : "video";
  const basicClip = {
    id: nextClipId,
    type: clipType,
    track: compatibleTrack(project, media, track.track),
    timeline_start: 0,
    in_time: 0,
    duration: 5,
    ...(media ? { media_id: media.media_id } : { placeholder: { state: "pending" } })
  };
  switch (type) {
    case "register_artifact":
      return { type, artifact_id: preferredArtifactId, media_id: preferredMediaId,
        display_name: externalArtifactId ? (selectedArtifact?.artifact_id === externalArtifactId ? artifactName(selectedArtifact) || artifactTypeLabel(selectedArtifact) : "Media Library item") : media?.display_name ?? "Media Library item" };
    case "remove_media":
      return { type, media_id: media?.media_id ?? "media-1", cascade: false };
    case "insert_artifact_clip":
      return { type, artifact_id: media?.artifact_id ?? "sha256:" + "0".repeat(64), media_id: media?.media_id ?? "media-1", display_name: media?.display_name ?? "Media", clip: basicClip };
    case "add_track":
      return { type, track: { track: nextTrack, type: "video", name: `Video ${nextTrack}` } };
    case "update_track":
      return { type, track: track.track, patch: { name: track.name ?? readable(track.type) } };
    case "remove_track":
      return { type, track: track.track, cascade: false };
    case "renumber_tracks":
      return { type, mapping: [{ from: track.track, to: nextTrack }] };
    case "duplicate_track": {
      const source = project.timeline.tracks.find((item) => item.type !== "text") ?? track;
      const sourceClips = project.timeline.clips.filter((item) => item.track === source.track);
      const used = project.timeline.clips.map((item) => item.id);
      const clipIds = sourceClips.map((item) => {
        const id = nextEntityId(`${item.id.slice(0, 80)}-copy`, used);
        used.push(id);
        return id;
      });
      return { type, track: source.track, to_track: nextTrack, clip_ids: clipIds };
    }
    case "add_clip":
      return { type, clip: basicClip };
    case "update_clip":
      return { type, clip_id: clip?.id ?? "clip-1", patch: { timeline_start: clip?.timeline_start ?? clip?.start_at ?? 0 } };
    case "move_clip":
      return { type, clip_id: clip?.id ?? "clip-1", timeline_start: clip?.timeline_start ?? clip?.start_at ?? 0, track: clip?.track ?? track.track };
    case "remove_clip":
      return { type, clip_id: clip?.id ?? "clip-1" };
    case "resolve_placeholder":
      return { type, clip_id: clip?.id ?? "clip-1", media_id: media?.media_id ?? "media-1", duration: clip?.duration ?? 5 };
    case "add_transition":
      return { type, collection: "transitions", transition: { id: nextTransitionId, type: "fade", duration: 0.5, from_clip_id: firstVisual?.id ?? null, to_clip_id: nextVisual?.id ?? null } };
    case "update_transition":
      return { type, collection: project.timeline.transitions.includes(transition) ? "transitions" : "transition_pairs", transition_id: transition?.id ?? "transition-1", patch: { duration: transition?.duration ?? 0.5 } };
    case "remove_transition":
      return { type, collection: project.timeline.transitions.includes(transition) ? "transitions" : "transition_pairs", transition_id: transition?.id ?? "transition-1" };
    case "replace_timeline":
      return { type, timeline: structuredClone(project.timeline) };
    case "set_output":
      return { type, output: structuredClone(project.output) };
    case "set_subtitle_clips": {
      const textTrack = project.timeline.tracks.find((item) => item.type === "text");
      return { type, track: textTrack?.track ?? nextTrack, clips: [], create_track: textTrack === undefined };
    }
    case "compound":
      return { type, commands: [{ type: "set_output", output: structuredClone(project.output) }] };
    default:
      throw new TypeError("timeline command type is unsupported");
  }
}

function guidedText(label, value, update, { placeholder = "", maximum = 4000 } = {}) {
  const shell = field(label);
  const control = input("text");
  control.value = value ?? "";
  control.placeholder = placeholder;
  control.maxLength = maximum;
  control.addEventListener("change", () => update(control.value));
  shell.append(control);
  return shell;
}

function guidedNumber(label, value, update, { minimum = null, maximum = null, step = "any" } = {}) {
  const shell = field(label);
  const control = input("number");
  if (value !== null && value !== undefined) control.value = String(value);
  if (minimum !== null) control.min = String(minimum);
  if (maximum !== null) control.max = String(maximum);
  control.step = String(step);
  control.addEventListener("change", () => {
    if (control.value === "") return;
    const number = Number(control.value);
    if (Number.isFinite(number)) update(number);
  });
  shell.append(control);
  return shell;
}

function guidedSelect(label, value, options, update) {
  const shell = field(label);
  const control = element("select", "creator-input");
  control.setAttribute("aria-label", label);
  options.forEach(([optionValue, optionLabel]) => {
    const option = element("option", "", optionLabel);
    option.value = String(optionValue);
    option.selected = String(value) === String(optionValue);
    control.append(option);
  });
  control.addEventListener("change", () => update(control.value));
  shell.append(control);
  return shell;
}

function guidedBoolean(label, value, update) {
  const shell = field(label);
  const row = element("div", "creator-check");
  const control = input("checkbox");
  control.className = "creator-checkbox";
  control.setAttribute("aria-label", label);
  control.checked = value === true;
  control.addEventListener("change", () => update(control.checked));
  row.append(control, element("span", "", label));
  shell.append(row);
  return shell;
}

function guidedJson(label, value, update, report) {
  const shell = field(label, "Advanced settings use JSON. Unsupported fields will be rejected.");
  const control = element("textarea", "creator-input creator-code-editor");
  control.rows = 8;
  control.spellcheck = false;
  control.value = JSON.stringify(value, null, 2);
  control.addEventListener("change", () => {
    try {
      const parsed = JSON.parse(control.value);
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new TypeError(`${label} must be one JSON object.`);
      }
      report("");
      update(parsed);
    } catch (error) {
      report(error instanceof Error ? error.message : `${label} is invalid.`);
    }
  });
  shell.append(control);
  return shell;
}

export const VME_TRANSITION_OPTIONS = Object.freeze([
  ["cut", "Cut"], ["fade", "Crossfade"], ["fadeblack", "Fade via black"],
  ["fadewhite", "Fade via white"], ["dissolve", "Dissolve"],
  ["wipeleft", "Wipe left"], ["wiperight", "Wipe right"],
  ["wipeup", "Wipe up"], ["wipedown", "Wipe down"],
  ["slideleft", "Slide left"], ["slideright", "Slide right"],
  ["slideup", "Slide up"], ["slidedown", "Slide down"],
  ["circleopen", "Circle open"], ["circleclose", "Circle close"],
  ["radial", "Radial"], ["rectcrop", "Rectangle crop"],
  ["smoothleft", "Smooth left"], ["smoothright", "Smooth right"],
  ["smoothup", "Smooth up"], ["smoothdown", "Smooth down"],
  ["zoomin", "Zoom in"]
]);

function transitionTypeOptions(current, optional = false) {
  const choices = optional ? [["", "Keep current"]] : [...VME_TRANSITION_OPTIONS];
  if (optional) choices.push(...VME_TRANSITION_OPTIONS);
  if (current && !VME_TRANSITION_OPTIONS.some(([value]) => value === current)) {
    choices.unshift([current, `Unsupported saved type: ${String(current).slice(0, 40)}`]);
  }
  return choices;
}

export function renderGuidedTimelineCommand(command, project, commit, encoderCapabilities = null) {
  const shell = element("section", "vme-guided-command");
  const grid = element("div", "creator-form-grid two");
  const localError = element("p", "inline-error");
  localError.hidden = true;
  const report = (message) => {
    localError.textContent = message;
    localError.hidden = !message;
  };
  const update = (change) => {
    change();
    report("");
    commit(command);
  };
  const mediaOptions = project.media_bin.map((item) => [item.media_id, item.display_name || item.media_id]);
  const trackOptions = project.timeline.tracks.map((item) => [item.track, `${item.track} · ${readable(item.type)} · ${item.name || "Unnamed"}`]);
  const clipOptions = project.timeline.clips.map((item) => [item.id, `${item.id} · ${readable(item.type)}`]);
  const transitionOptions = [
    ...project.timeline.transitions.map((item) => [item.id, `Transitions · ${item.id}`]),
    ...project.timeline.transition_pairs.map((item) => [item.id, `Pairs · ${item.id}`])
  ];
  const addAdvanced = (label, value, setter) => {
    const details = element("details", "vme-guided-advanced");
    details.append(element("summary", "", `Advanced ${label}`), guidedJson(label, value, (next) => update(() => setter(next)), report));
    shell.append(details);
  };

  if (command.type === "register_artifact") {
    grid.append(
      guidedText("Artifact identity", command.artifact_id, (value) => update(() => { command.artifact_id = value.trim(); }), { placeholder: "sha256:…" }),
      guidedText("Project media identity", command.media_id, (value) => update(() => { command.media_id = value.trim(); })),
      guidedText("Display name", command.display_name, (value) => update(() => { command.display_name = value; }))
    );
  } else if (command.type === "remove_media") {
    grid.append(
      guidedSelect("Project media", command.media_id, mediaOptions, (value) => update(() => { command.media_id = value; })),
      guidedBoolean("Also remove dependent clips", command.cascade, (value) => update(() => { command.cascade = value; }))
    );
  } else if (command.type === "insert_artifact_clip") {
    grid.append(
      guidedText("Artifact identity", command.artifact_id, (value) => update(() => { command.artifact_id = value.trim(); }), { placeholder: "sha256:…" }),
      guidedText("Project media identity", command.media_id, (value) => update(() => { command.media_id = value.trim(); })),
      guidedText("Display name", command.display_name, (value) => update(() => { command.display_name = value; })),
      guidedText("Clip identity", command.clip?.id, (value) => update(() => { command.clip.id = value.trim(); })),
      guidedSelect("Clip type", command.clip?.type, [["video", "Video"], ["image", "Image"], ["audio", "Audio"], ["text", "Text"]], (value) => update(() => { command.clip.type = value; })),
      guidedSelect("Track", command.clip?.track, trackOptions, (value) => update(() => { command.clip.track = Number(value); })),
      guidedNumber("Timeline start (seconds)", command.clip?.timeline_start, (value) => update(() => { command.clip.timeline_start = value; }), { minimum: 0 }),
      guidedNumber("Duration (seconds)", command.clip?.duration, (value) => update(() => { command.clip.duration = value; }), { minimum: 0.001 })
    );
    addAdvanced("clip object", command.clip, (value) => { command.clip = value; });
  } else if (command.type === "add_track") {
    grid.append(
      guidedNumber("Track number", command.track?.track, (value) => update(() => { command.track.track = value; }), { minimum: 0, maximum: 200, step: 1 }),
      guidedSelect("Track type", command.track?.type, [["video", "Video"], ["audio", "Audio"], ["text", "Text"]], (value) => update(() => { command.track.type = value; })),
      guidedText("Track name", command.track?.name, (value) => update(() => { command.track.name = value; }))
    );
    addAdvanced("track object", command.track, (value) => { command.track = value; });
  } else if (command.type === "update_track") {
    grid.append(
      guidedSelect("Track", command.track, trackOptions, (value) => update(() => { command.track = Number(value); })),
      guidedText("Name", command.patch?.name, (value) => update(() => { command.patch.name = value; })),
      guidedNumber("Volume", command.patch?.volume, (value) => update(() => { command.patch.volume = value; }), { minimum: 0, maximum: 2 })
    );
    addAdvanced("track patch", command.patch, (value) => { command.patch = value; });
  } else if (command.type === "renumber_tracks") {
    grid.append(element("p", "field-help",
      "Each row moves one layer to a new number; clips and beat references follow. Numbers must stay unique."));
    addAdvanced("track mapping", { mapping: command.mapping }, (value) => { command.mapping = value.mapping; });
  } else if (command.type === "duplicate_track") {
    grid.append(
      guidedSelect("Layer to copy", command.track, trackOptions, (value) => update(() => { command.track = Number(value); })),
      guidedNumber("New layer number", command.to_track, (value) => update(() => { command.to_track = value; }), { minimum: 0, maximum: 200, step: 1 })
    );
    addAdvanced("new clip identities", { clip_ids: command.clip_ids }, (value) => { command.clip_ids = value.clip_ids; });
  } else if (command.type === "remove_track") {
    grid.append(
      guidedSelect("Track", command.track, trackOptions, (value) => update(() => { command.track = Number(value); })),
      guidedBoolean("Also remove dependent clips", command.cascade, (value) => update(() => { command.cascade = value; }))
    );
  } else if (command.type === "add_clip") {
    grid.append(
      guidedText("Clip identity", command.clip?.id, (value) => update(() => { command.clip.id = value.trim(); })),
      guidedSelect("Clip type", command.clip?.type, [["video", "Video"], ["image", "Image"], ["audio", "Audio"], ["text", "Text"]], (value) => update(() => { command.clip.type = value; })),
      guidedSelect("Track", command.clip?.track, trackOptions, (value) => update(() => { command.clip.track = Number(value); })),
      guidedSelect("Media", command.clip?.media_id, mediaOptions, (value) => update(() => { command.clip.media_id = value; })),
      guidedNumber("Timeline start (seconds)", command.clip?.timeline_start, (value) => update(() => { command.clip.timeline_start = value; }), { minimum: 0 }),
      guidedNumber("Source in (seconds)", command.clip?.in_time, (value) => update(() => { command.clip.in_time = value; }), { minimum: 0 }),
      guidedNumber("Duration (seconds)", command.clip?.duration, (value) => update(() => { command.clip.duration = value; }), { minimum: 0.001 }),
      guidedText("Text content", command.clip?.text, (value) => update(() => { command.clip.text = value; }), { maximum: 4000 })
    );
    addAdvanced("clip object", command.clip, (value) => { command.clip = value; });
  } else if (command.type === "update_clip") {
    grid.append(
      guidedSelect("Clip", command.clip_id, clipOptions, (value) => update(() => { command.clip_id = value; })),
      guidedNumber("Timeline start (seconds)", command.patch?.timeline_start, (value) => update(() => { command.patch.timeline_start = value; }), { minimum: 0 }),
      guidedNumber("Source in (seconds)", command.patch?.in_time, (value) => update(() => { command.patch.in_time = value; }), { minimum: 0 }),
      guidedNumber("Duration (seconds)", command.patch?.duration, (value) => update(() => { command.patch.duration = value; }), { minimum: 0.001 }),
      guidedNumber("Opacity", command.patch?.opacity, (value) => update(() => { command.patch.opacity = value; }), { minimum: 0, maximum: 1 }),
      guidedNumber("Volume", command.patch?.volume, (value) => update(() => { command.patch.volume = value; }), { minimum: 0, maximum: 4 })
    );
    addAdvanced("clip patch", command.patch, (value) => { command.patch = value; });
  } else if (command.type === "move_clip") {
    grid.append(
      guidedSelect("Clip", command.clip_id, clipOptions, (value) => update(() => { command.clip_id = value; })),
      guidedSelect("Destination track", command.track, trackOptions, (value) => update(() => { command.track = Number(value); })),
      guidedNumber("Timeline start (seconds)", command.timeline_start, (value) => update(() => { command.timeline_start = value; }), { minimum: 0 })
    );
  } else if (command.type === "remove_clip") {
    grid.append(guidedSelect("Clip", command.clip_id, clipOptions, (value) => update(() => { command.clip_id = value; })));
  } else if (command.type === "resolve_placeholder") {
    grid.append(
      guidedSelect("Placeholder clip", command.clip_id, clipOptions, (value) => update(() => { command.clip_id = value; })),
      guidedSelect("Resolved media", command.media_id, mediaOptions, (value) => update(() => { command.media_id = value; })),
      guidedNumber("Duration (seconds)", command.duration, (value) => update(() => { command.duration = value; }), { minimum: 0.001 }),
      guidedNumber("Source out (seconds)", command.out_time, (value) => update(() => { command.out_time = value; }), { minimum: 0.001 })
    );
  } else if (command.type === "add_transition") {
    const transition = command.transition;
    const visualClipOptions = project.timeline.clips.filter((item) => ["video", "image"].includes(item.type))
      .map((item) => [item.id, `${item.id} · ${readable(item.type)}`]);
    const transitionClipOptions = (current) => {
      const options = [["", "None"], ...visualClipOptions];
      if (current && !visualClipOptions.some(([id]) => id === current)) {
        options.splice(1, 0, [current, `${current} · Not a visual clip`]);
      }
      return options;
    };
    grid.append(
      guidedSelect("Collection", command.collection, [["transitions", "Transitions"], ["transition_pairs", "Transition pairs"]], (value) => update(() => { command.collection = value; })),
      guidedText("Transition identity", transition?.id, (value) => update(() => { transition.id = value.trim(); })),
      guidedSelect("Transition type", transition?.type, transitionTypeOptions(transition?.type),
        (value) => update(() => { transition.type = value; })),
      guidedNumber("Duration (seconds)", transition?.duration, (value) => update(() => { transition.duration = value; }), { minimum: 0, maximum: 60 }),
      guidedSelect("From clip", transition?.from_clip_id, transitionClipOptions(transition?.from_clip_id), (value) => update(() => { transition.from_clip_id = value || null; })),
      guidedSelect("To clip", transition?.to_clip_id, transitionClipOptions(transition?.to_clip_id), (value) => update(() => { transition.to_clip_id = value || null; }))
    );
    addAdvanced("transition object", transition, (value) => { command.transition = value; });
  } else if (command.type === "update_transition") {
    grid.append(
      guidedSelect("Collection", command.collection, [["transitions", "Transitions"], ["transition_pairs", "Transition pairs"]], (value) => update(() => { command.collection = value; })),
      guidedSelect("Transition", command.transition_id, transitionOptions, (value) => update(() => { command.transition_id = value; })),
      guidedSelect("Transition type", command.patch?.type ?? "", transitionTypeOptions(command.patch?.type, true),
        (value) => update(() => {
          if (value) command.patch.type = value;
          else delete command.patch.type;
        })),
      guidedNumber("Duration (seconds)", command.patch?.duration, (value) => update(() => { command.patch.duration = value; }), { minimum: 0, maximum: 60 })
    );
    addAdvanced("transition patch", command.patch, (value) => { command.patch = value; });
  } else if (command.type === "remove_transition") {
    grid.append(
      guidedSelect("Collection", command.collection, [["transitions", "Transitions"], ["transition_pairs", "Transition pairs"]], (value) => update(() => { command.collection = value; })),
      guidedSelect("Transition", command.transition_id, transitionOptions, (value) => update(() => { command.transition_id = value; }))
    );
  } else if (command.type === "set_output") {
    const output = command.output;
    const qualifiedChoices = (current, choices) => choices.some(([value]) => value === current)
      ? choices
      : [[current, `Unsupported saved value: ${String(current).slice(0, 60)}`], ...choices];
    const scaleQuality = output.scale_quality ?? "auto";
    const frameInterpolation = output.fps_interpolation ?? "auto";
    const acceleration = output.acceleration ?? "auto";
    const encoder = output.video_encoder ?? "auto";
    const gpuDevice = output.gpu_device ?? "auto";
    const gpuChoices = [["auto", "Auto (first available GPU)"], ...(encoderCapabilities?.devices ?? [])
      .filter((row) => row.available).map((row) => [row.device_uuid, `${row.name} (${row.physical_index})`])];
    const fitMode = output.fit_mode ?? "auto";
    const fitChoices = [["auto", "Auto (contain)"], ["contain", "Contain"], ["cover", "Cover"], ["stretch", "Stretch"]];
    const savedFitAliases = { fill: "Fill (cover)", fit: "Fit (contain)", letterbox: "Letterbox (contain)" };
    if (Object.hasOwn(savedFitAliases, fitMode)) fitChoices.unshift([fitMode, savedFitAliases[fitMode]]);
    grid.append(
      guidedNumber("Width", output.width, (value) => update(() => { output.width = value; }), { minimum: 16, maximum: 16384, step: 1 }),
      guidedNumber("Height", output.height, (value) => update(() => { output.height = value; }), { minimum: 16, maximum: 16384, step: 1 }),
      guidedNumber("Frames per second", output.fps, (value) => update(() => { output.fps = value; }), { minimum: 0.1, maximum: 240 }),
      guidedText("Output filename", output.filename, (value) => update(() => { output.filename = value.trim(); }), { maximum: 255 }),
      guidedSelect("Fit mode", fitMode, qualifiedChoices(fitMode, fitChoices), (value) => update(() => { output.fit_mode = value; })),
      guidedSelect("Scale quality", scaleQuality, qualifiedChoices(scaleQuality, [["auto", "Auto (Lanczos)"], ["fast", "Fast"], ["bilinear", "Bilinear"], ["bicubic", "Bicubic"], ["lanczos", "Lanczos"], ["spline", "Spline"], ["hq", "High quality (Lanczos)"]]), (value) => update(() => { output.scale_quality = value; })),
      guidedSelect("Frame interpolation", frameInterpolation, qualifiedChoices(frameInterpolation, [["auto", "Auto (off)"], ["off", "Off"], ["minterpolate", "Motion interpolation (CPU)"]]), (value) => update(() => { output.fps_interpolation = value; })),
      guidedSelect("Acceleration", acceleration, qualifiedChoices(acceleration, [["auto", "Auto (checked GPU or CPU)"], ["cpu", "CPU"], ["gpu", "GPU"]]), (value) => update(() => { output.acceleration = value; })),
      guidedSelect("Video encoder", encoder, qualifiedChoices(encoder, [["auto", "Auto"], ["libx264", "CPU H.264"], ["h264_nvenc", "NVIDIA H.264"]]), (value) => update(() => { output.video_encoder = value; })),
      guidedSelect("Encoding GPU", gpuDevice, qualifiedChoices(gpuDevice, gpuChoices), (value) => update(() => { output.gpu_device = value; output.gpu_index = "auto"; })),
      guidedBoolean("Allow CPU fallback", output.cpu_fallback ?? acceleration === "auto", (value) => update(() => { output.cpu_fallback = value; })),
      guidedNumber("Threads (0 = auto)", output.threads ?? 0, (value) => update(() => { output.threads = value; }), { minimum: 0, maximum: 32, step: 1 })
    );
    shell.append(element("p", "inline-notice", "Use Check encoders in Render to find available GPUs. Checks expire after five minutes; Auto uses CPU without a recent check. GPU acceleration encodes the video; effects and motion interpolation still use CPU. CPU fallback allows one retry after a GPU encoding failure. Other GPU families and AI modes are unavailable on this runtime."));
    addAdvanced("output object", output, (value) => { command.output = value; });
  } else if (command.type === "set_subtitle_clips") {
    grid.append(
      guidedSelect("Text track", command.track, trackOptions, (value) => update(() => { command.track = Number(value); })),
      guidedBoolean("Create the text track if absent", command.create_track, (value) => update(() => { command.create_track = value; }))
    );
    const clips = element("details", "vme-guided-advanced");
    clips.open = true;
    const clipsField = guidedJson("Subtitle clip array wrapper", { clips: command.clips, positions: command.positions ?? null }, (value) => update(() => {
      command.clips = Array.isArray(value.clips) ? value.clips : [];
      if (Array.isArray(value.positions)) command.positions = value.positions;
      else delete command.positions;
    }), report);
    clips.append(element("summary", "", "Subtitle cues and placement"), clipsField);
    shell.append(clips);
  } else if (command.type === "replace_timeline") {
    addAdvanced("complete timeline", command.timeline, (value) => { command.timeline = value; });
  } else if (command.type === "compound") {
    const commands = element("details", "vme-guided-advanced");
    commands.open = true;
    commands.append(
      element("summary", "", "Ordered atomic commands"),
      guidedJson("Compound command array wrapper", { commands: command.commands }, (value) => update(() => {
        command.commands = Array.isArray(value.commands) ? value.commands : [];
      }), report)
    );
    shell.append(commands);
  }
  shell.prepend(grid);
  shell.append(localError);
  return shell;
}

function unavailableRenderState(reason) {
  return Object.freeze({ available: false, capabilities: null, reason });
}

function isKnownRenderBrokerError(error) {
  return error?.status === 503 && error?.code === "capability.unavailable" &&
    error?.message === VME_RENDER_BROKER_UNAVAILABLE_REASON;
}

export async function readOptionalRenderCapabilities(apiClient, client, signal = null) {
  const catalog = await apiClient.discover({ includeUnavailable: true, signal });
  const capability = catalog.capabilities.find(
    (item) => item.capability_id === VME_RENDER_CAPABILITY_ID
  );
  if (!capability || capability.authorized !== true || !capability.status) {
    throw new Error("The vme.render capability discovery entry is unavailable or invalid.");
  }
  const status = capability.status;
  if (!status.accepts_requests) {
    if (
      status.availability === "degraded" && status.lifecycle_state === "blocked" &&
      VME_RENDER_KNOWN_OUTAGES.has(status.reason)
    ) {
      return unavailableRenderState(status.reason);
    }
    throw new Error(status.reason || "The vme.render capability does not accept requests.");
  }
  try {
    return Object.freeze({
      available: true,
      capabilities: await client.renderCapabilities({ signal }),
      reason: null
    });
  } catch (error) {
    if (isKnownRenderBrokerError(error)) {
      return unavailableRenderState(error.message);
    }
    throw error;
  }
}

function createSharedState() {
  let pendingSubtitleRequest = null;
  let subtitleRecoveryError = null;
  let pendingMediaUpload = null;
  let mediaUploadRecoveryError = null;
  try {
    pendingSubtitleRequest = readSavedSubtitleTranscription(globalThis.localStorage);
  } catch (_error) {
    subtitleRecoveryError = "The unfinished subtitle request could not be recovered. Check Activity before editing settings for a new request.";
  }
  try {
    pendingMediaUpload = readSavedMediaUpload(globalThis.localStorage);
  } catch (_error) {
    mediaUploadRecoveryError = "The saved media upload could not be recovered. Clear its saved record before starting another upload.";
  }
  return {
    selector: loadInitialSelector(pendingSubtitleRequest?.project),
    // Focus editor survives an in-place re-mount (same task) but not navigation away.
    focusEditor: false,
    focusReentry: false,
    projectList: null,
    projectCapabilities: null,
    timelineCapabilities: null,
    renderCapabilities: null,
    renderAvailability: null,
    loaded: null,
    selectedMediaId: null,
    selectedClipId: null,
    timelineCommandText: "",
    timelinePreview: null,
    timelinePreviewSignature: null,
    timelineEvents: null,
    timelineGeneration: null,
    renderAnalysis: null,
    renderPreflight: null,
    renderSignature: null,
    renderOperationId: null,
    renderOperation: null,
    renderedOperation: null,
    previewMode: "live",
    renderGeneration: null,
    latestResult: null,
    playheadSeconds: 0,
    timelineZoom: 1,
    layerPanel: null,
    // Undo/redo per project, anchored to the exact revision each edit produced.
    editHistories: new Map(),
    // The last committed timeline edit whose view reload may still be pending.
    pendingCommit: null,
    // Real source lengths learned from native preview metadata, by media_id.
    mediaDurations: new Map(),
    // Project media multi-selection (donor media library), by media_id.
    selectedMediaIds: new Set(),
    // Copied effect stack (donor effect clipboard), shared by clips and layers.
    effectClipboard: null,
    // Donor timeline edit mode for drag moves: overwrite | insert | free.
    editMode: DEFAULT_EDIT_MODE,
    // Extra timeline clip selection (Ctrl/Shift-click); empty means just selectedClipId.
    selectedClipIds: new Set(),
    // Audio waveform peaks by artifact_id: { status, peaks, duration }.
    waveforms: new Map(),
    ingressFile: null,
    mediaUpload: pendingMediaUpload,
    mediaUploadRecoveryError,
    uploadCapabilities: null,
    subtitleText: "",
    subtitleArtifactId: "",
    speechAudioArtifactId: "",
    speechCaptionsArtifactId: "",
    speechTimingArtifactId: "",
    speechStartSeconds: 0,
    speechDurationSeconds: 3,
    speechAudioTrack: 1,
    speechPlacementOpen: false,
    timelineSpeechByProject: new Map(),
    subtitleSrtOpen: false,
    subtitlePlacementOpen: false,
    subtitleTrack: pendingSubtitleRequest?.track ?? 2,
    subtitleOffsetSeconds: pendingSubtitleRequest?.start_offset_seconds ?? 0,
    subtitleReplace: pendingSubtitleRequest?.replace_existing ?? false,
    subtitleTranscription: {
      inputArtifactId: pendingSubtitleRequest?.input_artifact_id ?? "",
      whisperSize: pendingSubtitleRequest?.whisper_size ?? "base",
      language: pendingSubtitleRequest?.language ?? "", task: pendingSubtitleRequest?.task ?? "transcribe",
      pending: pendingSubtitleRequest, recoveryError: subtitleRecoveryError,
      open: pendingSubtitleRequest !== null || subtitleRecoveryError !== null,
      lastResult: null
    },
    productionTitle: "Untitled production",
    productionProjectName: "",
    productionShots: [],
    productionPreview: null,
    productionSignature: null
  };
}

function createAllProjectsRenderer(deps, shared) {
  return function renderAllProjects() {
    const lifecycle = createLifecycle(deps.reportError);
    const local = { status: "loading", error: null, busy: false, createName: "", deleteKey: null, deleteConfirmation: "" };
    let rid = 0;
    const rst = () => { rid += 1; local.busy = false; };

    function run(context, operation, onSuccess = null) {
      if (local.busy) return;
      const id = ++rid;
      local.busy = true;
      local.error = null;
      draw();
      lifecycle.run(context, operation, (value) => {
        if (id !== rid) return;
        local.busy = false;
        shared.latestResult = value;
        onSuccess?.(value);
        draw();
      }, (error) => {
        if (id !== rid) return;
        local.busy = false;
        local.error = error;
        draw();
      });
    }

    function load() {
      local.status = "loading";
      local.error = null;
      draw();
      lifecycle.run("VME project directory", (signal) => Promise.all([
        deps.client.projectCapabilities({ signal }),
        deps.client.listProjects({ signal })
      ]), ([capabilities, directory]) => {
        shared.projectCapabilities = capabilities;
        shared.projectList = directory;
        local.status = "ready";
        draw();
      }, (error) => {
        local.status = "error";
        local.error = error;
        draw();
      });
    }

    function createProject() {
      const name = local.createName.trim();
      if (!name) {
        local.error = new Error("Enter a project name.");
        draw();
        return;
      }
      const selector = { kind: "named", name };
      run("VME project create", (signal) => deps.client.projectAction({
        action: "create",
        project: selector,
        command_id: deps.makeIdentity("vme-project-create"),
        idempotency_key: deps.makeIdentity("vme-project-idempotency")
      }, { signal }), () => {
        shared.selector = selector;
        local.createName = "";
        deps.notify(`Project ${name} created.`);
        load();
      });
    }

    function deleteProject(row) {
      const selector = { kind: "named", name: row.name };
      const unreadable = row.state === "unavailable";
      if (local.deleteConfirmation !== row.name) {
        local.error = new Error(`Type ${row.name} exactly before deletion.`);
        draw();
        return;
      }
      run(unreadable ? "VME project quarantine" : "VME project deletion", (signal) => deps.client.projectAction({
        action: unreadable ? "quarantine" : "delete",
        project: selector,
        ...(unreadable ? { expected_change_token: row.change_token } : { expected_revision: row.revision }),
        confirm: true,
        command_id: deps.makeIdentity("vme-project-delete"),
        idempotency_key: deps.makeIdentity("vme-project-delete-idempotency")
      }, { signal }), () => {
        local.deleteKey = null;
        local.deleteConfirmation = "";
        if (selectorKey(shared.selector) === selectorKey(selector)) shared.selector = { kind: "current" };
        deps.notify(unreadable ? `Project ${row.name} removed from the list. Its files are preserved in quarantine.` : `Project ${row.name} deleted.`);
        load();
      });
    }

    function draw() {
      if (!lifecycle.isActive()) return;
      const panel = deps.panel();
      panel.replaceChildren();
      const stack = element("div", "project-workspace-stack");
      if (local.status === "loading") {
        stack.append(element("section", "panel project-loading", "Reading the project directory…"));
        panel.append(stack);
        return;
      }
      if (local.status === "error") {
        const error = element("section", "panel project-error");
        error.append(element("p", "inline-error", local.error?.message || "Projects are unavailable."));
        const retry = button("Try again", "button primary");
        retry.addEventListener("click", load);
        error.append(retry);
        stack.append(error);
        panel.append(stack);
        return;
      }

      const create = element("section", "panel project-create-panel");
      const createField = field("Project name");
      const name = input();
      name.maxLength = 96;
      name.placeholder = "Documentary cut";
      name.value = local.createName;
      name.disabled = local.busy;
      name.addEventListener("input", () => { local.createName = name.value; });
      createField.append(name);
      const createAction = button(local.busy ? "Working…" : "Create project", "button primary");
      createAction.disabled = local.busy;
      createAction.addEventListener("click", createProject);
      create.append(createField, createAction);
      if (local.error) create.append(element("p", "inline-error", local.error.message || String(local.error)));
      stack.append(create);
      if (shared.projectCapabilities?.actions?.includes("import_donor")) {
        shared.donorImport ??= {open:false,name:"",sourceText:"",fileName:"",review:null,pending:null};
        const draft=shared.donorImport;
        stack.append(createDonorProjectImport({state:draft,busy:local.busy,
          onSelect:file=>run("Read project file",async()=>{
            if(file.size>4*1024*1024)throw new RangeError("Choose a project JSON file smaller than 4 MiB.");
            return file.text();
          },s=>{
            draft.sourceText=s;draft.fileName=file.name;draft.open=true;draft.review=null;draft.pending=null;
            draft.name=file.name.replace(/\.json$/iu,"").replace(/[^A-Za-z0-9._ -]/gu,"_").replace(/^[^A-Za-z0-9]+/u,"").slice(0,90)||"Imported project";
            shared.latestResult={selected_file:file.name};
          }),
          onReview:()=>run("Review project import",signal=>deps.client.inspectDonorProject(draft.sourceText,{signal}),value=>{draft.review=value;}),
          onImport:()=>{
            if(!draft.pending)draft.pending={action:"import_donor",project:{kind:"named",name:draft.name.trim()},source_text:draft.sourceText,
              expected_source_sha256:draft.review.source_sha256,command_id:deps.makeIdentity("vme-donor-import"),idempotency_key:deps.makeIdentity("vme-donor-idempotency")};
            run("Import project",signal=>deps.client.projectAction(draft.pending,{signal}),receipt=>{
              shared.selector=receipt.project;shared.loaded=null;shared.donorImport=null;deps.navigate("projects","video");
            });
          },
          onEdit:()=>{draft.pending=null;draft.review=null;draw();}
        }));
      }

      const count = shared.projectList.projects.length;
      stack.append(element("p", "creator-field-help", `${count} ${count === 1 ? "project" : "projects"}`));
      const grid = element("section", "project-card-grid");
      for (const row of shared.projectList.projects) {
        const unreadable = row.state === "unavailable";
        const selector = row.kind === "named" ? { kind: "named", name: row.name } : { kind: "current" };
        const key = selectorKey(selector);
        const card = element("article", `project-card${selectorKey(shared.selector) === key ? " selected" : ""}`);
        const heading = element("div", "project-card-heading");
        heading.append(element("strong", "", row.kind === "current" ? "Current project" : row.name));
        heading.append(element("span", `status-chip${unreadable || row.recovery?.recovered ? " warning" : " ready"}`, unreadable ? "Unreadable" : row.recovery?.recovered ? "Recovered" : "Saved"));
        const modified = new Date(row.modified);
        card.append(
          heading,
          element("small", "", unreadable ? "The project and its backups could not be opened." : `Updated ${Number.isNaN(modified.getTime()) ? row.modified : modified.toLocaleString()}`)
        );
        const details = element("details", "project-card-details");
        details.append(element("summary", "", "Details"),
          element("small", "", `Revision ${row.revision}`),
          element("code", "project-card-token", row.change_token || "No safe removal identity is available."),
          element("small", "", unreadable ? "Saved files have been retained." : artifactSizeLabel(row.size)));
        if (row.recovery?.recovered) details.append(element("p", "creator-field-help", `Recovered from ${row.recovery.source}.`));
        const actions = element("div", "creator-actions");
        const open = button("Open editor", "button primary");
        open.disabled = local.busy || unreadable;
        open.addEventListener("click", () => {
          shared.selector = selector;
          shared.loaded = null;
          deps.navigate("projects", "video");
        });
        actions.append(open);
        if (row.kind === "named") {
          const remove = button(local.deleteKey === key ? "Cancel" : unreadable ? "Remove from list…" : "Delete…", "button danger");
          remove.disabled = local.busy || (unreadable && !row.change_token);
          remove.addEventListener("click", () => {
            local.deleteKey = local.deleteKey === key ? null : key;
            local.deleteConfirmation = "";
            local.error = null;
            draw();
          });
          actions.append(remove);
        }
        card.append(actions, details);
        if (local.deleteKey === key) {
          const confirmation = field(`Type “${row.name}” to ${unreadable ? "remove" : "delete"}`, unreadable
            ? "Move this unreadable project to quarantine. Its files and media are preserved; restoring it requires repair."
            : "Deletion removes the named project document; its immutable media artifacts remain governed separately.");
          const confirmInput = input();
          confirmInput.value = local.deleteConfirmation;
          confirmInput.addEventListener("input", () => { local.deleteConfirmation = confirmInput.value; });
          confirmation.append(confirmInput);
          const confirm = button(unreadable ? "Move to quarantine" : "Delete named project", "button danger");
          confirm.disabled = local.busy;
          confirm.addEventListener("click", () => deleteProject(row));
          card.append(confirmation, confirm);
        }
        grid.append(card);
      }
      stack.append(grid);
      panel.append(stack);
    }

    load();
    return {
      dispose: () => { rst(); lifecycle.dispose(); },
      suspend: () => { rst(); lifecycle.suspend(); },
      resume: () => { rst(); lifecycle.resume(); load(); },
      onProductState: null
    };
  };
}

function previewMedia(deps, item, { onMedia = null } = {}) {
  const surface = element("div", "vme-preview-surface");
  if (!item) {
    surface.append(element("p", "creator-empty-copy", "Select media or a clip to preview its source."));
    return surface;
  }
  const source = deps.artifactClient.nativeContentPath(item.artifact_id);
  const family = item.media_type.split("/", 1)[0];
  let media;
  if (family === "image") {
    media = element("img", "vme-preview-media");
    media.loading = "lazy";
    media.alt = item.display_name || item.media_id;
  } else if (family === "audio") {
    media = element("audio", "vme-preview-media");
    media.controls = true;
    media.preload = "metadata";
    surface.classList.add("vme-preview-audio");
  } else if (family === "video") {
    media = element("video", "vme-preview-media");
    media.controls = true;
    media.preload = "metadata";
  }
  if (media) {
    media.src = source;
    if (typeof onMedia === "function") onMedia(media);
    surface.append(media);
  } else {
    surface.append(element("p", "creator-empty-copy", `${item.media_type} has no native editor preview.`));
  }
  return surface;
}

function layerSettingsPanel(track, { busy, onLayerSetting, effects = [] }) {
  const mix = layerMix(track);
  const panel = element("section", "vme-layer-settings");
  panel.setAttribute("aria-label", `${layerDisplayName(track)} settings`);
  const row = (labelText, input, help = "") => {
    const wrapper = element("label", "vme-layer-setting");
    wrapper.append(element("span", "", labelText), input);
    if (help) wrapper.append(element("small", "", help));
    panel.append(wrapper);
    return input;
  };
  const commit = (patch, label) => onLayerSetting(track.track, patch, label);
  const nameInput = element("input");
  nameInput.type = "text";
  nameInput.maxLength = 120;
  nameInput.value = track.name ?? "";
  nameInput.disabled = busy;
  nameInput.addEventListener("change", () => commit({ name: nameInput.value.trim() || null }, "Rename layer"));
  row("Name", nameInput);
  const slider = (min, max, step, value, format, apply, label) => {
    const input = element("input");
    input.type = "range";
    Object.assign(input, { min: String(min), max: String(max), step: String(step), value: String(value) });
    input.disabled = busy;
    const readout = element("output", "", format(value));
    input.addEventListener("input", () => { readout.textContent = format(Number(input.value)); });
    input.addEventListener("change", () => commit(apply(Number(input.value)), label));
    const wrap = element("span", "vme-layer-slider");
    wrap.append(input, readout);
    return wrap;
  };
  if (track.type !== "text") {
    row(track.type === "audio" ? "Volume" : "Embedded audio volume",
      slider(0, 200, 1, Math.round(mix.volume * 100), (value) => formatVolume(value / 100),
        (value) => ({ volume: value / 100 }), "Layer volume"));
  }
  if (track.type !== "audio") {
    row("Opacity", slider(0, 100, 1, Math.round(mix.opacity * 100), (value) => `${value}%`,
      (value) => ({ opacity: value / 100 }), "Layer opacity"));
  }
  if (track.type === "video") {
    const blend = element("select");
    for (const mode of LAYER_BLEND_MODES) {
      const option = element("option", "", readable(mode));
      option.value = mode;
      option.selected = mode === mix.blendMode;
      blend.append(option);
    }
    blend.disabled = busy;
    blend.addEventListener("change", () => commit({ blend_mode: blend.value }, "Layer blend"));
    row("Blend", blend, "Applies to every clip on this layer.");
  }
  if (track.type !== "text") {
    const normalize = element("input");
    normalize.type = "checkbox";
    normalize.checked = mix.normalize;
    normalize.disabled = busy;
    normalize.addEventListener("change", () => commit({ normalize: normalize.checked }, "Layer loudness"));
    row("Normalize loudness", normalize);
    row("Target loudness", slider(-24, -8, 1, mix.normalizeTarget, (value) => `${value} LUFS`,
      (value) => ({ normalize_target: value }), "Layer loudness target"));
    const quality = element("select");
    for (const value of LAYER_QUALITIES) {
      const option = element("option", "", readable(value));
      option.value = value;
      option.selected = value === mix.quality;
      quality.append(option);
    }
    quality.disabled = busy;
    quality.addEventListener("change", () => commit({ quality: quality.value }, "Layer audio character"));
    row("Audio character", quality, "Voice trims rumble and hiss; music adds a limiter.");
  }
  if (effects.length) {
    const stack = element("div", "vme-layer-effects");
    stack.append(element("strong", "", "Layer effects"),
      element("small", "", "Applied to every clip on this layer, before each clip's own effects."), ...effects);
    panel.append(stack);
  }
  const close = button("Done", "button secondary");
  close.disabled = busy;
  close.addEventListener("click", () => onLayerSetting(track.track, null, "close"));
  panel.append(close);
  return panel;
}

function timelineView(project, {
  selectedClipId,
  selectedClipIds = new Set(),
  playheadSeconds = 0,
  zoom = 1,
  onSelect,
  onSeek,
  onMove,
  onTrim,
  waveformFor = () => null,
  busy = false,
  layerPanel = null,
  onLayer = () => {},
  onLayerSetting = () => {},
  layerEffects = () => [],
  onMediaDrop = null
}) {
  const timeline = element("section", "vme-timeline");
  const clips = project.timeline.clips.slice(0, MAX_VISIBLE_TIMELINE_CLIPS);
  const maximumEnd = timelineExtent(project);
  const selectedZoom = Math.min(TIMELINE_ZOOM_MAX, Math.max(TIMELINE_ZOOM_MIN, Number(zoom) || 1));
  const content = element("div", "vme-timeline-content");
  content.style.width = `${selectedZoom * 100}%`;
  const layers = orderedLayers(project);
  for (const track of layers) {
    const mix = layerMix(track);
    const state = layerAudibility(project, track);
    const row = element("div", `vme-track-row ${track.type}${mix.collapsed ? " collapsed" : ""}${mix.locked ? " locked" : ""}${state.hidden ? " hidden-by-solo" : ""}${state.silenced && track.type === "audio" ? " silenced" : ""}`);
    const label = element("header", "vme-track-label");
    const name = element("div", "vme-layer-name");
    name.append(element("strong", "", layerDisplayName(track)),
      element("small", "", `${readable(track.type)} · ${layerClipCount(project, track.track)} clip${layerClipCount(project, track.track) === 1 ? "" : "s"}`));
    const controls = element("div", "vme-layer-controls");
    controls.setAttribute("role", "group");
    controls.setAttribute("aria-label", `${layerDisplayName(track)} layer controls`);
    const control = (text, title, action, { pressed = null, disabled = false, danger = false } = {}) => {
      const item = button(text, `vme-layer-button${danger ? " danger" : ""}`);
      item.title = title;
      item.setAttribute("aria-label", title);
      if (pressed !== null) item.setAttribute("aria-pressed", String(pressed));
      item.disabled = busy || disabled;
      item.addEventListener("click", (event) => { event.stopPropagation(); action(); });
      controls.append(item);
    };
    control(mix.collapsed ? "▸" : "▾", mix.collapsed ? "Expand layer" : "Collapse layer",
      () => onLayer("collapsed", track), { pressed: mix.collapsed });
    control(mix.locked ? "Locked" : "Lock", mix.locked ? "Unlock layer" : "Lock layer",
      () => onLayer("locked", track), { pressed: mix.locked });
    if (track.type !== "text") {
      control("M", mix.muted ? "Unmute layer" : (track.type === "audio" ? "Mute layer" : "Mute embedded audio"),
        () => onLayer("muted", track), { pressed: mix.muted });
      control("S", mix.solo ? "Unsolo layer" : "Solo layer", () => onLayer("solo", track), { pressed: mix.solo });
    }
    control(track.type === "audio" ? formatVolume(mix.volume).replace(" dB", "") : `${Math.round(mix.opacity * 100)}%`,
      "Layer settings", () => onLayer("settings", track), { pressed: layerPanel === track.track });
    control("↑", "Move layer up", () => onLayer("up", track),
      { disabled: !layerMoveCommand(project, track.track, -1) });
    control("↓", "Move layer down", () => onLayer("down", track),
      { disabled: !layerMoveCommand(project, track.track, 1) });
    if (track.type !== "text") control("Dup", "Duplicate layer and its clips", () => onLayer("duplicate", track));
    control("Del", "Delete layer and its clips", () => onLayer("delete", track),
      { disabled: !canDeleteLayer(project, track.track), danger: true });
    label.append(name, controls);
    const rail = element("div", "vme-track-rail");
    rail.dataset.track = String(track.track);
    rail.setAttribute("aria-label", `${track.name || readable(track.type)} track ${track.track}`);
    rail.addEventListener("click", (event) => {
      if (event.target.closest?.(".vme-timeline-clip")) return;
      const bounds = rail.getBoundingClientRect();
      if (!(bounds.width > 0)) return;
      onSeek(clampTimelinePosition(((event.clientX - bounds.left) / bounds.width) * maximumEnd, maximumEnd));
    });
    rail.addEventListener("dragover", (event) => {
      if (!busy && !mix.locked && event.dataTransfer?.types?.includes("application/x-agent-rocko-vme-clip")) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
      } else if (onMediaDrop && !busy && !mix.locked && event.dataTransfer?.types?.includes(MEDIA_DRAG_TYPE)) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
      }
    });
    rail.addEventListener("drop", (event) => {
      const mediaPayload = event.dataTransfer?.getData(MEDIA_DRAG_TYPE) || "";
      if (mediaPayload) {
        const bounds = rail.getBoundingClientRect();
        if (!onMediaDrop || busy || mix.locked || !(bounds.width > 0)) return;
        event.preventDefault();
        let mediaIds;
        try { mediaIds = JSON.parse(mediaPayload); } catch { return; }
        if (!Array.isArray(mediaIds)) return;
        onMediaDrop(mediaIds.filter((id) => typeof id === "string"), track.track,
          clampTimelinePosition(((event.clientX - bounds.left) / bounds.width) * maximumEnd, maximumEnd));
        return;
      }
      const clipId = event.dataTransfer?.getData("application/x-agent-rocko-vme-clip") || "";
      const clip = clips.find((item) => item.id === clipId);
      const bounds = rail.getBoundingClientRect();
      // Locked layers accept no drops and their clips cannot leave.
      if (busy || !clip || !(bounds.width > 0) || mix.locked || isClipLocked(project, clip)) return;
      event.preventDefault();
      const raw = clampTimelinePosition(((event.clientX - bounds.left) / bounds.width) * maximumEnd, maximumEnd);
      // Snap either edge to neighbours or the playhead; Alt places freely.
      const start = event.altKey ? raw : snapMoveStart(
        raw, clipTiming(clip).duration, snapCandidates(project.timeline.clips.filter((item) =>
          !selectedClipIds.has(clip.id) || !selectedClipIds.has(item.id)), clip.id, playheadSeconds),
        (SNAP_PIXELS / bounds.width) * maximumEnd
      );
      onMove(clipMoveCommand(clip, start, track.track));
    });
    const playhead = element("span", "vme-timeline-playhead");
    playhead.style.left = `${(clampTimelinePosition(playheadSeconds, maximumEnd) / maximumEnd) * 100}%`;
    playhead.setAttribute("aria-hidden", "true");
    rail.append(playhead);
    clips.filter((clip) => clip.track === track.track).forEach((clip) => {
      const start = clip.timeline_start ?? clip.start_at ?? 0;
      const duration = clip.duration ?? Math.max(.05, (clip.out_time ?? 0) - (clip.in_time ?? clip.start ?? 0));
      const item = button("", `vme-timeline-clip ${clip.type}${clip.id === selectedClipId || selectedClipIds.has(clip.id) ? " selected" : ""}`);
      item.style.left = `${Math.min(99, (start / maximumEnd) * 100)}%`;
      item.style.width = `${Math.max(2.5, Math.min(100 - (start / maximumEnd) * 100, (duration / maximumEnd) * 100))}%`;
      item.title = `${clip.id} · ${start.toFixed(2)}s · ${duration.toFixed(2)}s${mix.locked ? " · layer locked" : ""}`;
      item.draggable = !busy && !mix.locked;
      item.setAttribute("aria-label", `${clip.text || clip.id}, starts ${start.toFixed(2)} seconds, duration ${duration.toFixed(2)} seconds`);
      const waveform = clip.type === "audio" ? clipWaveform(clip, waveformFor(clip)) : null;
      if (waveform) item.append(waveform);
      item.append(element("strong", "", clip.text || clip.id), element("small", "", `${start.toFixed(2)}s`));
      item.addEventListener("click", (event) => onSelect(clip.id, event));
      item.addEventListener("dragstart", (event) => {
        if (event.target?.closest?.(".vme-trim-handle")) { event.preventDefault(); return; }
        event.dataTransfer?.setData("application/x-agent-rocko-vme-clip", clip.id);
        if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
      });
      // Edge trim handles: drag one boundary; neighbours are never rippled.
      for (const edge of mix.locked ? [] : ["start", "end"]) {
        const handle = element("span", `vme-trim-handle ${edge}`);
        handle.setAttribute("role", "separator");
        handle.setAttribute("aria-label", `Trim ${edge === "start" ? "start" : "end"} of ${clip.text || clip.id}`);
        handle.title = edge === "start" ? "Drag to trim start" : "Drag to trim end";
        handle.addEventListener("click", (event) => event.stopPropagation());
        handle.addEventListener("pointerdown", (event) => {
          if (busy || event.button !== 0) return;
          event.preventDefault();
          event.stopPropagation();
          const bounds = rail.getBoundingClientRect();
          if (!(bounds.width > 0)) return;
          const origin = { left: item.style.left, width: item.style.width };
          const position = (clientX) => clampTimelinePosition(
            ((clientX - bounds.left) / bounds.width) * maximumEnd, 86_400
          );
          const preview = (clientX) => {
            const time = Math.min(maximumEnd, position(clientX));
            const edgePercent = (time / maximumEnd) * 100;
            const leftPercent = parseFloat(origin.left) || 0;
            const rightPercent = leftPercent + (parseFloat(origin.width) || 0);
            if (edge === "start") {
              const next = Math.min(edgePercent, rightPercent - 0.5);
              item.style.left = `${next}%`;
              item.style.width = `${rightPercent - next}%`;
            } else {
              item.style.width = `${Math.max(0.5, edgePercent - leftPercent)}%`;
            }
          };
          const move = (moveEvent) => preview(moveEvent.clientX);
          const finish = (upEvent) => {
            handle.removeEventListener("pointermove", move);
            handle.removeEventListener("pointerup", finish);
            handle.removeEventListener("pointercancel", cancel);
            handle.releasePointerCapture?.(upEvent.pointerId);
            item.classList.remove("trimming");
            const time = position(upEvent.clientX);
            onTrim(clip, edge, upEvent.altKey ? time : snapTime(
              time, snapCandidates(project.timeline.clips, clip.id, playheadSeconds),
              (SNAP_PIXELS / bounds.width) * maximumEnd
            ));
          };
          const cancel = (cancelEvent) => {
            handle.removeEventListener("pointermove", move);
            handle.removeEventListener("pointerup", finish);
            handle.removeEventListener("pointercancel", cancel);
            handle.releasePointerCapture?.(cancelEvent.pointerId);
            item.classList.remove("trimming");
            item.style.left = origin.left;
            item.style.width = origin.width;
          };
          handle.setPointerCapture?.(event.pointerId);
          item.classList.add("trimming");
          handle.addEventListener("pointermove", move);
          handle.addEventListener("pointerup", finish);
          handle.addEventListener("pointercancel", cancel);
        });
        item.append(handle);
      }
      rail.append(item);
    });
    row.append(label, rail);
    content.append(row);
    if (layerPanel === track.track) content.append(layerSettingsPanel(track, { busy, onLayerSetting, effects: layerEffects(track) }));
  }
  timeline.append(content);
  if (project.timeline.clips.length > clips.length) {
    timeline.append(element("p", "inline-notice", `Showing the first ${clips.length} of ${project.timeline.clips.length} clips. The project document remains complete.`));
  }
  return timeline;
}

// One read at a time, independent of the editor's mutation controller.
// Cursor truth advances only after the same view accepts the observation.
export function createProjectRevisionWatch({client, getLoaded, canApply, apply,
  onError = () => {}, visible = () => !globalThis.document?.hidden,
  schedule = (fn, ms) => setTimeout(fn, ms), unschedule = clearTimeout}) {
  let active = false, epoch = 0, timer = null, controller = null;
  let key = null, cursor = 0, generation = null;
  const anchor = loaded => JSON.stringify([selectorKey(loaded.selector), loaded.revision, loaded.change_token]);
  const later = (version, delay) => {
    if (active && epoch === version) timer = schedule(() => poll(version), delay);
  };
  async function poll(version) {
    timer = null;
    if (!active || epoch !== version) return;
    if (!visible() || !canApply() || !getLoaded()) { later(version, 3000); return; }
    const base = getLoaded(), baseAnchor = anchor(base), projectKey = selectorKey(base.selector);
    if (projectKey !== key) { key = projectKey; cursor = 0; generation = null; }
    const request = new AbortController(); controller = request;
    const current = () => active && epoch === version && !request.signal.aborted &&
      canApply() && getLoaded() && anchor(getLoaded()) === baseAnchor;
    let delay = 3000;
    try {
      const {event_page: page} = await client.timelineEvents(base.selector,
        {afterCursor: cursor, limit: 200, generation, signal: request.signal});
      if (!current()) return;
      const changed = page.replacement_snapshot !== null || page.events.some(event =>
        base.selector.kind === "current" || event.project_revision > base.revision ||
        event.event_type === "vme.project.quarantined");
      if (changed) {
        const loaded = await client.loadProject(base.selector, {signal: request.signal});
        if (!current()) return;
        if (selectorKey(loaded.selector) !== projectKey) throw new Error("Live project identity changed.");
        if (anchor(loaded) !== baseAnchor) apply(loaded);
      }
      cursor = page.next_cursor; generation = page.generation;
      if (page.has_more) delay = 0;
      onError(null);
    } catch (error) {
      if (current() && error?.name !== "AbortError") {
        onError(error); delay = 15000;
      }
    } finally {
      if (controller === request) controller = null;
      later(version, delay);
    }
  }
  function stop() { active = false; epoch += 1; if (timer !== null) unschedule(timer); timer = null; controller?.abort(); controller = null; }
  return {
    start() { if (active) return; active = true; epoch += 1; later(epoch, 0); },
    stop
  };
}

function createVideoEditorRenderer(deps, shared) {
  return function renderVideoEditor() {
    const lifecycle = createLifecycle(deps.reportError);
    const libraryLifecycle = createLifecycle(deps.reportError);
    let requestedLibraryArtifact=null;
    const local = {
      status: "loading",
      error: null,
      busy: false,
      libraryManifest:null,libraryError:null,dismissedLibraryArtifactId:null,libraryReviewedId:null,pendingTimelineCommand:null,
      uploadProgress: null,
      encoderCheck: false,
      addMenuOpen: false,
      addMenuElement: null,
      openHelp: new Set(),
      focusToggle: null,
      speechBatchPanel: null,
      jsonText: "",
      jsonStudio: null,
      jsonPanel: null,
      transcriptionAttempt: null,
      jsonConfirm: false,
      inspector: "clip",
      flashProject: null,
      curveDrafts: new Map(),
      curvePanel: null,
      mediaSort: "project", mediaPage: 0, mediaOrder: [],
      transformDrafts: new Map(),
      transformPanel: null,
      fadeDrafts: new Map(),
      fadePanel: null,
      textureDrafts: new Map(),
      texturePanel: null,
      flashDrafts: new Map(),
      flashPanel: null,
      keyColorDrafts: new Map(),
      layerEffectDrafts: new Map(),
      layerEffectPanels: [],
      keyColorPanel: null,
      animationDrafts: new Map(),
      animationPanel: null,
      beatDrafts: new Map(),
      beatPanel: null,
      trackBeatState: {},
      trackBeatPanel: null,
      backgroundBeatState: {},
      backgroundBeatPanel: null,
      beatToolsState: {},
      backgroundState: {},
      backgroundPanel: null,
      previewMedia: null,
      livePreview: null,
      previewKind: "source",
      previewStale: false,
      expertCommandOpen: false,
      expertCommandPanel: null,
      renderLookupId: shared.renderOperationId ?? "",
      syncError: null
    };

    function readLibraryItem(artifactId) {
      if(requestedLibraryArtifact===artifactId || typeof deps.artifactClient.readDetail!=="function")return;
      requestedLibraryArtifact=artifactId;local.libraryError=null;
      libraryLifecycle.run("Read selected library media",signal=>deps.artifactClient.readDetail(artifactId,{signal}),detail=>{
        if(deps.selectedArtifactId?.()!==artifactId)return;
        local.libraryManifest=detail.manifest;draw();
      },error=>{local.libraryError=error;draw();});
    }

    let rid = 0, eid = 0;
    const rst = () => { rid += 1; eid += 1; local.busy = false; local.encoderCheck = false; };
    function run(context, operation, onSuccess = null) {
      if (local.busy) return;
      const id = ++rid;
      revisionWatch.stop();
      local.busy = true;
      local.error = null;
      draw();
      lifecycle.run(context, operation, (value) => {
        if (id !== rid) return;
        local.busy = false;
        shared.latestResult = value;
        if (value.operation?.action === "render") {
          shared.renderOperation = value.operation;
          shared.renderGeneration = value.operation.generation ?? null;
          if (value.operation.state === "completed") shared.renderedOperation = value.operation;
        }
        onSuccess?.(value);
        draw();
        revisionWatch.start();
      }, (error) => {
        if (id !== rid) return;
        local.busy = false;
        local.error = error;
        draw();
        revisionWatch.start();
      });
    }

    function syncJsonDraft(loaded) {
      const key = selectorKey(loaded.selector);
      if (!local.jsonStudio?.dirty || local.jsonStudio.key !== key) {
        local.jsonStudio = {key,text:JSON.stringify(loaded.project,null,2),dirty:false};
      }
      local.jsonText = local.jsonStudio.text;
    }

    function refreshProject(signal = null) {
      const operation = (selectedSignal) => deps.client.loadProject(shared.selector, { signal: selectedSignal });
      if (signal) return operation(signal).then((loaded) => {
        shared.loaded = loaded;
        syncJsonDraft(loaded);
        if (!shared.timelineCommandText) shared.timelineCommandText = JSON.stringify(defaultTimelineCommand(loaded.project), null, 2);
        return loaded;
      });
      run("VME project refresh", operation, (loaded) => {
        shared.loaded = loaded;
        syncJsonDraft(loaded);
        shared.timelinePreview = null;
        shared.timelinePreviewSignature = null;
      });
      return null;
    }

    function load() {
      revisionWatch.stop();
      rst();
      local.status = "loading";
      local.error = null;
      draw();
      lifecycle.run("VME editor load", async (signal) => {
        const [core, renderAvailability] = await Promise.all([
          Promise.all([
            deps.client.loadProject(shared.selector, { signal }),
            deps.client.projectCapabilities({ signal }),
            deps.client.timelineCapabilities({ signal }),
            deps.client.renderContract({ signal })
          ]),
          readOptionalRenderCapabilities(deps.apiClient, deps.client, signal)
        ]);
        return { core, renderAvailability };
      }, ({ core, renderAvailability }) => {
        const [loaded, projectCapabilities, timelineCapabilities, renderContract] = core;
        shared.previewRenderContract = renderContract;
        shared.loaded = loaded;
        shared.projectCapabilities = projectCapabilities;
        shared.timelineCapabilities = timelineCapabilities;
        shared.renderCapabilities = renderAvailability.capabilities;
        shared.renderAvailability = renderAvailability;
        if (!renderAvailability.available) {
          shared.renderAnalysis = null;
          shared.renderPreflight = null;
          shared.renderSignature = null;
        }
        shared.selectedMediaId = loaded.project.media_bin.some((item) => item.media_id === shared.selectedMediaId)
          ? shared.selectedMediaId
          : loaded.project.media_bin[0]?.media_id ?? null;
        shared.selectedMediaIds = new Set(loaded.project.media_bin
          .filter((item) => shared.selectedMediaIds.has(item.media_id)).map((item) => item.media_id));
        shared.selectedClipId = loaded.project.timeline.clips.some((item) => item.id === shared.selectedClipId)
          ? shared.selectedClipId
          : loaded.project.timeline.clips[0]?.id ?? null;
        shared.selectedClipIds = new Set(loaded.project.timeline.clips
          .filter((item) => shared.selectedClipIds.has(item.id)).map((item) => item.id));
        syncJsonDraft(loaded);
        if (!shared.timelineCommandText) shared.timelineCommandText = JSON.stringify(defaultTimelineCommand(loaded.project), null, 2);
        local.status = "ready";
        draw();
        revisionWatch.start();
      }, (error) => {
        local.status = "error";
        local.error = error;
        draw();
      });
    }

    function parsedCommand() {
      const command = JSON.parse(shared.timelineCommandText);
      if (!command || typeof command !== "object" || Array.isArray(command)) throw new TypeError("Timeline command must be one JSON object.");
      return command;
    }

    function commandSignature(command) {
      return JSON.stringify({ selector: shared.loaded.selector, revision: shared.loaded.revision, token: shared.loaded.change_token, command });
    }

    function previewCommand() {
      try {
        const command = parsedCommand();
        const proof = concurrency(shared.loaded);
        const signature = commandSignature(command);
        run("VME timeline preview", (signal) => deps.client.previewTimeline({
          project: shared.loaded.selector,
          expectedRevision: proof.expectedRevision,
          expectedChangeToken: proof.expectedChangeToken,
          command,
          signal
        }), (value) => {
          shared.timelinePreview = value;
          shared.timelinePreviewSignature = signature;
        });
      } catch (error) {
        local.error = error;
        draw();
      }
    }

    function invalidateImportReview() {
      const button=deps.panel().querySelector('[data-library-import-add="1"]');if(button)button.disabled=true;
      const notice=deps.panel().querySelector('[data-library-import-notice="1"]');if(notice){notice.hidden=false;notice.textContent="The project or import settings changed. Review the import again before adding it.";}
    }

    function applyCommand() {
      try {
        const command = parsedCommand();
        const signature=commandSignature(command);
        if (signature !== shared.timelinePreviewSignature) throw new TypeError("The project or command changed. Preview it again before applying.");
        const proof = concurrency(shared.loaded);
        const pending=local.pendingTimelineCommand?.signature===signature?local.pendingTimelineCommand:{signature,options:{
          project: structuredClone(shared.loaded.selector),
          expectedRevision: proof.expectedRevision,
          expectedChangeToken: proof.expectedChangeToken,
          command,
          commandId: deps.makeIdentity("vme-timeline-command"),
          idempotencyKey: deps.makeIdentity("vme-timeline-idempotency")
        }};
        local.pendingTimelineCommand=pending;
        run("VME timeline command", (signal) => deps.client.applyTimeline({...pending.options,signal}), (receipt) => {
          if(local.pendingTimelineCommand===pending)local.pendingTimelineCommand=null;
          shared.timelineGeneration = receipt.generation;
          if (command.type === "update_clip" && command.patch?.effects) { local.flashDrafts.delete(command.clip_id); local.textureDrafts.delete(command.clip_id); }
          if (command.type === "update_track" && command.patch?.effects) { local.layerEffectDrafts.delete(`texture:${command.track}`); local.layerEffectDrafts.delete(`flash:${command.track}`); }
          if (command.type === "update_clip" && (command.patch?.intro || command.patch?.outro)) local.fadeDrafts.delete(command.clip_id);
          if (command.type === "update_clip" && ["transform", "keyframes", "volume_keyframes", "volumeKeyframes"].some(key => Object.hasOwn(command.patch ?? {}, key))) local.curveDrafts.delete(command.clip_id);
          if (command.type === "update_clip" && command.patch?.transform) local.transformDrafts.delete(command.clip_id);
          if (command.type === "update_clip" && command.patch?.effects) local.keyColorDrafts.delete(command.clip_id);
          if (command.type === "update_clip" && (command.patch?.effects || command.patch?.track_effects || command.patch?.keyframes)) local.animationDrafts.delete(command.clip_id);
          if (command.type === "update_clip" && (command.patch?.beat_sources || command.patch?.beat_reactors)) local.beatDrafts.delete(command.clip_id);
          if (command.type === "replace_timeline") { local.trackBeatState = {}; local.backgroundBeatState = {}; local.backgroundState = {}; }
          deps.notify("Timeline command applied to the canonical project revision.");
          refreshProject();
        });
      } catch (error) {
        local.error = error;
        draw();
      }
    }

    function replaceProjectDocument() {
      try {
        const document = JSON.parse(local.jsonText);
        if (!document || typeof document !== "object" || Array.isArray(document)) throw new TypeError("Project JSON must be one object.");
        const difference = canonicalProjectDifference(shared.loaded.project, document);
        if (!difference.changed) throw new TypeError("The project document has no changes.");
        if (!local.jsonConfirm) throw new TypeError("Confirm the revision-checked project replacement first.");
        run("VME project document replacement", (signal) => deps.client.projectAction({
          action: "replace",
          project: shared.loaded.selector,
          ...requestFields(shared.loaded),
          command_id: deps.makeIdentity("vme-project-replace"),
          idempotency_key: deps.makeIdentity("vme-project-replace-idempotency"),
          document
        }, { signal }), () => {
          local.jsonConfirm = false;
          if (local.jsonStudio) local.jsonStudio.dirty = false;
          try { removeProjectDraft(globalThis.localStorage, shared.loaded.selector, local.jsonText); }
          catch (error) { deps.reportError("VME recovery draft cleanup", error); }
          deps.notify("Project document replaced at the expected revision.");
          refreshProject();
        });
      } catch (error) {
        local.error = error;
        draw();
      }
    }

    function renderSignature() {
      return JSON.stringify({ selector: shared.loaded.selector, revision: shared.loaded.revision, change_token: shared.loaded.change_token });
    }

    function analyzeRender() {
      if (!shared.renderAvailability?.available) {
        local.error = new Error(
          shared.renderAvailability?.reason || "VME render planning is unavailable."
        );
        draw();
        return;
      }
      const proof = concurrency(shared.loaded);
      const signature = renderSignature();
      run("VME render preflight", (signal) => Promise.all([
        deps.client.renderPreflight(shared.loaded.selector, { signal }),
        deps.client.analyzeRender({
          project: shared.loaded.selector,
          expectedRevision: proof.expectedRevision,
          expectedChangeToken: proof.expectedChangeToken,
          signal
        })
      ]), ([preflight, analysis]) => {
        shared.renderPreflight = preflight;
        shared.renderAnalysis = analysis;
        shared.renderSignature = signature;
      });
    }

    function submitRender() {
      if (!shared.renderAvailability?.available) {
        local.error = new Error(
          shared.renderAvailability?.reason || "VME render submission is unavailable."
        );
        draw();
        return;
      }
      if (shared.renderSignature !== renderSignature()) {
        local.error = new Error("The project changed. Run render preflight again.");
        draw();
        return;
      }
      const operationId = deps.makeIdentity("vme-render-operation");
      shared.renderOperationId = operationId;
      local.renderLookupId = operationId;
      run("VME render submission", (signal) => deps.client.renderAction({
        action: "submit",
        project: shared.loaded.selector,
        ...requestFields(shared.loaded),
        operation_id: operationId,
        idempotency_key: deps.makeIdentity("vme-render-idempotency")
      }, { signal }), (value) => {
        deps.notify("Video render submitted. Closing this view will not cancel it.");
        shared.renderGeneration = value.operation?.generation ?? null;
      });
    }

    function prepareTimelineCommand(command, { selectClipId = null } = {}) {
      if (!command || typeof command !== "object" || Array.isArray(command)) {
        local.error = new TypeError("A timeline edit must be one command object.");
        draw();
        return;
      }
      if (selectClipId) shared.selectedClipId = selectClipId;
      shared.timelineCommandText = JSON.stringify(command, null, 2);
      shared.timelinePreview = null;
      shared.timelinePreviewSignature = null;
      local.inspector = "command";
      draw();
    }

    function loadedAnchor(loaded = shared.loaded) {
      return loaded ? `${selectorKey(loaded.selector)}|${loaded.revision}|${loaded.change_token}` : null;
    }

    function editHistory() {
      const key = selectorKey(shared.loaded.selector);
      let history = shared.editHistories.get(key);
      if (!history) {
        history = new TimelineEditHistory();
        history.anchor = null;
        shared.editHistories.set(key, history);
      }
      // Inverses restore absolute values; never replay them over edits made elsewhere.
      if (vmeHistoryNeedsReset(history.anchor, loadedAnchor(), shared.pendingCommit) && (history.canUndo || history.canRedo)) {
        history.clear();
        history.anchor = null;
        deps.notify("The project changed elsewhere, so undo history was cleared.");
      }
      return history;
    }

    // Server mutation only; the post-commit reload is a separate step.
    function commitDirect(command, signal) {
      const proof = concurrency(shared.loaded);
      const staleAnchor = loadedAnchor();
      return deps.client.applyTimeline({
        project: shared.loaded.selector,
        expectedRevision: proof.expectedRevision,
        expectedChangeToken: proof.expectedChangeToken,
        command,
        commandId: deps.makeIdentity("vme-timeline-command"),
        idempotencyKey: deps.makeIdentity("vme-timeline-idempotency"),
        signal
      }).then((receipt) => {
        shared.pendingCommit = { anchor: vmeReceiptAnchor(receipt), staleAnchor };
        shared.timelineGeneration = receipt.generation;
        shared.timelinePreview = null;
        shared.timelinePreviewSignature = null;
        return receipt;
      });
    }

    function syncedCommit(signal, commit, onCommitted = null) {
      return commitVmeTimelineEdit({
        commit,
        onCommitted,
        signal,
        reload: () => deps.client.loadProject(shared.selector, { signal }),
        apply: (loaded) => {
          shared.loaded = loaded;
          syncJsonDraft(loaded);
        },
        onSyncError: (error) => {
          local.syncError = `edit saved, but reloading the project failed (${error?.message ?? "unknown error"})`;
        }
      });
    }

    function applyDirect(command, signal, onCommitted = null) {
      return syncedCommit(signal, () => commitDirect(command, signal), onCommitted);
    }

    // After a commit whose reload failed, the view is one edit behind; refresh
    // it before building another command from stale clip values.
    function refreshIfCommitUnsynced() {
      const pending = shared.pendingCommit;
      if (!pending || loadedAnchor() !== pending.staleAnchor) return false;
      deps.notify("Refreshing the project after your last edit. Repeat the action once it loads.");
      refreshProject();
      return true;
    }

    function recordCommitted(history, label, receipt) {
      history.record(label, receipt.inverse);
      history.anchor = vmeReceiptAnchor(receipt) ?? loadedAnchor();
    }

    // Direct NLE edit: applies at once against the loaded revision and records
    // the server's exact inverse for undo.
    function directEdit(command, label, onDone = null) {
      if (!command || local.busy || !shared.loaded || refreshIfCommitUnsynced()) return;
      const history = editHistory();
      run(`VME ${label}`, (signal) => applyDirect(command, signal, (receipt) => recordCommitted(history, label, receipt)), (receipt) => {
        onDone?.(receipt);
      });
    }

    // Donor "send to timeline": read unknown source lengths from metadata,
    // then place every item as one undoable command.
    function placeMedia(mediaIds, { start = null, track = null } = {}) {
      if (local.busy || !shared.loaded || !mediaIds.length || refreshIfCommitUnsynced()) return;
      const history = editHistory();
      let added = [];
      run("VME add media to timeline", async (signal) => {
        const project = shared.loaded.project;
        const items = project.media_bin.filter((item) => mediaIds.includes(item.media_id));
        for (const item of items) {
          if (!mediaClipType(item) || placementDuration(item, shared.mediaDurations) !== null) continue;
          shared.mediaDurations.set(item.artifact_id,  await probeMediaDuration(
            deps.artifactClient.nativeContentPath(item.artifact_id), mediaClipType(item), { signal }));
        }
        const command = mediaPlacementCommand(project, items, {
          durations: shared.mediaDurations, start, track, mode: shared.editMode, makeClipId: () => deps.makeIdentity("clip")
        });
        added = placedClipIds(command);
        return applyDirect(command, signal, (receipt) => recordCommitted(
          history, added.length === 1 ? "Add clip" : `Add ${added.length} clips`, receipt));
      }, () => {
        shared.selectedClipId = added[0] ?? shared.selectedClipId;
        local.inspector = "clip";
      });
    }

    // Donor layer effect stack: the clip Visual effects and Light flash editors
    // over a video layer's effects; their update_clip becomes update_track.
    function layerEffectEditors(track) {
      if (track.type !== "video" || (track.effects !== undefined && !Array.isArray(track.effects))) return [];
      const layerClip = { id: `layer-${track.track}`, type: "video", effects: track.effects ?? [] };
      const onPrepare = (command) => prepareTimelineCommand({
        type: "update_track", track: track.track, patch: { effects: command.patch.effects }
      });
      const panels = [["texture", createTextureEffectInspector], ["flash", createLightFlashInspector]].map(([family, create]) => {
        const key = `${family}:${track.track}`;
        if (!local.layerEffectDrafts.has(key)) local.layerEffectDrafts.set(key, {});
        return create({ clip: layerClip, state: local.layerEffectDrafts.get(key), busy: local.busy, onPrepare });
      });
      local.layerEffectPanels.push(...panels);
      const clipboard = createEffectClipboardRow({
        owner: track, clipboard: shared.effectClipboard, busy: local.busy, onCopy: copyEffects,
        onPaste: () => {
          try {
            const command = pasteLayerEffectsCommand(track, shared.effectClipboard);
            if (command) directEdit(command, "Paste layer effects");
          } catch (error) { local.error = error; draw(); }
        }
      });
      return [clipboard, ...panels.map((panel) => panel.element)];
    }

    function copyEffects(effects) {
      if (!effects) return;
      shared.effectClipboard = effects;
      deps.notify(`Copied ${effects.length} effect${effects.length === 1 ? "" : "s"}.`);
      draw();
    }

    function pickedMediaItems(project) {
      return shared.selectedMediaIds.size
        ? project.media_bin.filter((item) => shared.selectedMediaIds.has(item.media_id))
        : project.media_bin.filter((item) => item.media_id === shared.selectedMediaId);
    }

    // Donor beat montage: one selected image/video per beat, as one undoable command.
    function loadBeatMarkers(sourceId) {
      const snapshot = shared.loaded;
      if (!snapshot) return;
      const version = loadedAnchor();
      run("Load analyzed beats", (signal) => deps.client.beatMarkers({
        project: snapshot.selector, sourceId, ...concurrency(snapshot), limit: 20000, signal
      }), (markers) => {
        if (markers.truncated) throw new RangeError("Too many beat markers; shorten the audio source.");
        if (loadedAnchor() !== version) throw new TypeError("The project changed; load its beats again.");
        local.beatToolsState.verified = { ...markers, version };
        local.beatToolsState.status = { kind: "ok", text: `${markers.events.length} verified beats loaded.` };
      });
    }

    function montageMedia(settings, onDone) {
      if (local.busy || !shared.loaded || refreshIfCommitUnsynced()) return;
      const history = editHistory();
      let outcome = null;
      run("VME beat montage", async (signal) => {
        const project = shared.loaded.project;
        const items = pickedMediaItems(project).filter((item) => ["image", "video"].includes(mediaClipType(item)));
        for (const item of items) {
          if (placementDuration(item, shared.mediaDurations) !== null) continue;
          shared.mediaDurations.set(item.artifact_id,  await probeMediaDuration(
            deps.artifactClient.nativeContentPath(item.artifact_id), mediaClipType(item), { signal }));
        }
        const times = beatToolTimes(project, { ...settings, limit: Math.min(settings.limit, Math.max(1, items.length)) });
        outcome = montageCommand(project, items, times, {
          ...settings, durations: shared.mediaDurations, makeClipId: () => deps.makeIdentity("clip")
        });
        return applyDirect(outcome.command, signal, (receipt) => recordCommitted(history, "Beat montage", receipt));
      }, () => {
        onDone?.(outcome);
      });
    }

    function stepHistory(direction) {
      if (local.busy || !shared.loaded || refreshIfCommitUnsynced()) return;
      const history = editHistory();
      if (direction === "undo" ? !history.canUndo : !history.canRedo) return;
      const label = direction === "undo" ? history.undoLabel : history.redoLabel;
      // The stack advances and the anchor moves as soon as the server commits;
      // a failed reload afterwards cannot leave a stale or replayable entry.
      run(`VME ${direction}`, (signal) => syncedCommit(
        signal,
        () => history[direction]((command) => commitDirect(command, signal)),
        (receipt) => { history.anchor = vmeReceiptAnchor(receipt) ?? loadedAnchor(); }
      ), () => {
        deps.notify(`${direction === "undo" ? "Undid" : "Redid"} ${label.toLowerCase()}.`);
      });
    }

    // Fetch audio peaks once per artifact in the background; editing never waits.
    function ensureWaveforms(project) {
      if (typeof deps.readAudioPeaks !== "function") return;
      for (const clip of project.timeline.clips) {
        if (clip.type !== "audio") continue;
        const media = project.media_bin.find((item) => item.media_id === clip.media_id);
        const artifactId = media?.artifact_id;
        if (!artifactId || !media.media_type?.startsWith("audio/") || shared.waveforms.has(artifactId)) continue;
        if (shared.waveforms.size >= MAX_WAVEFORM_ARTIFACTS) return;
        shared.waveforms.set(artifactId, { status: "loading" });
        Promise.resolve()
          .then(() => deps.readAudioPeaks(artifactId, { buckets: WAVEFORM_BUCKETS }))
          .then((value) => {
            const waveform = value.waveform;
            shared.waveforms.set(artifactId, { status: "ready", peaks: waveform.peaks, duration: waveform.duration_sec });
            if (waveform.duration_sec > 0) shared.mediaDurations.set(media.artifact_id, waveform.duration_sec);
            draw();
          })
          .catch(() => shared.waveforms.set(artifactId, { status: "unavailable" }));
      }
    }

    function waveformForClip(project, clip) {
      const media = project.media_bin.find((item) => item.media_id === clip.media_id);
      const entry = media ? shared.waveforms.get(media.artifact_id) : null;
      return entry?.status === "ready" ? entry : null;
    }

    function selectedTimelineClip() {
      return shared.loaded?.project.timeline.clips.find((clip) => clip.id === shared.selectedClipId) ?? null;
    }

    function editSelected(build, label, onDone = null) {
      const clip = selectedTimelineClip();
      if (!clip) {
        local.error = new TypeError("Select a clip on the timeline first.");
        draw();
        return;
      }
      if (isClipLocked(shared.loaded.project, clip)) {
        local.error = new TypeError("That clip's layer is locked. Unlock the layer to edit it.");
        draw();
        return;
      }
      try {
        directEdit(build(clip), label, onDone);
      } catch (error) {
        local.error = error;
        draw();
      }
    }

    function layerAction(action, track) {
      const project = shared.loaded?.project;
      if (!project || local.busy) return;
      try {
        if (action === "settings") {
          shared.layerPanel = shared.layerPanel === track.track ? null : track.track;
          draw();
          return;
        }
        // Layer numbers change: effect drafts are keyed by layer number.
        if (["up", "down", "duplicate", "delete"].includes(action)) local.layerEffectDrafts.clear();
        if (["collapsed", "locked", "muted", "solo"].includes(action)) {
          const labels = { collapsed: "Collapse layer", locked: "Lock layer", muted: "Mute layer", solo: "Solo layer" };
          directEdit(layerToggleCommand(track, action), labels[action]);
        } else if (action === "up" || action === "down") {
          const command = layerMoveCommand(project, track.track, action === "up" ? -1 : 1);
          if (command) directEdit(command, "Move layer");
        } else if (action === "duplicate") {
          const command = layerDuplicateCommand(project, track.track, () => deps.makeIdentity("clip"));
          if (command) directEdit(command, "Duplicate layer");
        } else if (action === "delete") {
          const clips = layerClipCount(project, track.track);
          if (clips && !globalThis.confirm?.(`Delete ${layerDisplayName(track)} and its ${clips} clip${clips === 1 ? "" : "s"}? You can undo this.`)) return;
          const command = layerDeleteCommand(project, track.track);
          if (shared.layerPanel === track.track) shared.layerPanel = null;
          directEdit(command, "Delete layer", () => {
            if (selectedTimelineClip()?.track === track.track) shared.selectedClipId = null;
          });
        }
      } catch (error) {
        local.error = error;
        draw();
      }
    }

    function layerSetting(trackNumber, patch, label) {
      if (patch === null) {
        shared.layerPanel = null;
        draw();
        return;
      }
      directEdit(layerSettingsCommand(trackNumber, patch), label);
    }

    function addLayer(type) {
      try {
        directEdit(addLayerCommand(shared.loaded.project, type), `Add ${type} layer`);
      } catch (error) {
        local.error = error;
        draw();
      }
    }

    function splitSelected() {
      editSelected((clip) => splitCommand(shared.loaded.project, clip, shared.playheadSeconds,
        deps.makeIdentity("clip")), "Split clip");
    }

    function deleteSelected() {
      if (shared.selectedClipIds.size > 1) {
        const project = shared.loaded.project;
        const locked = new Set(project.timeline.tracks.filter((track) => layerMix(track).locked).map((track) => track.track));
        const command = deleteClipsCommand(project, [...shared.selectedClipIds], locked);
        if (!command) { local.error = new TypeError("Every selected clip is on a locked layer."); draw(); return; }
        const count = command.type === "compound" ? command.commands.length : 1;
        directEdit(command, `Delete ${count} clip${count === 1 ? "" : "s"}`, () => {
          shared.selectedClipId = null;
          shared.selectedClipIds = new Set();
        });
        return;
      }
      editSelected(deleteCommand, "Delete clip", () => { shared.selectedClipId = null; });
    }

    function nudgeSelected(seconds) {
      editSelected((clip) => nudgeCommand(clip, seconds), "Nudge clip");
    }

    function timelineKeydown(event) {
      if (event.target?.closest?.("input, textarea, select, [contenteditable='true']")) return;
      const key = event.key;
      const modifier = event.ctrlKey || event.metaKey;
      const frame = 1 / Math.max(1, Number(shared.loaded?.project.output.fps) || 30);
      let handled = true;
      if (modifier && !event.shiftKey && key.toLowerCase() === "z") stepHistory("undo");
      else if (modifier && ((event.shiftKey && key.toLowerCase() === "z") || key.toLowerCase() === "y")) stepHistory("redo");
      else if (!modifier && (key === "Delete" || key === "Backspace")) deleteSelected();
      else if (!modifier && key.toLowerCase() === "s") splitSelected();
      else if (!modifier && key === "ArrowLeft") nudgeSelected(event.shiftKey ? -1 : -frame);
      else if (!modifier && key === "ArrowRight") nudgeSelected(event.shiftKey ? 1 : frame);
      else handled = false;
      if (handled) event.preventDefault();
    }

    function seekPreview(position, { syncMedia = true } = {}) {
      const extent = timelineExtent(shared.loaded?.project);
      shared.playheadSeconds = clampTimelinePosition(position, extent);
      if (syncMedia && local.livePreview) local.livePreview.player.seekTo(shared.playheadSeconds, false);
      const media = local.previewMedia;
      if (
        syncMedia && !local.previewStale && media && typeof globalThis.HTMLMediaElement === "function" &&
        media instanceof globalThis.HTMLMediaElement && Number.isFinite(media.duration)
      ) {
        const clip = shared.loaded.project.timeline.clips.find((item) => item.id === shared.selectedClipId) ?? null;
        const clipStart = finiteTimelineNumber(clip?.timeline_start ?? clip?.start_at, 0);
        const sourceStart = finiteTimelineNumber(clip?.in_time ?? clip?.start, 0);
        const sourcePosition = clip && local.previewKind === "source"
          ? sourceStart + Math.max(0, shared.playheadSeconds - clipStart)
          : shared.playheadSeconds;
        media.currentTime = Math.min(media.duration, Math.max(0, sourcePosition));
      }
      const readout = deps.panel().querySelector("[data-vme-playhead-readout]");
      if (readout) readout.textContent = `${shared.playheadSeconds.toFixed(2)}s / ${extent.toFixed(2)}s`;
      const slider = deps.panel().querySelector("[data-vme-playhead-input]");
      if (slider) slider.value = String(shared.playheadSeconds);
      for (const marker of deps.panel().querySelectorAll(".vme-timeline-playhead")) {
        marker.style.left = `${(shared.playheadSeconds / extent) * 100}%`;
      }
    }

    function uploadAction(body, signal, timeoutMs = 120000) {
      return deps.applicationClient.invoke("/vme/media-upload", { method: "POST", body, signal, timeoutMs });
    }

    function checkedUploadCapabilities(value) {
      if (value?.schema_version !== 1 || value.maximum_file_bytes !== 8589934592 ||
          value.maximum_chunk_bytes !== 4194304 || value.requires_project_registration !== true ||
          value.filesystem_paths_allowed !== false || value.urls_allowed !== false ||
          !Array.isArray(value.allowed_media_types)) {
        throw new TypeError("Media upload limits are invalid.");
      }
      return value;
    }

    function uploadProgress(message) {
      local.uploadProgress = message;
      const readout = deps.panel().querySelector("[data-vme-upload-progress]");
      if (readout) readout.textContent = message;
    }

    async function uploadLargeMedia(file, mediaType, signal) {
      if (shared.mediaUploadRecoveryError) throw new Error(shared.mediaUploadRecoveryError);
      const limits = shared.uploadCapabilities ?? checkedUploadCapabilities(await uploadAction({ action: "capabilities" }, signal));
      shared.uploadCapabilities = limits;
      if (!limits.allowed_media_types.includes(mediaType) || file.size > limits.maximum_file_bytes) {
        throw new RangeError(`Choose a supported file up to ${(limits.maximum_file_bytes / 1048576).toLocaleString()} MiB.`);
      }
      const key = selectorKey(shared.loaded.selector);
      const sampleSha256 = await mediaFileSample(file, signal);
      if (shared.mediaUpload && (shared.mediaUpload.projectKey !== key ||
          shared.mediaUpload.fileName !== file.name || shared.mediaUpload.fileSize !== file.size ||
          shared.mediaUpload.mediaType !== mediaType || shared.mediaUpload.lastModifiedMs !== file.lastModified ||
          shared.mediaUpload.sampleSha256 !== sampleSha256)) {
        throw new Error("Choose the original file and project to resume, or discard the saved upload.");
      }
      if (!shared.mediaUpload) {
        const random = globalThis.crypto.getRandomValues(new Uint8Array(16));
        const hex = [...random].map((byte) => byte.toString(16).padStart(2, "0")).join("");
        const pending = {
          file, projectKey: key, uploadId: `vme-upload-${hex}`, registration: null,
          fileName: file.name, fileSize: file.size, mediaType,
          lastModifiedMs: file.lastModified, sampleSha256
        };
        saveMediaUpload(globalThis.localStorage, pending);
        shared.mediaUpload = pending;
      }
      const pending = shared.mediaUpload;
      pending.file = file;
      let state = await uploadAction({
        action: "begin", upload_id: pending.uploadId, media_type: mediaType, size_bytes: file.size
      }, signal);
      while (state.state === "active" && state.bytes_received < file.size) {
        const offset = state.bytes_received;
        if (!Number.isSafeInteger(offset) || offset < 0 || offset > file.size) throw new TypeError("Saved upload progress is invalid.");
        const bytes = new Uint8Array(await file.slice(offset, offset + limits.maximum_chunk_bytes).arrayBuffer());
        if (signal.aborted) throw new DOMException("Media upload was stopped.", "AbortError");
        const digest = new Uint8Array(await globalThis.crypto.subtle.digest("SHA-256", bytes));
        const sha256 = [...digest].map((byte) => byte.toString(16).padStart(2, "0")).join("");
        state = await uploadAction({
          action: "chunk", upload_id: pending.uploadId, offset,
          content: bytesToBase64(bytes), sha256
        }, signal);
        if (state.upload_id !== pending.uploadId || state.size_bytes !== file.size ||
            state.bytes_received < offset + bytes.byteLength) throw new TypeError("Saved upload progress differs from this file.");
        uploadProgress(`Uploading ${Math.round(100 * state.bytes_received / file.size)}% · ${state.bytes_received.toLocaleString()} of ${file.size.toLocaleString()} bytes`);
      }
      if (state.state === "aborted") throw new Error("The saved upload was discarded.");
      if (state.state === "active") {
        uploadProgress("Verifying media and adding it to the library…");
        state = await uploadAction({ action: "finish", upload_id: pending.uploadId }, signal, 900000);
      }
      if (state.state !== "complete" || state.upload_id !== pending.uploadId ||
          state.size_bytes !== file.size || !ARTIFACT_ID.test(state.artifact_id)) {
        throw new TypeError("Verified media identity is invalid.");
      }
      const latest = await deps.client.loadProject(shared.loaded.selector, { signal });
      const mediaId = `media-${state.artifact_id.slice(7, 27)}`;
      if (latest.project.media_bin.some((item) => item.media_id === mediaId && item.artifact_id === state.artifact_id)) {
        return { already_registered: true, artifact_id: state.artifact_id };
      }
      if (!pending.registration) {
        const proof = concurrency(latest);
        pending.registration = {
          action: "apply", project: latest.selector,
          ...(latest.selector.kind === "current"
            ? { expected_change_token: proof.expectedChangeToken }
            : { expected_revision: proof.expectedRevision }),
          command_id: deps.makeIdentity("vme-media-register"),
          idempotency_key: deps.makeIdentity("vme-media-register-idempotency"),
          command: {
            type: "register_artifact", artifact_id: state.artifact_id,
            media_id: mediaId,
            display_name: String(file.name || "Imported media").replace(/[\\/]/gu, "_").slice(0, 255)
          }
        };
      }
      uploadProgress("Registering media in this project…");
      try {
        return await deps.client.timelineAction(pending.registration, { signal });
      } catch (error) {
        if (error?.code === "vme.project_conflict") pending.registration = null;
        uploadProgress("Media is saved in the library. Retry Import file to add it to this project.");
        throw error;
      }
    }

    function ingestMedia() {
      const file = shared.ingressFile;
      const ingress = shared.timelineCapabilities?.media_ingress;
      if (!file || !ingress) {
        local.error = new TypeError("Choose one supported media file first.");
        draw();
        return;
      }
      const mediaType = String(file.type || "").toLocaleLowerCase();
      if (!ingress.allowed_media_types.includes(mediaType)) {
        local.error = new TypeError(`The selected ${mediaType || "unknown"} media type is not supported for bounded inline ingress.`);
        draw();
        return;
      }
      if (shared.mediaUpload && file.size <= ingress.maximum_decoded_bytes) {
        local.error = new TypeError("Choose the saved larger file to resume, or discard that upload first.");
        draw();
        return;
      }
      const proof = concurrency(shared.loaded);
      local.uploadProgress = file.size > ingress.maximum_decoded_bytes ? "Checking saved upload…" : "Reading media…";
      run("VME media ingress", async (signal) => {
        if (file.size > ingress.maximum_decoded_bytes) return uploadLargeMedia(file, mediaType, signal);
        const payload = await inlineMediaPayload(file, ingress.maximum_decoded_bytes);
        if (signal.aborted) throw new DOMException("Media ingress was aborted.", "AbortError");
        return deps.client.timelineAction({
          action: "ingest_media",
          project: shared.loaded.selector,
          ...(shared.loaded.selector.kind === "current"
            ? { expected_change_token: proof.expectedChangeToken }
            : { expected_revision: proof.expectedRevision }),
          command_id: deps.makeIdentity("vme-media-ingress"),
          idempotency_key: deps.makeIdentity("vme-media-ingress-idempotency"),
          media_id: `media-${payload.sha256.slice(0, 20)}`,
          media_type: mediaType,
          size_bytes: payload.size_bytes,
          sha256: payload.sha256,
          content_encoding: "base64",
          content: payload.content,
          display_name: String(file.name || "Imported media").slice(0, 255)
        }, { signal });
      }, () => {
        if (shared.mediaUpload) saveMediaUpload(globalThis.localStorage, null);
        shared.ingressFile = null;
        shared.mediaUpload = null;
        local.uploadProgress = null;
        deps.notify("Media added to your project.");
        refreshProject();
      });
    }

    function importSubtitles(fromArtifact = false) {
      const srtText = String(shared.subtitleText || "");
      const srtArtifactId = String(shared.subtitleArtifactId || "").trim();
      if (fromArtifact && !/^sha256:[0-9a-f]{64}$/u.test(srtArtifactId)) {
        local.error = new TypeError("Enter a saved SRT artifact ID (sha256: followed by 64 lowercase hex characters).");
        draw();
        return;
      }
      if (!fromArtifact && !srtText.trim()) {
        local.error = new TypeError("Paste non-empty SRT subtitle text first.");
        draw();
        return;
      }
      const maximum = shared.timelineCapabilities?.subtitle_import?.maximum_srt_utf8_bytes ?? 0;
      if (!fromArtifact && new TextEncoder().encode(srtText).byteLength > maximum) {
        local.error = new RangeError(`Subtitle text exceeds the ${maximum.toLocaleString()} byte limit.`);
        draw();
        return;
      }
      const proof = concurrency(shared.loaded);
      run("VME subtitle import", (signal) => deps.client.timelineAction({
        action: "import_subtitles",
        project: shared.loaded.selector,
        ...(shared.loaded.selector.kind === "current"
          ? { expected_change_token: proof.expectedChangeToken }
          : { expected_revision: proof.expectedRevision }),
        command_id: deps.makeIdentity("vme-subtitle-import"),
        idempotency_key: deps.makeIdentity("vme-subtitle-import-idempotency"),
        ...(fromArtifact ? { srt_artifact_id: srtArtifactId } : { srt_text: srtText }),
        track: Number(shared.subtitleTrack),
        start_offset_seconds: Number(shared.subtitleOffsetSeconds),
        replace_existing: shared.subtitleReplace === true
      }, { signal }), () => {
        deps.notify("Subtitles added to the timeline.");
        refreshProject();
      });
    }

    function transcribeSubtitles() {
      if (local.busy) return;
      const state = shared.subtitleTranscription;
      state.open = true;
      state.lastResult = null;
      try {
        if (state.recoveryError) throw new Error(state.recoveryError);
        if (state.pending && selectorKey(state.pending.project) !== selectorKey(shared.loaded.selector)) {
          throw new Error("Reopen the original project to retry this transcription.");
        }
        if (state.pending === null) {
          const request = prepareSubtitleTranscription(shared.loaded, state, shared, deps.makeIdentity);
          // Save before submission so a lost page can retry the same operation.
          saveSubtitleTranscription(globalThis.localStorage, request);
          state.pending = request;
        }
      } catch (error) {
        local.error = error;
        draw();
        return;
      }
      const request = state.pending;
      const attempt = {};
      local.transcriptionAttempt = attempt;
      run("VME audio subtitles", signal => deps.client.transcriptionAction(request, { signal }).finally(() => {
        if (local.transcriptionAttempt === attempt) local.transcriptionAttempt = null;
      }), value => {
        if (state.pending === request) {
          saveSubtitleTranscription(globalThis.localStorage, null);
          state.pending = null;
        }
        state.lastResult = { cueCount: value.subtitle_timing.cue_count,
          track: request.track, revision: value.timeline.revision };
        deps.notify(`${value.subtitle_timing.cue_count} subtitle clips added. Select a text clip to adjust its style.`);
        refreshProject();
      });
    }

    function showImportInspector() {
      local.inspector = "import";
      draw();
      const focusImportFile = () => globalThis.setTimeout(() => {
        const fileInput = deps.panel().querySelector('input[type="file"]');
        fileInput?.scrollIntoView({ block: "nearest" });
        fileInput?.focus();
      }, 0);
      if (!shared.uploadCapabilities) {
        run("VME upload limits", (signal) => uploadAction({ action: "capabilities" }, signal), (value) => {
          shared.uploadCapabilities = checkedUploadCapabilities(value);
          focusImportFile();
        });
      } else focusImportFile();
    }

    function currentProduction() {
      if (!shared.productionShots.length && shared.selectedMediaId) {
        const media = shared.loaded.project.media_bin.find((item) => item.media_id === shared.selectedMediaId);
        if (media) shared.productionShots.push({ artifact_id: media.artifact_id, duration: 5 });
      }
      return {
        schema: VME_PRODUCTION_SCHEMA,
        title: String(shared.productionTitle || "").trim(),
        shots: shared.productionShots.map((shot) => ({
          artifact_id: shot.artifact_id,
          duration: Number(shot.duration),
          ...(shot.narration?.trim() ? { narration: shot.narration.trim() } : {})
        }))
      };
    }

    function previewProduction() {
      let production;
      try {
        production = currentProduction();
        if (!production.title) throw new TypeError("Enter a production title.");
        if (!production.shots.length) throw new TypeError("Add at least one visual media shot.");
      } catch (error) {
        local.error = error;
        draw();
        return;
      }
      const signature = JSON.stringify(production);
      run("VME production preview", (signal) => deps.client.productionPreview({
        project: shared.loaded.selector,
        production,
        signal
      }), (value) => {
        shared.productionPreview = value;
        shared.productionSignature = signature;
      });
    }

    function createProductionProject() {
      const name = String(shared.productionProjectName || "").trim();
      const production = currentProduction();
      if (!name || shared.productionSignature !== JSON.stringify(production)) {
        local.error = new TypeError(!name ? "Enter a new named project identity." : "The production changed. Preview it again before creating the project.");
        draw();
        return;
      }
      const selector = { kind: "named", name };
      run("VME production create", (signal) => deps.client.projectAction({
        action: "production_create",
        project: selector,
        production,
        command_id: deps.makeIdentity("vme-production-create"),
        idempotency_key: deps.makeIdentity("vme-production-create-idempotency")
      }, { signal }), () => {
        shared.selector = selector;
        shared.loaded = null;
        shared.productionPreview = null;
        shared.productionSignature = null;
        deps.notify("Editable project created using the selected saved files.");
        load();
      });
    }

    function detach() {
      const selected = shared.loaded?.selector ?? shared.selector;
      const value = selected.kind === "named" ? selected.name : "current";
      const url = new URL(globalThis.location.href);
      url.searchParams.set("vme_project", value);
      url.hash = "#/projects/video";
      const opened = globalThis.open(url.href, "agent-rocko-video-editor", "popup=yes,width=1500,height=950");
      if (!opened) {
        deps.notify("The browser blocked the detached editor window. Allow pop-ups for this local Agent Rocko origin and try again.");
        return;
      }
      try { opened.opener = null; } catch (_error) { /* Same canonical project; opener access is not required. */ }
    }

    // Extended help sits behind a keyboard-accessible disclosure; its open state survives re-renders.
    function helpDisclosure(key, label, paragraphs) {
      const toggle = button(label, "vme-help-toggle");
      const body = element("div", "vme-help-body");
      body.id = `vme-help-${key}`;
      for (const text of paragraphs) body.append(typeof text === "string" ? element("p", "", text) : text);
      toggle.setAttribute("aria-controls", body.id);
      const sync = () => {
        toggle.setAttribute("aria-expanded", String(local.openHelp.has(key)));
        body.hidden = !local.openHelp.has(key);
      };
      toggle.addEventListener("click", () => {
        if (local.openHelp.has(key)) local.openHelp.delete(key);
        else local.openHelp.add(key);
        sync();
      });
      sync();
      return { toggle, body };
    }

    // Focus editor hides app navigation and the page heading for this editor only. It survives
    // an in-place re-mount, and ends on exit, navigation away and disposal. data-sidebar is untouched.
    function labelFocusToggle(toggle) {
      toggle.textContent = shared.focusEditor ? "Exit focus" : "Focus editor";
      toggle.title = shared.focusEditor
        ? "Show app navigation and the page heading again (Esc)"
        : "Hide app navigation and the page heading to give the editor more room";
    }

    function focusToggleButton() {
      const toggle = button("", "button secondary");
      toggle.dataset.vmeFocusToggle = "1";
      labelFocusToggle(toggle);
      toggle.addEventListener("click", () => setEditorFocus(!shared.focusEditor));
      local.focusToggle = toggle;
      return toggle;
    }

    function setEditorFocus(on) {
      shared.focusEditor = on;
      const document = globalThis.document;
      if (document) {
        document.removeEventListener("keydown", focusEscape);
        if (on) document.addEventListener("keydown", focusEscape);
        if (on) document.documentElement.dataset.editorFocus = "on";
        else delete document.documentElement.dataset.editorFocus;
      }
      if (local.focusToggle) labelFocusToggle(local.focusToggle);
    }

    // Escape exits only when nothing inside (menu, dialog, field) has already used it.
    function focusEscape(event) {
      if (event.key !== "Escape" || event.defaultPrevented || !shared.focusEditor) return;
      if (event.target?.closest?.("input, textarea, select, [contenteditable='true']")) return;
      if (globalThis.document.querySelector("dialog[open]")) return;
      event.preventDefault();
      setEditorFocus(false);
    }

    function cleanupMedia({ releaseIngressFile = false, keepLive = false } = {}) {
      if (!keepLive) {
        local.livePreview?.player.destroy();
        local.livePreview = null;
      }
      const liveRoot = keepLive ? local.livePreview?.root : null;
      const panel = deps.panel();
      for (const media of panel?.querySelectorAll?.("audio,video") ?? []) {
        if (liveRoot?.contains(media)) continue;
        media.pause();
        media.removeAttribute("src");
        media.load();
      }
      local.previewMedia = null;
      if (releaseIngressFile) shared.ingressFile = null;
    }

    function draw() {
      local.speechBatchPanel?.dispose(); local.speechBatchPanel = null;
      local.productionWorkflowPanel?.dispose(); local.productionWorkflowPanel = null;
      local.jsonPanel?.dispose(); local.jsonPanel = null;
      if (!lifecycle.isActive()) return;
      local.curvePanel?.capture(); local.curvePanel = null;
      local.transformPanel?.capture(); local.transformPanel = null;
      local.fadePanel?.capture(); local.fadePanel = null;
      local.texturePanel?.capture(); local.texturePanel = null;
      local.flashPanel?.capture(); local.flashPanel = null;
      local.keyColorPanel?.capture(); local.keyColorPanel = null;
      local.animationPanel?.capture(); local.animationPanel = null;
      local.beatPanel?.capture(); local.beatPanel = null;
      local.trackBeatPanel?.capture(); local.trackBeatPanel = null;
      local.backgroundBeatPanel?.capture(); local.backgroundBeatPanel = null;
      local.backgroundPanel?.capture(); local.backgroundPanel = null;
      for (const panel of local.layerEffectPanels) panel.capture();
      local.layerEffectPanels = [];
      if (local.expertCommandPanel) local.expertCommandOpen = local.expertCommandPanel.open;
      local.expertCommandPanel = null;
      cleanupMedia({ keepLive: true });
      const panel = deps.panel();
      panel.replaceChildren();
      const stack = element("div", "project-workspace-stack vme-editor-stack");
      if (local.status === "loading") {
        const loading = element("section", "panel project-loading", "Loading project…");
        if (shared.focusEditor) loading.append(" ", focusToggleButton());
        stack.append(loading);
        panel.append(stack);
        return;
      }
      if (local.status === "error") {
        const error = element("section", "panel project-error");
        error.append(element("p", "inline-error", local.error?.message || "The video editor is unavailable."));
        const retry = button("Try again", "button primary");
        retry.addEventListener("click", load);
        error.append(retry);
        if (shared.focusEditor) error.append(focusToggleButton());
        stack.append(error);
        panel.append(stack);
        return;
      }

      const project = shared.loaded.project;
      if (local.syncError) stack.append(element("p", "inline-notice",
        `Live updates delayed: ${local.syncError}. Refresh remains available.`));
      const missingDonor = project.timeline.clips.filter(clip=>clip.donor_source_key && clip.placeholder?.state==="pending").length;
      if (missingDonor && local.inspector !== "import") {
        const notice=element("section","inline-notice",`${missingDonor} imported clips need media or duration information. `);
        const relink=button("Relink media","button secondary");relink.disabled=local.busy;relink.addEventListener("click",showImportInspector);
        notice.append(relink);stack.append(notice);
      }
      const currentMedia = new Set(project.media_bin.map((item) => item.artifact_id));
      for (const key of shared.mediaDurations.keys()) if (!currentMedia.has(key)) shared.mediaDurations.delete(key);
      const flashProject = selectorKey(shared.loaded.selector);
      if (local.flashProject !== flashProject) { local.flashDrafts.clear(); local.textureDrafts.clear(); local.keyColorDrafts.clear(); local.animationDrafts.clear(); local.beatDrafts.clear(); local.trackBeatState = {}; local.backgroundBeatState = {}; local.backgroundState = {}; local.layerEffectDrafts.clear(); local.flashProject = flashProject; }
      const clipIds = new Set(project.timeline.clips.map(clip => clip.id));
      for (const id of local.textureDrafts.keys()) if (!clipIds.has(id)) local.textureDrafts.delete(id);
      for (const id of local.flashDrafts.keys()) if (!clipIds.has(id)) local.flashDrafts.delete(id);
      for (const id of local.keyColorDrafts.keys()) if (!clipIds.has(id)) local.keyColorDrafts.delete(id);
      for (const id of local.animationDrafts.keys()) if (!clipIds.has(id)) local.animationDrafts.delete(id);
      for (const id of local.beatDrafts.keys()) if (!clipIds.has(id)) local.beatDrafts.delete(id);
      const selectedMedia = project.media_bin.find((item) => item.media_id === shared.selectedMediaId) ?? null;
      const selectedClip = project.timeline.clips.find((item) => item.id === shared.selectedClipId) ?? null;
      const selectedLibraryArtifactId = typeof deps.selectedArtifactId === "function" ? deps.selectedArtifactId() : null;
      const externalLibraryArtifactId = ARTIFACT_ID.test(String(selectedLibraryArtifactId || "")) &&
        selectedLibraryArtifactId!==local.dismissedLibraryArtifactId &&
        !project.media_bin.some((item) => item.artifact_id === selectedLibraryArtifactId)
        ? selectedLibraryArtifactId
        : null;
      const editorHeader = element("section", "panel vme-editor-header");
      const state = element("div", "vme-project-state");
      state.append(
        element("h2", "vme-project-title", projectLabel(shared.loaded?.selector ?? shared.selector)),
        element("strong", "", `${project.output.width}\u00d7${project.output.height} \u00b7 ${project.output.fps} fps`),
        element("small", "", `Revision ${shared.loaded?.revision ?? "\u2014"}`),
        element("small", "", `${project.media_bin.length} media \u00b7 ${project.timeline.clips.length} clips \u00b7 ${projectTransitionCount(project.timeline)} transitions`),
        (function() {
          const details = element("details", "", "");
          details.append(
            element("summary", "", "Project details"),
            element("code", "", shared.loaded.change_token)
          );
          return details;
        })()
      );
      const headerActions = element("div", "creator-actions");
      const projects = button("All projects", "button secondary");
      const refresh = button("Refresh", "button secondary");
      const detached = button("Detach editor", "button primary");
      projects.addEventListener("click", () => deps.navigate("projects", "all"));
      refresh.disabled = local.busy;
      refresh.addEventListener("click", () => refreshProject());
      detached.addEventListener("click", detach);
      headerActions.append(projects, refresh, focusToggleButton(), detached);
      editorHeader.append(state, headerActions);
      stack.append(editorHeader);

      if (!shared.renderAvailability?.available) {
        // Plain-language summary; the diagnostic code stays one click away.
        const reason = shared.renderAvailability?.reason || "No render runtime is available.";
        const notice = element("div", "inline-notice vme-render-unavailable");
        const diagnostic = element("details", "", "");
        diagnostic.append(element("summary", "", "Details"), element("code", "", reason));
        notice.append(
          element("strong", "", VME_RENDER_KNOWN_OUTAGES.get(reason)
            ?? "Rendering is unavailable. Editing is still available."),
          diagnostic
        );
        stack.append(notice);
      }

      if (externalLibraryArtifactId) {
        readLibraryItem(externalLibraryArtifactId);
        const manifest=local.libraryManifest?.artifact_id===externalLibraryArtifactId ? local.libraryManifest : null;
        const canOfferHandoff = manifest ? isVmeImportableMediaType(manifest.media_type) : Boolean(local.libraryError);
        if (canOfferHandoff) {
        const handoff = element("section", "panel vme-media-handoff");
        handoff.append(
          element("h3", "", manifest ? artifactTitle(manifest) : "Selected media"),
          element("p", "", manifest ? `${artifactName(manifest)?artifactTypeLabel(manifest)+" · ":""}${artifactSizeLabel(manifest.size_bytes)}` : "Reading the selected library item…"),
          (function() {
            const details = element("details", "", "");
            details.append(
              element("summary", "", "Artifact ID"),
              element("code", "", externalLibraryArtifactId)
            );
            return details;
          })()
        );
        const prepare = button("Review media import", "button secondary");prepare.disabled=local.busy||!manifest;
        prepare.addEventListener("click", () => {
            local.libraryReviewedId=externalLibraryArtifactId;
            let command;try{command=parsedCommand();}catch{}
            if(command?.type!=="register_artifact"||command.artifact_id!==externalLibraryArtifactId)command=timelineCommandTemplate("register_artifact", project, {
              selectedMediaId: shared.selectedMediaId,
              selectedClipId: shared.selectedClipId,
              selectedArtifactId: externalLibraryArtifactId,
              selectedArtifact:manifest
            });
            shared.timelineCommandText = JSON.stringify(command, null, 2);
            shared.timelinePreview = null;
            shared.timelinePreviewSignature = null;
            previewCommand();
        });
        let reviewed=false;
        try{const command=parsedCommand();reviewed=command.type==="register_artifact"&&command.artifact_id===externalLibraryArtifactId&&shared.timelinePreview!==null&&shared.timelinePreviewSignature===commandSignature(command);}catch{}
        const add=button("Add to project","button primary");add.dataset.libraryImportAdd="1";add.disabled=local.busy||!manifest||!reviewed;add.addEventListener("click",applyCommand);
        const advanced=button("Edit import settings","button secondary");advanced.disabled=local.busy||!reviewed;advanced.addEventListener("click",()=>{
          local.inspector="command";draw();const inspector=deps.panel().querySelector(".vme-inspector");
          inspector?.scrollIntoView?.({block:"start"});inspector?.querySelector("input,select,textarea")?.focus?.({preventScroll:true});
        });
        const dismiss=button("Not now","button secondary");dismiss.disabled=local.busy;dismiss.addEventListener("click",()=>{local.dismissedLibraryArtifactId=externalLibraryArtifactId;draw();});
        const actions=element("div","creator-actions");actions.append(prepare,add,advanced,dismiss);handoff.append(actions);
        const reviewNotice=element("p","inline-notice","The project or import settings changed. Review this import again before adding it.");reviewNotice.dataset.libraryImportNotice="1";reviewNotice.hidden=local.busy||local.libraryReviewedId!==externalLibraryArtifactId||reviewed;handoff.append(reviewNotice);
        if(local.libraryError){handoff.append(element("p","inline-error",local.libraryError.message||"Could not read the selected media."));const retry=button("Retry media details","button secondary");retry.addEventListener("click",()=>{requestedLibraryArtifact=null;draw();});handoff.append(retry);}
        stack.append(handoff);
        }
      }

      if (local.error) stack.append(element("p", "inline-error", local.error.message || String(local.error)));

      const upper = element("div", "vme-editor-upper");
      const bin = element("section", "panel vme-media-bin");
      const binHeading = element("div", "creator-section-heading");
      binHeading.append(element("h3", "", "Project media"));
      const openLibrary = button("Library", "button secondary");
      openLibrary.title = "Open Media Library";
      openLibrary.addEventListener("click", () => deps.navigate("media", "library"));
      const importFile = button("Import", "button primary");
      importFile.title = "Import a media file";
      importFile.disabled = local.busy || !shared.timelineCapabilities?.media_ingress;
      importFile.addEventListener("click", showImportInspector);
      binHeading.append(importFile, openLibrary);
      bin.append(binHeading);
      const mediaList = element("div", "vme-media-list");
      const sort = element("select", "creator-input"); sort.setAttribute("aria-label", "Sort project media");
      for (const [id, label] of [["project", "Import order"], ["name", "Name"], ["type", "Type"], ["size", "Largest first"], ["custom", "Custom order"]]) sort.append(new Option(label, id));
      sort.value = local.mediaSort; sort.addEventListener("change", () => { local.mediaSort = sort.value; local.mediaPage = 0; draw(); }); bin.append(sort);
      const currentIds = new Set(project.media_bin.map(item => item.media_id));
      local.mediaOrder = local.mediaOrder.filter(id => currentIds.has(id));
      const orderedIds = new Set(local.mediaOrder); for (const item of project.media_bin) if (!orderedIds.has(item.media_id)) local.mediaOrder.push(item.media_id);
      const order = new Map(local.mediaOrder.map((id, i) => [id, i]));
      const mediaSorted = [...project.media_bin];
      if (local.mediaSort !== "project") mediaSorted.sort((a, b) => {
        if (local.mediaSort === "custom") return order.get(a.media_id) - order.get(b.media_id);
        if (local.mediaSort === "size") return b.size_bytes - a.size_bytes || a.media_id.localeCompare(b.media_id);
        const value = item => local.mediaSort === "type" ? item.media_type : (item.display_name || item.media_id);
        return value(a).localeCompare(value(b)) || a.media_id.localeCompare(b.media_id);
      });
      local.mediaPage = Math.max(0, Math.min(local.mediaPage, Math.ceil(mediaSorted.length / MAX_VISIBLE_MEDIA_ITEMS) - 1));
      const visibleMedia = mediaSorted.slice(local.mediaPage * MAX_VISIBLE_MEDIA_ITEMS, (local.mediaPage + 1) * MAX_VISIBLE_MEDIA_ITEMS);
      // Placement set: the multi-selection, or the focused item alone.
      const pickedMedia = shared.selectedMediaIds.size
        ? project.media_bin.filter((item) => shared.selectedMediaIds.has(item.media_id))
        : project.media_bin.filter((item) => item.media_id === shared.selectedMediaId);
      const placeable = pickedMedia.filter((item) => mediaClipType(item) !== null).map((item) => item.media_id);
      visibleMedia.forEach((item, index) => {
        const picked = shared.selectedMediaIds.has(item.media_id);
        const control = button("", `vme-media-item${item.media_id === shared.selectedMediaId ? " selected" : ""}${picked ? " picked" : ""}`);
        control.setAttribute("aria-pressed", String(picked || item.media_id === shared.selectedMediaId));
        control.draggable = mediaClipType(item) !== null && !local.busy;
        control.title = "Ctrl-click or Shift-click to select several; drag onto a layer to place";
        control.append(
          element("span", "vme-media-family", item.media_type.split("/", 1)[0].toUpperCase()),
          element("strong", "", item.display_name || item.media_id),
          element("small", "", `${item.media_type} · ${item.size_bytes.toLocaleString()} bytes`)
        );
        control.addEventListener("click", (event) => {
          if (event.shiftKey && shared.selectedMediaId) {
            // Range from the focused item; the focus stays as the anchor.
            const anchor = visibleMedia.findIndex((entry) => entry.media_id === shared.selectedMediaId);
            const [from, to] = anchor < 0 ? [index, index] : [Math.min(anchor, index), Math.max(anchor, index)];
            shared.selectedMediaIds = new Set(visibleMedia.slice(from, to + 1).map((entry) => entry.media_id));
          } else if (event.ctrlKey || event.metaKey) {
            if (!shared.selectedMediaIds.size && shared.selectedMediaId) shared.selectedMediaIds.add(shared.selectedMediaId);
            if (shared.selectedMediaIds.has(item.media_id)) shared.selectedMediaIds.delete(item.media_id);
            else shared.selectedMediaIds.add(item.media_id);
            shared.selectedMediaId = item.media_id;
          } else {
            shared.selectedMediaIds = new Set();
            shared.selectedMediaId = item.media_id;
          }
          draw();
        });
        control.addEventListener("dragstart", (event) => {
          const dragged = picked || (!shared.selectedMediaIds.size && item.media_id === shared.selectedMediaId)
            ? placeable : [item.media_id];
          event.dataTransfer?.setData(MEDIA_DRAG_TYPE, JSON.stringify(dragged));
          if (event.dataTransfer) event.dataTransfer.effectAllowed = "copy";
        });
        mediaList.append(control);
      });
      if (!project.media_bin.length) mediaList.append(element("p", "creator-empty-copy", "Import a file or choose an item from Media Library to start editing."));
      if (project.media_bin.length > MAX_VISIBLE_MEDIA_ITEMS) {
        const paging = element("div", "creator-actions");
        const previous = button("Previous", "button secondary"), next = button("Next", "button secondary");
        previous.disabled = local.mediaPage === 0; next.disabled = (local.mediaPage + 1) * MAX_VISIBLE_MEDIA_ITEMS >= mediaSorted.length;
        previous.addEventListener("click", () => { local.mediaPage--; draw(); }); next.addEventListener("click", () => { local.mediaPage++; draw(); });
        paging.append(previous, element("small", "", `Page ${local.mediaPage + 1} of ${Math.ceil(mediaSorted.length / MAX_VISIBLE_MEDIA_ITEMS)}`), next); mediaList.append(paging);
      }
      if (local.mediaSort === "custom" && selectedMedia) {
        const row = element("div", "creator-actions"), index = local.mediaOrder.indexOf(selectedMedia.media_id);
        for (const [delta, label] of [[-1, "Move media up"], [1, "Move media down"]]) {
          const move = button(label, "button secondary"); move.disabled = index + delta < 0 || index + delta >= local.mediaOrder.length;
          move.addEventListener("click", () => { [local.mediaOrder[index], local.mediaOrder[index + delta]] = [local.mediaOrder[index + delta], local.mediaOrder[index]]; local.mediaPage = Math.floor((index + delta) / MAX_VISIBLE_MEDIA_ITEMS); draw(); }); row.append(move);
        }
        row.append(element("small", "", "View order for this editor session.")); mediaList.append(row);
      }
      bin.append(mediaList);
      if (project.media_bin.length) {
        const placement = element("div", "vme-media-actions");
        placement.append(element("small", "", placeable.length > 1
          ? `${placeable.length} items selected`
          : "Ctrl/Shift-click to select several"));
        const appendMedia = button("Add to timeline", "button primary");
        appendMedia.title = "Append the selected media after the end of the timeline";
        appendMedia.disabled = local.busy || !placeable.length;
        appendMedia.addEventListener("click", () => placeMedia(placeable));
        const atPlayhead = button("At playhead", "button secondary");
        atPlayhead.title = "Place the selected media at the playhead, in the next free gap on each layer";
        atPlayhead.disabled = local.busy || !placeable.length;
        atPlayhead.addEventListener("click", () => placeMedia(placeable, { start: shared.playheadSeconds }));
        placement.append(appendMedia, atPlayhead);
        bin.append(placement);
      }

      const preview = element("section", "panel vme-preview-panel");
      const rendered = renderedVideoPreview(shared.loaded, shared.renderedOperation);
      const showingLive = shared.previewMode === "live";
      const showingRender = shared.previewMode === "rendered" && rendered !== null;
      if (showingRender) preview.classList.add("vme-preview-composed");
      const previewItem = showingLive ? null : showingRender ? rendered : selectedMedia;
      local.previewKind = showingRender ? "rendered" : "source";
      local.previewStale = showingRender && rendered.stale;
      const previewHeading = element("div", "creator-section-heading");
      // A concise label stays visible; the full explanation is one keyboard press away.
      // A stale render keeps its whole warning in view.
      const staleRender = showingRender && rendered.stale;
      const previewHelp = staleRender ? null : helpDisclosure("preview",
        showingLive ? "Live edit preview" : showingRender ? "Saved render" : "Original media",
        [showingLive
          ? "Use Rendered to verify the final layered composition and effects."
          : showingRender
          ? "Includes effects, layers and audio. Playback follows the timeline."
          : "Complete a render, then choose Rendered to see the edited video."]);
      const previewTitle = element("div", "vme-heading-title");
      previewTitle.append(element("h3", "", showingLive ? "Timeline preview" : showingRender ? "Rendered preview" : "Source preview"));
      if (previewHelp) previewTitle.append(previewHelp.toggle);
      previewHeading.append(previewTitle);
      const previewChoices = element("div", "creator-actions");
      previewChoices.setAttribute("role", "group");
      previewChoices.setAttribute("aria-label", "Preview mode");
      for (const [mode, label] of [["live", "Timeline"], ["source", "Source"], ["rendered", "Rendered"]]) {
        const selected = (showingLive ? "live" : showingRender ? "rendered" : "source") === mode;
        const choice = button(label, selected ? "button primary" : "button secondary");
        choice.setAttribute("aria-pressed", String(selected));
        choice.disabled = mode === "rendered" && !rendered;
        if (choice.disabled) choice.title = "Complete a render or refresh a saved render's status first.";
        choice.addEventListener("click", () => { shared.previewMode = mode; draw(); });
        previewChoices.append(choice);
      }
      const renderControls = button("Render controls", "button tertiary");
      renderControls.addEventListener("click", () => {
        local.inspector = "render"; draw();
        deps.panel().querySelector('[aria-label="Render ID"]')?.scrollIntoView({ block: "center" });
      });
      previewChoices.append(renderControls);
      previewHeading.append(previewChoices);
      if (previewItem?.display_name) previewHeading.append(element("small", "", previewItem.display_name));
      if (previewItem) {
        const mediaOpen = button("Open in Media", "button secondary");
        mediaOpen.addEventListener("click", () => {
          deps.setSelectedArtifactId(previewItem.artifact_id);
          deps.navigate("media", "player");
        });
        previewHeading.append(mediaOpen);
      }
      preview.append(previewHeading, previewHelp ? previewHelp.body : element("p", "inline-notice",
        "Earlier revision. Current edits are not shown; playback is separate from the current timeline."));
      const liveKey = `${loadedAnchor()}|${shared.previewRenderContract}|${project.output.width}x${project.output.height}`;
      if (local.livePreview && (!showingLive || local.livePreview.key !== liveKey)) {
        local.livePreview.player.destroy();
        local.livePreview = null;
      }
      if (showingLive) {
        try {
          if (!local.livePreview) {
            local.livePreview = mountLivePreview({ project, contract: shared.previewRenderContract,
              artifactClient: deps.artifactClient, position: shared.playheadSeconds,
              onPosition: (position) => seekPreview(position, { syncMedia: false }) });
            local.livePreview.key = liveKey;
          }
          // Re-attached within this task, so playing media keeps playing.
          preview.append(local.livePreview.root);
        } catch (error) {
          local.livePreview = null;
          preview.append(element("p", "inline-error", error.message || "Timeline preview is unavailable."));
        }
      } else preview.append(previewMedia(deps, previewItem, {
        onMedia: (media) => {
          if (
            typeof globalThis.HTMLMediaElement !== "function" ||
            !(media instanceof globalThis.HTMLMediaElement)
          ) return;
          local.previewMedia = media;
          const selectedTimelineClip = project.timeline.clips.find((item) => item.id === shared.selectedClipId) ?? null;
          media.addEventListener("loadedmetadata", () => {
            if (!showingRender && previewItem?.media_id && Number.isFinite(media.duration) && media.duration > 0) {
              shared.mediaDurations.set(previewItem.artifact_id, media.duration);
            }
            if (local.previewMedia === media) seekPreview(shared.playheadSeconds);
          }, { once: true });
          media.addEventListener("timeupdate", () => {
            if (local.previewMedia !== media) return;
            if (local.previewStale) return;
            if (showingRender) { seekPreview(media.currentTime, { syncMedia: false }); return; }
            const timelineStart = finiteTimelineNumber(selectedTimelineClip?.timeline_start ?? selectedTimelineClip?.start_at, 0);
            const sourceStart = finiteTimelineNumber(selectedTimelineClip?.in_time ?? selectedTimelineClip?.start, 0);
            seekPreview(timelineStart + Math.max(0, media.currentTime - sourceStart), { syncMedia: false });
          });
        }
      }));
      upper.append(bin, preview);
      stack.append(upper);

      ensureWaveforms(project);
      const timelinePanel = element("section", "panel vme-timeline-panel");
      const timelineHeading = element("div", "creator-section-heading");
      // The two slider tips also describe their sliders, so screen readers get them while collapsed.
      const playheadTip = element("p", "", "Playhead: click a rail, set an exact value with the slider, or scrub the native preview.");
      playheadTip.id = "vme-tip-playhead";
      const zoomTip = element("p", "", "Timeline zoom: Fit shows the complete timeline; zoom adds horizontal editing precision.");
      zoomTip.id = "vme-tip-zoom";
      const tips = helpDisclosure("timeline", "Editing tips", [
        playheadTip,
        zoomTip,
        "Drag media onto a layer to place it. Ctrl/Shift-click selects clips to move or delete together. Drag a selected clip to move the group (the edit mode decides what happens to clips underneath) and edges to trim (Alt: no snapping). S splits at the playhead, Delete removes, arrows nudge, Ctrl+Z undoes."
      ]);
      const timelineTitle = element("div", "vme-heading-title");
      timelineTitle.append(element("h3", "", "Timeline"), tips.toggle);
      timelineHeading.append(timelineTitle);
      const eventAction = button("Timeline history", "button secondary");
      eventAction.disabled = local.busy;
      eventAction.addEventListener("click", () => run("VME timeline events", (signal) => deps.client.timelineEvents(shared.loaded.selector, {
        afterCursor: 0,
        limit: 200,
        generation: shared.timelineGeneration,
        signal
      }), (value) => { shared.timelineEvents = value; }));
      timelineHeading.append(eventAction);
      const transport = element("div", "vme-timeline-toolbar");
      const playheadField = field("Playhead");
      const playhead = input("range");
      playhead.setAttribute("aria-describedby", playheadTip.id);
      playhead.min = "0";
      playhead.max = String(timelineExtent(project));
      playhead.step = String(Math.max(0.001, 1 / Math.max(1, Number(project.output.fps) || 30)));
      playhead.value = String(clampTimelinePosition(shared.playheadSeconds, timelineExtent(project)));
      playhead.dataset.vmePlayheadInput = "1";
      playhead.disabled = local.busy;
      playhead.addEventListener("input", () => seekPreview(Number(playhead.value)));
      const readout = element("code", "vme-playhead-readout", `${shared.playheadSeconds.toFixed(2)}s / ${timelineExtent(project).toFixed(2)}s`);
      readout.dataset.vmePlayheadReadout = "1";
      playheadField.append(playhead, readout);
      const zoomField = field("Timeline zoom");
      const zoom = input("range");
      zoom.setAttribute("aria-describedby", zoomTip.id);
      zoom.min = String(TIMELINE_ZOOM_MIN);
      zoom.max = String(TIMELINE_ZOOM_MAX);
      zoom.step = "0.25";
      zoom.value = String(shared.timelineZoom);
      zoom.disabled = local.busy;
      zoom.addEventListener("change", () => {
        shared.timelineZoom = Number(zoom.value);
        draw();
      });
      const fit = button("Fit", "button secondary");
      fit.disabled = local.busy || shared.timelineZoom === 1;
      fit.addEventListener("click", () => { shared.timelineZoom = 1; draw(); });
      zoomField.append(zoom, fit);
      const history = editHistory();
      const editTools = element("div", "vme-edit-tools");
      editTools.setAttribute("role", "toolbar");
      editTools.setAttribute("aria-label", "Timeline editing");
      const tool = (label, title, enabled, action) => {
        const control = button(label, "button secondary");
        control.title = title;
        control.disabled = local.busy || !enabled;
        control.addEventListener("click", action);
        editTools.append(control);
      };
      const hasClip = Boolean(selectedTimelineClip());
      tool("Undo", history.canUndo ? `Undo ${history.undoLabel.toLowerCase()} (Ctrl+Z)` : "Nothing to undo", history.canUndo, () => stepHistory("undo"));
      tool("Redo", history.canRedo ? `Redo ${history.redoLabel.toLowerCase()} (Ctrl+Shift+Z)` : "Nothing to redo", history.canRedo, () => stepHistory("redo"));
      const modes = element("div", "vme-edit-modes");
      modes.setAttribute("role", "group");
      modes.setAttribute("aria-label", "Timeline edit mode");
      const modeHelp = {
        overwrite: "Moved clips replace what they cover on the layer",
        insert: "Moved clips push later clips on the layer to the right",
        free: "Moved clips slide to the next free gap"
      };
      for (const [mode, label] of EDIT_MODES) {
        const choice = button(label, shared.editMode === mode ? "button primary" : "button secondary");
        choice.setAttribute("aria-pressed", String(shared.editMode === mode));
        choice.title = modeHelp[mode];
        choice.addEventListener("click", () => { shared.editMode = mode; draw(); });
        modes.append(choice);
      }
      editTools.append(modes);
      tool("Split", "Split the selected clip at the playhead (S)", hasClip, splitSelected);
      tool("Delete", "Delete the selected clip (Delete)", hasClip, deleteSelected);
      // The four add actions share one "+ Add" menu so the toolbar fits on one row.
      // Labels, titles, disabled rules and actions are unchanged; the menu closes after
      // an action, on Escape (focus returns to "+ Add"), or when focus leaves it.
      const addMenu = element("details", "vme-add-menu");
      addMenu.open = local.addMenuOpen;
      // Re-renders replace this element; events from a detached copy must not close the new one.
      addMenu.addEventListener("toggle", () => { if (addMenu.isConnected) local.addMenuOpen = addMenu.open; });
      const addSummary = element("summary", "button secondary", "+ Add");
      addSummary.title = "Add a text clip or a layer";
      // Record the user's toggle at once; the toggle event is async and a re-render may come first.
      addSummary.addEventListener("click", () => { local.addMenuOpen = !addMenu.open; });
      const addItems = element("div", "vme-add-menu-items");
      addItems.setAttribute("role", "group");
      addItems.setAttribute("aria-label", "Add to timeline");
      const closeAddMenu = () => { addMenu.open = false; local.addMenuOpen = false; };
      const addTool = (label, title, action) => {
        const control = button(label, "button secondary");
        control.title = title;
        control.disabled = local.busy;
        control.addEventListener("click", () => { closeAddMenu(); action(); });
        addItems.append(control);
      };
      addTool("+ Text clip", "Add a text clip at the playhead", () => {
        try {
          const command = addTextClipCommand(shared.loaded.project, shared.playheadSeconds, () => deps.makeIdentity("clip"));
          const added = (command.type === "compound" ? command.commands.at(-1) : command).clip.id;
          directEdit(command, "Add text clip", () => { shared.selectedClipId = added; local.inspector = "clip"; });
        } catch (error) { local.error = error; draw(); }
      });
      addTool("+ Video layer", "Add a video/image layer", () => addLayer("video"));
      addTool("+ Audio layer", "Add an audio layer", () => addLayer("audio"));
      addTool("+ Text layer", "Add a text layer", () => addLayer("text"));
      addMenu.addEventListener("keydown", (event) => {
        if (event.key !== "Escape" || !addMenu.open) return;
        event.preventDefault();
        event.stopPropagation();
        closeAddMenu();
        addSummary.focus();
      });
      local.addMenuElement = addMenu;
      addMenu.addEventListener("focusout", (event) => {
        const destination = event.relatedTarget;
        if (addMenu.contains(destination)) return;
        // Checked one tick later against the current copy: most toolbar actions re-render.
        setTimeout(() => {
          // A re-render that removed this focused copy sends focus nowhere: keep the menu
          // and, if focus is otherwise lost, move it to the new copy's "+ Add".
          if (!destination && !addMenu.isConnected) {
            const active = globalThis.document?.activeElement;
            if (!active || active === globalThis.document.body) local.addMenuElement?.querySelector(":scope > summary")?.focus();
            return;
          }
          const menu = local.addMenuElement;
          if (menu?.isConnected && menu.open && !menu.contains(globalThis.document?.activeElement)) {
            menu.open = false;
            local.addMenuOpen = false;
          }
        }, 0);
      });
      addMenu.append(addSummary, addItems);
      editTools.append(addMenu);
      tool("Clear", "Remove every clip on unlocked layers (undoable)", shared.loaded.project.timeline.clips.length > 0, () => {
        const command = clearTimelineCommand(shared.loaded.project);
        if (!command) { local.error = new TypeError("Every clip is on a locked layer."); draw(); return; }
        const count = command.type === "compound" ? command.commands.length : 1;
        if (!globalThis.confirm?.(`Remove ${count} clip${count === 1 ? "" : "s"} from the timeline? You can undo this.`)) return;
        directEdit(command, "Clear timeline", () => { shared.selectedClipId = null; });
      });
      transport.append(playheadField, zoomField, editTools);
      timelinePanel.tabIndex = 0;
      timelinePanel.setAttribute("aria-keyshortcuts", "Control+Z Control+Shift+Z Delete S ArrowLeft ArrowRight");
      timelinePanel.addEventListener("keydown", timelineKeydown);
      timelinePanel.append(timelineHeading, tips.body, transport, timelineView(project, {
        selectedClipId: shared.selectedClipId,
        selectedClipIds: shared.selectedClipIds,
        playheadSeconds: shared.playheadSeconds,
        zoom: shared.timelineZoom,
        onSelect: (clipId, event = null) => {
          if (event && (event.ctrlKey || event.metaKey || event.shiftKey) && shared.selectedClipId) {
            shared.selectedClipIds = event.shiftKey
              ? rangeSelection(project, shared.selectedClipId, clipId)
              : toggleSelection(shared.selectedClipIds, shared.selectedClipId, clipId);
            draw();
            return;
          }
          shared.selectedClipIds = new Set();
          const clip = project.timeline.clips.find((item) => item.id === clipId);
          shared.selectedClipId = clipId;
          shared.selectedMediaId = clip?.media_id ?? null;
          shared.playheadSeconds = finiteTimelineNumber(clip?.timeline_start ?? clip?.start_at, shared.playheadSeconds);
          local.inspector = "clip";
          draw();
        },
        onSeek: seekPreview,
        busy: local.busy,
        layerPanel: shared.layerPanel ?? null,
        onLayer: layerAction,
        onLayerSetting: layerSetting,
        onMediaDrop: (mediaIds, track, start) => placeMedia(mediaIds, { start, track }),
        layerEffects: layerEffectEditors,
        waveformFor: (clip) => waveformForClip(project, clip),
        onMove: (command) => {
          shared.selectedClipId = command.clip_id;
          const clip = project.timeline.clips.find((item) => item.id === command.clip_id);
          try {
            directEdit(clip ? editModeGroupMoveCommand(project, clip, shared.selectedClipIds,
              command.timeline_start, command.track, shared.editMode, () => deps.makeIdentity("clip")) : command,
              shared.selectedClipIds.has(clip?.id) && shared.selectedClipIds.size > 1 ? "Move selection" : "Move clip");
          } catch (error) {
            local.error = error;
            draw();
          }
        },
        onTrim: (clip, edge, time) => {
          // Extend into hidden source only when its real length is known;
          // otherwise the end may shrink but never grow past its out-point.
          const known = shared.mediaDurations.get(project.media_bin.find((item) => item.media_id === clip.media_id)?.artifact_id);
          const sourceDuration = known ?? (typeof clip.out_time === "number" ? clip.out_time : null);
          try {
            directEdit(trimCommand(clip, edge, time, { sourceDuration }),
              edge === "start" ? "Trim start" : "Trim end");
          } catch (error) {
            local.error = error;
            draw();
          }
        }
      }));
      local.backgroundPanel = createBackgroundInspector({ project, state: local.backgroundState,
        busy: local.busy, onPrepare: prepareTimelineCommand });
      timelinePanel.append(local.backgroundPanel.element);
      local.backgroundBeatPanel = createBackgroundBeatInspector({ project, state: local.backgroundBeatState,
        busy: local.busy, onPrepare: prepareTimelineCommand });
      timelinePanel.append(local.backgroundBeatPanel.element);
      timelinePanel.append(createBeatToolsPanel({
        project, projectKey: selectorKey(shared.loaded.selector), state: local.beatToolsState, busy: local.busy,
        playhead: shared.playheadSeconds, selectedClip: selectedTimelineClip(),
        visualMediaCount: pickedMediaItems(project).filter((item) => ["image", "video"].includes(mediaClipType(item))).length,
        makeClipId: () => deps.makeIdentity("clip"),
        onSeek: seekPreview,
        onEdit: directEdit,
        onMontage: montageMedia, projectVersion: loadedAnchor(), onLoadBeats: loadBeatMarkers, onSourceChange: draw
      }));
      stack.append(timelinePanel);

      const lower = element("div", "vme-editor-lower");
      const inspector = element("section", "panel vme-inspector");
      const inspectorTabs = element("div", "creator-local-tabs");
      [
        ["clip", "Selection"], ["command", "Command"], ["import", "Import"],
        ["production", "Production"], ["json", "JSON Studio"], ["render", "Render"]
      ].forEach(([id, label]) => {
        const control = button(label, "creator-local-tab");
        control.setAttribute("aria-selected", String(local.inspector === id));
        control.addEventListener("click", () => {
          if (id === "import") showImportInspector();
          else { local.inspector = id; draw(); }
        });
        inspectorTabs.append(control);
      });
      inspector.append(inspectorTabs);

      if (local.inspector === "clip") {
        inspector.append(element("span", "panel-kicker", "SELECTED CLIP"));
        if (selectedClip) {
          const visualClip = ["video", "image"].includes(selectedClip.type);
          const clipDraft = {
            timeline_start: finiteTimelineNumber(selectedClip.timeline_start ?? selectedClip.start_at, 0),
            in_time: finiteTimelineNumber(selectedClip.in_time ?? selectedClip.start, 0),
            // The real length, whether the clip is timed by out_time or duration.
            duration: Math.max(0.001, clipTiming(selectedClip).duration || finiteTimelineNumber(selectedClip.duration, 5)),
            opacity: finiteTimelineNumber(selectedClip.opacity, 1),
            blend_mode: String(selectedClip.blend_mode ?? "normal").toLowerCase(),
            volume: finiteTimelineNumber(selectedClip.volume, 1),
            track: selectedClip.track
          };
          const editGrid = element("div", "creator-form-grid two");
          const numericDraft = (label, key, minimum, maximum = null, step = "any") => {
            const shell = field(label);
            const control = input("number");
            control.value = String(clipDraft[key]);
            control.min = String(minimum);
            if (maximum !== null) control.max = String(maximum);
            control.step = String(step);
            control.disabled = local.busy;
            control.addEventListener("input", () => {
              const value = Number(control.value);
              if (Number.isFinite(value)) clipDraft[key] = value;
            });
            shell.append(control);
            return shell;
          };
          const trackField = field("Track", "Changing track and time prepares one atomic compound edit.");
          const track = element("select", "creator-input");
          project.timeline.tracks.forEach((item) => {
            const option = new Option(`${item.track} · ${readable(item.type)} · ${item.name || "Unnamed"}`, String(item.track));
            option.selected = item.track === clipDraft.track;
            track.append(option);
          });
          track.disabled = local.busy;
          track.addEventListener("change", () => { clipDraft.track = Number(track.value); });
          trackField.append(track);
          editGrid.append(
            trackField,
            numericDraft("Timeline start (seconds)", "timeline_start", 0),
            numericDraft("Source in (seconds)", "in_time", 0),
            numericDraft("Duration / trim out (seconds)", "duration", 0.001),
            numericDraft("Opacity", "opacity", 0, 1, 0.01),
            numericDraft("Volume", "volume", 0, 4, 0.01)
          );
          if (visualClip) {
            const blendField = field("Blend mode", "Combine this clip with layers below. Color-keyed areas stay transparent.");
            const blend = element("select", "creator-input");
            blend.setAttribute("aria-label", "Blend mode");
            for (const mode of CLIP_BLEND_MODES) blend.append(new Option(readable(mode), mode));
            if (!CLIP_BLEND_MODES.includes(clipDraft.blend_mode)) {
              blend.append(new Option(`Unsupported saved mode: ${clipDraft.blend_mode.slice(0, 64)}`, clipDraft.blend_mode));
            }
            blend.value = clipDraft.blend_mode;
            blend.disabled = local.busy;
            blend.addEventListener("change", () => {
              clipDraft.blend_mode = blend.value;
              edit.disabled = !CLIP_BLEND_MODES.includes(clipDraft.blend_mode);
            });
            blendField.append(blend);
            editGrid.append(blendField);
          }
          const pre = resultPanel("Clip data", selectedClip);
          const edit = button("Prepare clip changes", "button primary");
          edit.disabled = visualClip && !CLIP_BLEND_MODES.includes(clipDraft.blend_mode);
          edit.addEventListener("click", () => {
            const move = clipMoveCommand(selectedClip, clipDraft.timeline_start, clipDraft.track);
            const update = {
              type: "update_clip",
              clip_id: selectedClip.id,
              patch: {
                in_time: clipDraft.in_time,
                // out_time wins over duration in the compiler and preview.
                ...(typeof selectedClip.out_time === "number" && Number.isFinite(selectedClip.out_time)
                  ? { out_time: Math.round((clipDraft.in_time + clipDraft.duration) * 1e6) / 1e6 }
                  : { duration: clipDraft.duration }),
                opacity: clipDraft.opacity,
                volume: clipDraft.volume,
                ...(visualClip ? { blend_mode: clipDraft.blend_mode } : {})
              }
            };
            prepareTimelineCommand({ type: "compound", commands: [move, update] }, { selectClipId: selectedClip.id });
          });
          const seek = button("Seek to clip", "button secondary");
          seek.addEventListener("click", () => seekPreview(clipDraft.timeline_start));
          const remove = button("Review clip removal", "button danger");
          remove.addEventListener("click", () => prepareTimelineCommand({ type: "remove_clip", clip_id: selectedClip.id }, { selectClipId: selectedClip.id }));
          const actions = element("div", "creator-actions");
          actions.append(edit, seek, remove);
          inspector.append(editGrid, actions);
          if (["video", "image"].includes(selectedClip.type)) {
            inspector.append(createMotionPresetPanel({ clip: selectedClip, busy: local.busy, onApply: (command, label) => {
              if (isClipLocked(project, selectedClip)) throw new TypeError("That clip's layer is locked. Unlock the layer to edit it.");
              directEdit(command, label);
            }, selectionCount: shared.selectedClipIds.size, onApplyTransform: (scope) => {
              const locked = new Set(project.timeline.tracks.filter((track) => layerMix(track).locked).map((track) => track.track));
              const targets = scope === "selected" ? [...shared.selectedClipIds]
                : project.timeline.clips.filter((item) => item.track === selectedClip.track).map((item) => item.id);
              const command = applyTransformCommand(project, selectedClip, targets, locked);
              if (!command) throw new TypeError("Those clips already use this transform, or none can change.");
              return command;
            } }));
          }
          if (selectedClip.type === "text") {
            inspector.append(createTextStyleInspector({ clip: selectedClip, busy: local.busy, onApply: (command, label = "Edit text") => {
              if (isClipLocked(project, selectedClip)) throw new TypeError("That clip's layer is locked. Unlock the layer to edit it.");
              directEdit(command, label);
            } }));
          }
          if (!["audio", "text"].includes(selectedClip.type)) {
            if (!local.transformDrafts.has(selectedClip.id)) local.transformDrafts.set(selectedClip.id, {});
            local.transformPanel = createClipTransformInspector({ clip: selectedClip, state: local.transformDrafts.get(selectedClip.id),
              busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
            inspector.append(local.transformPanel.element);
            if (!local.fadeDrafts.has(selectedClip.id)) local.fadeDrafts.set(selectedClip.id, {});
            local.fadePanel = createClipFadeInspector({ clip: selectedClip, state: local.fadeDrafts.get(selectedClip.id),
              busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
            inspector.append(local.fadePanel.element);
            inspector.append(createEffectClipboardRow({
              owner: selectedClip, clipboard: shared.effectClipboard, busy: local.busy, onCopy: copyEffects,
              onPaste: () => {
                try {
                  if (isClipLocked(project, selectedClip)) throw new TypeError("That clip's layer is locked. Unlock the layer to edit it.");
                  const command = pasteClipEffectsCommand(selectedClip, shared.effectClipboard);
                  if (command) directEdit(command, "Paste effects");
                } catch (error) { local.error = error; draw(); }
              }
            }));
            if (!local.textureDrafts.has(selectedClip.id)) local.textureDrafts.set(selectedClip.id, {});
            local.texturePanel = createTextureEffectInspector({ clip: selectedClip, state: local.textureDrafts.get(selectedClip.id),
              busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
            inspector.append(local.texturePanel.element);
            if (!local.flashDrafts.has(selectedClip.id)) local.flashDrafts.set(selectedClip.id, {});
            local.flashPanel = createLightFlashInspector({ clip: selectedClip, state: local.flashDrafts.get(selectedClip.id),
              busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
            inspector.append(local.flashPanel.element);
            if (!local.keyColorDrafts.has(selectedClip.id)) local.keyColorDrafts.set(selectedClip.id, {});
            local.keyColorPanel = createKeyColorInspector({ clip: selectedClip, state: local.keyColorDrafts.get(selectedClip.id),
              busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
            inspector.append(local.keyColorPanel.element);
            if (!local.animationDrafts.has(selectedClip.id)) local.animationDrafts.set(selectedClip.id, {});
            local.animationPanel = createEffectAnimationInspector({ clip: selectedClip, state: local.animationDrafts.get(selectedClip.id),
              busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
            inspector.append(local.animationPanel.element);
          }
          if (["video", "image", "text"].includes(selectedClip.type)) {
            if (!local.beatDrafts.has(selectedClip.id)) local.beatDrafts.set(selectedClip.id, {});
            local.beatPanel = createManualBeatInspector({ clip: selectedClip, project, state: local.beatDrafts.get(selectedClip.id),
              busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
            inspector.append(local.beatPanel.element);
            local.trackBeatPanel = createTrackBeatInspector({ project, state: local.trackBeatState,
              busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
            inspector.append(local.trackBeatPanel.element);
          }
          if (!local.curveDrafts.has(selectedClip.id)) local.curveDrafts.set(selectedClip.id, {});
          local.curvePanel = createClipCurveEditor({ clip: selectedClip, state: local.curveDrafts.get(selectedClip.id),
            busy: local.busy, onPrepare: command => prepareTimelineCommand(command, { selectClipId: selectedClip.id }) });
          inspector.append(local.curvePanel.element);
          inspector.append(pre);
        } else inspector.append(element("p", "creator-empty-copy", "Select a clip on the timeline."));
      } else if (local.inspector === "command") {
        inspector.append(element("span", "panel-kicker", "TIMELINE EDIT"));
        const typeField = field("Command", `All ${deps.limits.timelineCommandTypes.length} exact command types have guided controls. Advanced donor dictionaries remain available below without truncation.`);
        const typeSelect = element("select", "creator-input");
        deps.limits.timelineCommandTypes.forEach((type) => typeSelect.append(new Option(readable(type), type)));
        let currentType = "set_output";
        let currentCommand;
        try {
          currentCommand = parsedCommand();
          currentType = currentCommand.type;
          if (Object.keys(currentCommand).length === 1) {
            currentCommand = timelineCommandTemplate(currentType, project, {
              selectedMediaId: shared.selectedMediaId,
              selectedClipId: shared.selectedClipId,
              selectedArtifactId: selectedLibraryArtifactId
            });
            shared.timelineCommandText = JSON.stringify(currentCommand, null, 2);
          }
        } catch (_error) {
          currentCommand = timelineCommandTemplate("set_output", project, {
            selectedMediaId: shared.selectedMediaId,
            selectedClipId: shared.selectedClipId,
            selectedArtifactId: selectedLibraryArtifactId
          });
          currentType = "set_output";
          shared.timelineCommandText = JSON.stringify(currentCommand, null, 2);
        }
        typeSelect.value = currentType;
        typeSelect.addEventListener("change", () => {
          shared.timelineCommandText = JSON.stringify(timelineCommandTemplate(typeSelect.value, project, {
            selectedMediaId: shared.selectedMediaId,
            selectedClipId: shared.selectedClipId,
            selectedArtifactId: selectedLibraryArtifactId
          }), null, 2);
          shared.timelinePreview = null;
          shared.timelinePreviewSignature = null;
          draw();
        });
        typeField.append(typeSelect);
        let command = null;
        let apply = null;
        const guided = renderGuidedTimelineCommand(currentCommand, project, (next) => {
          shared.timelineCommandText = JSON.stringify(next, null, 2);
          shared.timelinePreview = null;
          shared.timelinePreviewSignature = null;
          if (command) command.value = shared.timelineCommandText;
          if (apply) apply.disabled = true;
          invalidateImportReview();
        }, shared.renderCapabilities?.runtime?.encoding_capabilities);
        const raw = element("details", "vme-guided-advanced");
        raw.open = local.expertCommandOpen;
        local.expertCommandPanel = raw;
        raw.addEventListener("toggle", () => { if (raw.isConnected) local.expertCommandOpen = raw.open; });
        raw.append(element("summary", "", "Expert command JSON"));
        const commandField = field("Exact command JSON", "Preview is required before apply; stale revisions are rejected by the one project authority.");
        command = element("textarea", "creator-input creator-code-editor");
        command.rows = 16;
        command.spellcheck = false;
        command.value = shared.timelineCommandText;
        command.disabled = local.busy;
        command.addEventListener("input", () => {
          shared.timelineCommandText = command.value;
          shared.timelinePreview = null;
          shared.timelinePreviewSignature = null;
          if (apply) apply.disabled = true;
          invalidateImportReview();
        });
        commandField.append(command);
        raw.append(commandField);
        const actions = element("div", "creator-actions");
        const previewAction = button(local.busy ? "Working…" : "Preview command", "button secondary");
        apply = button("Apply command", "button primary");
        previewAction.disabled = local.busy;
        apply.disabled = local.busy || shared.timelinePreview === null;
        previewAction.addEventListener("click", previewCommand);
        apply.addEventListener("click", applyCommand);
        actions.append(previewAction, apply);
        inspector.append(typeField, guided, raw, actions);
        if (shared.timelinePreview) inspector.append(resultPanel("COMMAND PREVIEW", shared.timelinePreview));
      } else if (local.inspector === "import") {
        inspector.append(
          element("span", "panel-kicker", "IMPORT"),
          element("p", "inline-notice", "Add a media file or subtitles to this project.")
        );
        const relink=createDonorRelinkPanel({project,busy:local.busy,onRelink:command=>directEdit(command,"Relink imported media")});
        if(relink)inspector.append(relink);
        const ingress = element("section", "vme-import-section");
        ingress.append(element("h3", "", "Import a media file"));
        const ingressContract = shared.timelineCapabilities.media_ingress;
        const fileField = field(
          "Media file",
          shared.uploadCapabilities
            ? `Audio, image, or video · up to ${(shared.uploadCapabilities.maximum_file_bytes / 1048576).toLocaleString()} MiB`
            : `Audio, image, or video · up to ${(ingressContract.maximum_decoded_bytes / 1048576).toLocaleString(undefined, { maximumFractionDigits: 2 })} MiB directly; checking larger-file limit`
        );
        const formats = element("details", "vme-import-section");
        formats.append(
          element("summary", "", "Supported formats"),
          element("p", "creator-field-help", ingressContract.allowed_media_types.join(", "))
        );
        const file = input("file");
        file.className = "creator-input";
        file.accept = ingressContract.allowed_media_types.join(",");
        file.disabled = local.busy || (shared.mediaUpload !== null && shared.mediaUpload.file !== null);
        const selectedFile = element("code", "", shared.ingressFile
          ? `${shared.ingressFile.name} · ${shared.ingressFile.size.toLocaleString()} bytes` : "");
        selectedFile.hidden = shared.ingressFile === null;
        file.addEventListener("change", () => {
          shared.ingressFile = file.files?.[0] ?? null;
          const hadError = Boolean(local.error);
          local.error = null;
          if (hadError) { draw(); return; }
          selectedFile.textContent = shared.ingressFile
            ? `${shared.ingressFile.name} · ${shared.ingressFile.size.toLocaleString()} bytes` : "";
          selectedFile.hidden = shared.ingressFile === null;
          ingest.disabled = local.busy || shared.ingressFile === null;
        });
        fileField.append(file, selectedFile);
        const ingest = button(local.busy ? "Importing…" : "Import file", "button primary");
        ingest.disabled = local.busy || shared.ingressFile === null;
        ingest.addEventListener("click", ingestMedia);
        ingress.append(fileField, formats, ingest);
        if (shared.mediaUpload && shared.mediaUpload.file === null) {
          ingress.append(element("p", "inline-notice", shared.mediaUpload.projectKey === selectorKey(shared.loaded.selector)
            ? `Choose ${shared.mediaUpload.fileName} again to resume the saved upload.`
            : `The saved upload belongs to ${shared.mediaUpload.projectKey}. Open that project or discard it.`));
        }
        if (shared.mediaUploadRecoveryError) {
          ingress.append(element("p", "inline-error", shared.mediaUploadRecoveryError));
          const clearSaved = button("Clear saved record", "button secondary");
          clearSaved.addEventListener("click", () => {
            try {
              saveMediaUpload(globalThis.localStorage, null);
              shared.mediaUploadRecoveryError = null;
            } catch (error) { local.error = error; }
            draw();
          });
          ingress.append(clearSaved);
        }
        if (local.uploadProgress) {
          const progress = element("p", "inline-notice", local.uploadProgress);
          progress.dataset.vmeUploadProgress = "";
          ingress.append(progress);
        }
        if (local.busy && shared.mediaUpload) {
          const stop = button("Stop upload", "button secondary");
          stop.addEventListener("click", () => {
            lifecycle.cancel();
            local.busy = false;
            local.uploadProgress = "Upload paused. Select Import file to resume.";
            draw();
          });
          ingress.append(stop);
        } else if (!local.busy && shared.mediaUpload) {
          const discard = button("Discard upload", "button secondary");
          discard.addEventListener("click", () => run("VME upload discard", async (signal) => {
            return uploadAction({ action: "abort", upload_id: shared.mediaUpload.uploadId }, signal);
          }, () => {
            saveMediaUpload(globalThis.localStorage, null);
            shared.mediaUpload = null;
            shared.ingressFile = null;
            local.uploadProgress = null;
          }));
          ingress.append(discard);
        }

        const subtitles = element("details", "vme-import-section");
        subtitles.open = shared.subtitlePlacementOpen === true;
        subtitles.append(element("summary", "", "Subtitle placement"));
        subtitles.addEventListener("toggle", () => {
          if (subtitles.isConnected) shared.subtitlePlacementOpen = subtitles.open;
        });
        subtitles.append(element("p", "creator-field-help", "Used for SRT import and audio transcription."));
        const srtField = field("SRT text", `Maximum ${shared.timelineCapabilities.subtitle_import.maximum_srt_utf8_bytes.toLocaleString()} UTF-8 bytes.`);
        const srt = element("textarea", "creator-input creator-code-editor");
        let importAction = null;
        srt.rows = 5;
        srt.spellcheck = false;
        srt.placeholder = "1\n00:00:00,000 --> 00:00:03,000\nOpening title";
        srt.value = shared.subtitleText;
        srt.disabled = local.busy;
        srt.addEventListener("input", () => {
          shared.subtitleText = srt.value;
          if (importAction) importAction.disabled = local.busy || !shared.subtitleText.trim();
        });
        srtField.append(srt);
        const subtitleGrid = element("div", "creator-form-grid two");
        const trackField = field("Text track");
        const track = element("select", "creator-input");
        const textTracks = project.timeline.tracks.filter((item) => item.type === "text");
        const trackOptions = textTracks.length ? textTracks : [{ track: 2, name: "Create / use text track 2" }];
        trackOptions.forEach((item) => track.append(new Option(`${item.track} · ${item.name || "Text"}`, String(item.track))));
        if (!trackOptions.some(item => item.track === shared.subtitleTrack)) shared.subtitleTrack = trackOptions[0].track;
        track.value = String(shared.subtitleTrack);
        track.disabled = local.busy;
        track.addEventListener("change", () => { shared.subtitleTrack = Number(track.value); });
        trackField.append(track);
        const offsetField = field("Start offset (seconds)", "Use a negative value to start earlier, or a positive value to start later.");
        const offset = input("number");
        offset.min = "-86400";
        offset.max = "86400";
        offset.step = "0.001";
        offset.value = String(shared.subtitleOffsetSeconds);
        offset.disabled = local.busy;
        offset.addEventListener("input", () => { shared.subtitleOffsetSeconds = Number(offset.value); });
        offsetField.append(offset);
        const replaceField = field("Existing text clips");
        const replaceRow = element("span", "creator-check");
        const replace = input("checkbox");
        replace.className = "creator-checkbox";
        replace.checked = shared.subtitleReplace;
        replace.disabled = local.busy;
        replace.addEventListener("change", () => { shared.subtitleReplace = replace.checked; });
        replaceRow.append(replace, document.createTextNode(" Replace existing clips on the target text track"));
        replaceField.append(replaceRow);
        subtitleGrid.append(trackField, offsetField, replaceField);
        importAction = button(local.busy ? "Working…" : "Import subtitle clips", "button primary");
        importAction.disabled = local.busy || !shared.subtitleText.trim();
        importAction.addEventListener("click", () => importSubtitles());
        subtitles.append(subtitleGrid);
        inspector.append(ingress, subtitles);
        inspector.append(createSubtitleTranscriptionInspector({
          loaded: shared.loaded, state: shared.subtitleTranscription, busy: local.busy,
          onSubmit: transcribeSubtitles,
          onCancel: local.transcriptionAttempt ? () => {
            lifecycle.suspend();
            lifecycle.resume();
            local.busy = false;
            local.transcriptionAttempt = null;
            local.error = new Error("Stopped waiting. The transcription may still finish; retry the saved request to recover its result.");
            draw();
          } : null,
          onEdit: () => {
            try {
              saveSubtitleTranscription(globalThis.localStorage, null);
              shared.subtitleTranscription.pending = null;
              shared.subtitleTranscription.recoveryError = null;
              shared.subtitleTranscription.lastResult = null;
              local.error = null;
            } catch (error) { local.error = error; }
            draw();
          }
        }));
        const srtPanel = element("details", "vme-import-section");
        srtPanel.open = shared.subtitleSrtOpen === true;
        srtPanel.append(element("summary", "", "Import SRT subtitles"));
        srtPanel.addEventListener("toggle", () => {
          if (srtPanel.isConnected) shared.subtitleSrtOpen = srtPanel.open;
        });
        srtPanel.append(srtField, importAction);
        const savedSrtField = field("Saved SRT artifact ID", "Use the captions artifact ID from a Speech result.");
        const savedSrt = input("text");
        savedSrt.className = "creator-input";
        savedSrt.placeholder = "sha256:...";
        savedSrt.value = shared.subtitleArtifactId;
        savedSrt.disabled = local.busy;
        const importSavedSrt = button("Import saved SRT", "button secondary");
        importSavedSrt.disabled = local.busy || !/^sha256:[0-9a-f]{64}$/u.test(shared.subtitleArtifactId.trim());
        savedSrt.addEventListener("input", () => {
          shared.subtitleArtifactId = savedSrt.value;
          importSavedSrt.disabled = local.busy || !/^sha256:[0-9a-f]{64}$/u.test(savedSrt.value.trim());
        });
        importSavedSrt.addEventListener("click", () => importSubtitles(true));
        savedSrtField.append(savedSrt);
        srtPanel.append(savedSrtField, importSavedSrt);
        inspector.append(srtPanel);
        const speechKey = selectorKey(shared.loaded.selector);
        if (!shared.timelineSpeechByProject.has(speechKey)) shared.timelineSpeechByProject.set(speechKey, {});
        local.speechBatchPanel = createTimelineSpeechPanel({ loaded: shared.loaded, selectedIds: shared.selectedClipIds,
          state: shared.timelineSpeechByProject.get(speechKey), client: deps.client, makeIdentity: deps.makeIdentity,
          readCatalog: options => new TTSClient(deps.applicationClient).readCatalog(options),
          onSaveDefaults: speech => run("Save project Speech defaults", signal => deps.client.projectAction({
            action: "replace", project: shared.loaded.selector, ...requestFields(shared.loaded),
            command_id: deps.makeIdentity("speech-defaults"), idempotency_key: deps.makeIdentity("speech-defaults-idempotency"),
            document: { ...shared.loaded.project, speech }
          }, { signal }), () => refreshProject()),
          onPlaced: receipt => {
            const history = editHistory();
            run("Load Speech placement", signal => deps.client.loadProject(shared.selector, { signal }), loaded => {
              shared.loaded = loaded; syncJsonDraft(loaded);
              if (loaded.change_token === receipt.change_token) history.record("Generate timeline Speech", receipt.inverse);
              else history.clear();
              history.anchor = loadedAnchor();
            });
          }
        });
        inspector.append(local.speechBatchPanel.element);
        const speechPanel = element("details", "vme-import-section");
        speechPanel.open = shared.speechPlacementOpen === true;
        speechPanel.append(element("summary", "", "Place Speech audio"));
        speechPanel.addEventListener("toggle", () => {
          if (speechPanel.isConnected) shared.speechPlacementOpen = speechPanel.open;
        });
        speechPanel.append(element("p", "creator-field-help", "Use saved Speech artifact IDs. Prepare the clip here, then preview and apply it in the command panel. Captions can be added as text clips above."));
        const speechFields = element("div", "creator-form-grid two");
        const speechIdentity = (label, key, help = "") => {
          const wrapper = field(label, help);
          const control = input("text");
          control.className = "creator-input";
          control.placeholder = "sha256:...";
          control.value = shared[key];
          control.disabled = local.busy;
          control.addEventListener("input", () => { shared[key] = control.value; });
          wrapper.append(control);
          return wrapper;
        };
        speechFields.append(
          speechIdentity("Audio artifact ID", "speechAudioArtifactId"),
          speechIdentity("Captions artifact ID", "speechCaptionsArtifactId", "Optional SRT sidecar"),
          speechIdentity("Timing artifact ID", "speechTimingArtifactId", "Optional timing sidecar")
        );
        const speechTrackField = field("Audio track");
        const speechTrack = element("select", "creator-input");
        const audioTracks = project.timeline.tracks.filter((item) => item.type === "audio");
        audioTracks.forEach((item) => speechTrack.append(new Option(`${item.track} · ${item.name || "Audio"}`, String(item.track))));
        if (!audioTracks.some((item) => item.track === shared.speechAudioTrack)) shared.speechAudioTrack = audioTracks[0]?.track ?? 1;
        speechTrack.value = String(shared.speechAudioTrack);
        speechTrack.disabled = local.busy || audioTracks.length === 0;
        speechTrack.addEventListener("change", () => { shared.speechAudioTrack = Number(speechTrack.value); });
        speechTrackField.append(speechTrack);
        const speechNumber = (label, key, minimum) => {
          const wrapper = field(label);
          const control = input("number");
          control.className = "creator-input";
          control.min = String(minimum);
          control.max = "86400";
          control.step = "0.001";
          control.value = String(shared[key]);
          control.disabled = local.busy;
          control.addEventListener("input", () => { shared[key] = Number(control.value); });
          wrapper.append(control);
          return wrapper;
        };
        speechFields.append(speechTrackField,
          speechNumber("Start (seconds)", "speechStartSeconds", 0),
          speechNumber("Duration (seconds)", "speechDurationSeconds", 0.001));
        const prepareSpeech = button("Prepare Speech clip", "button secondary");
        prepareSpeech.disabled = local.busy || audioTracks.length === 0;
        prepareSpeech.addEventListener("click", () => {
          const audioId = shared.speechAudioArtifactId.trim();
          const captionsId = shared.speechCaptionsArtifactId.trim();
          const timingId = shared.speechTimingArtifactId.trim();
          if (![audioId, captionsId, timingId].every((value, index) =>
            (index !== 0 && !value) || /^sha256:[0-9a-f]{64}$/u.test(value))) {
            local.error = new TypeError("Enter valid saved artifact IDs (sha256: followed by 64 lowercase hex characters).");
            draw();
            return;
          }
          if (!Number.isFinite(shared.speechStartSeconds) || shared.speechStartSeconds < 0 ||
              shared.speechStartSeconds > 86400 || !Number.isFinite(shared.speechDurationSeconds) ||
              shared.speechDurationSeconds <= 0 || shared.speechDurationSeconds > 86400) {
            local.error = new TypeError("Enter a nonnegative start and a positive duration.");
            draw();
            return;
          }
          const sidecars = { ...(captionsId ? { srt: captionsId } : {}),
            ...(timingId ? { timing: timingId } : {}) };
          shared.timelineCommandText = JSON.stringify({
            type: "insert_artifact_clip", artifact_id: audioId,
            media_id: `media-${audioId.slice(7, 27)}`, display_name: "Speech audio",
            clip: { id: deps.makeIdentity("clip-speech"), type: "audio",
              track: shared.speechAudioTrack, timeline_start: shared.speechStartSeconds,
              duration: shared.speechDurationSeconds,
              ...(Object.keys(sidecars).length ? { sidecars } : {}) }
          }, null, 2);
          shared.timelinePreview = null;
          shared.timelinePreviewSignature = null;
          local.error = null;
          local.inspector = "command";
          draw();
        });
        speechPanel.append(speechFields, prepareSpeech);
        inspector.append(speechPanel);
      } else if (local.inspector === "production") {
        inspector.append(
          element("span", "panel-kicker", "ARTIFACT-BASED PRODUCTION BUILDER"),
          element("p", "inline-notice", "Compose an editable named project from existing immutable Agent Rocko artifacts. Preview is effect-free; Create requires the unchanged reviewed production.")
        );
        const productionGrid = element("div", "creator-form-grid two");
        let createAction = null;
        const titleField = field("Production title");
        const title = input();
        title.maxLength = 160;
        title.value = shared.productionTitle;
        title.disabled = local.busy;
        title.addEventListener("input", () => {
          shared.productionTitle = title.value;
          shared.productionPreview = null;
          shared.productionSignature = null;
          if (createAction) createAction.disabled = true;
        });
        titleField.append(title);
        const nameField = field("New named project", "The create action never overwrites an existing project.");
        const name = input();
        name.maxLength = 96;
        name.placeholder = "Documentary assembly";
        name.value = shared.productionProjectName;
        name.disabled = local.busy;
        name.addEventListener("input", () => {
          shared.productionProjectName = name.value;
          if (createAction) createAction.disabled = local.busy || shared.productionPreview === null || !name.value.trim();
        });
        nameField.append(name);
        productionGrid.append(titleField, nameField);
        inspector.append(productionGrid);

        const shotBuilder = element("section", "vme-import-section");
        shotBuilder.append(element("h3", "", `Shots (${shared.productionShots.length}/${shared.projectCapabilities.production.maximum_shots})`));
        const selectedShotMedia = project.media_bin.find((item) => item.media_id === shared.selectedMediaId && ["image", "video"].includes(item.media_type.split("/", 1)[0])) ?? null;
        const addShot = button(selectedShotMedia ? `Add ${selectedShotMedia.display_name || selectedShotMedia.media_id}` : "Select image or video media", "button secondary");
        addShot.disabled = local.busy || !selectedShotMedia || shared.productionShots.length >= shared.projectCapabilities.production.maximum_shots;
        addShot.addEventListener("click", () => {
          shared.productionShots.push({ artifact_id: selectedShotMedia.artifact_id, duration: 5 });
          shared.productionPreview = null;
          shared.productionSignature = null;
          draw();
        });
        shotBuilder.append(addShot);
        const shotList = element("div", "vme-production-shots");
        shared.productionShots.forEach((shot, index) => {
          const row = element("article", "finish-effect-row");
          const copy = element("div");
          copy.append(element("strong", "", `Shot ${index + 1}`), element("code", "", shot.artifact_id));
          const durationField = field("Duration (seconds)");
          const duration = input("number");
          duration.min = "1";
          duration.max = "600";
          duration.step = "0.1";
          duration.value = String(shot.duration);
          duration.disabled = local.busy;
          duration.addEventListener("input", () => {
            shot.duration = Number(duration.value);
            shared.productionPreview = null;
            shared.productionSignature = null;
            if (createAction) createAction.disabled = true;
          });
          durationField.append(duration);
          const remove = button("Remove", "button danger");
          remove.disabled = local.busy;
          remove.addEventListener("click", () => {
            shared.productionShots.splice(index, 1);
            shared.productionPreview = null;
            shared.productionSignature = null;
            draw();
          });
          const narration = element("textarea", "creator-textarea");
          narration.rows = 2; narration.maxLength = 600; narration.value = shot.narration || "";
          narration.setAttribute("aria-label", `Shot ${index + 1} narration`);
          narration.disabled = local.busy;
          narration.addEventListener("input", () => {
            shot.narration = narration.value; shared.productionPreview = null; shared.productionSignature = null;
            if (createAction) createAction.disabled = true;
          });
          const narrationField = field("Narration (optional)"); narrationField.append(narration); copy.append(narrationField);
          row.append(copy, durationField, remove);
          shotList.append(row);
        });
        if (!shared.productionShots.length) shotList.append(element("p", "creator-empty-copy", "Select an image or video in Project media, then add it as a shot."));
        shotBuilder.append(shotList);
        inspector.append(shotBuilder);
        const productionActions = element("div", "creator-actions");
        const previewAction = button(local.busy ? "Working…" : "Preview production", "button secondary");
        createAction = button("Create editable project", "button primary");
        previewAction.disabled = local.busy || !shared.productionShots.length;
        createAction.disabled = local.busy || shared.productionPreview === null || !shared.productionProjectName.trim();
        previewAction.addEventListener("click", previewProduction);
        createAction.addEventListener("click", createProductionProject);
        productionActions.append(previewAction, createAction);
        inspector.append(productionActions);
        if (shared.productionPreview) inspector.append(resultPanel("PRODUCTION PREVIEW", shared.productionPreview));
        shared.productionWorkflow ??= {};
        local.productionWorkflowPanel = createCreatorProductionPanel({
          client: deps.client, speechClient: new TTSClient(deps.applicationClient),
          getProduction: currentProduction, getName: () => shared.productionProjectName,
          state: shared.productionWorkflow, makeIdentity: deps.makeIdentity,
          openProject: selector => { shared.selector = selector; shared.loaded = null; load(); }
        });
        inspector.append(local.productionWorkflowPanel.element);
      } else if (local.inspector === "json") {
        inspector.append(element("span", "panel-kicker", "EXPERT PROJECT JSON"));
        local.jsonPanel = createProjectJsonStudio({
          loaded:shared.loaded, example:shared.projectCapabilities.schema.example,
          state:local.jsonStudio, busy:local.busy,
          onChange:text=>{local.jsonText=text;local.jsonConfirm=false;},
          onApply:()=>{local.jsonConfirm=true;replaceProjectDocument();}
        });
        inspector.append(local.jsonPanel.element);
      } else {
        inspector.append(element("span", "panel-kicker", "RENDER & DELIVER"));
        const outputFacts = element("div", "vme-output-facts");
        outputFacts.append(
          element("strong", "", project.output.filename),
          element("span", "", `${project.output.width}×${project.output.height}`),
          element("span", "", `${project.output.fps} fps`)
        );
        const editOutput = button("Edit output", "button secondary");
        editOutput.disabled = local.busy;
        editOutput.addEventListener("click", () => {
          let draft = null;
          try {
            const parsed = parsedCommand();
            if (parsed.type === "set_output") draft = parsed;
          } catch (_error) { /* Use the current project output below. */ }
          prepareTimelineCommand(draft ?? timelineCommandTemplate("set_output", project));
        });
        inspector.append(outputFacts, editOutput);
        if (shared.renderCapabilities?.actions?.includes("probe_encoders")) {
          const check = button(local.encoderCheck ? "Checking encoders..." : "Check encoders", "button secondary");
          check.disabled = local.busy;
          check.addEventListener("click", () => {
            if (local.busy) return;
            const id = ++eid;
            local.encoderCheck = true;
            run("Encoder check", async (signal) => {
              try { return await deps.client.probeEncoders({ signal }); }
              finally { if (eid === id) local.encoderCheck = false; }
            }, (result) => {
              if (eid !== id) return;
              shared.renderCapabilities = { ...shared.renderCapabilities, runtime: { ...shared.renderCapabilities.runtime, encoding_capabilities: result } };
              shared.renderAnalysis = null;
            });
          });
          inspector.append(check);
          if (local.encoderCheck) {
            const stop = button("Stop check", "button secondary");
            stop.addEventListener("click", () => { rst(); lifecycle.cancel(); draw(); });
            inspector.append(stop);
          }
          const checked = shared.renderCapabilities.runtime?.encoding_capabilities;
          const summary = checked ? [checked.cpu, ...checked.devices].map((row) => `${row.name}: ${row.available ? "ready" : row.reason}`).join("; ") : "Encoders have not been checked. Auto uses CPU.";
          inspector.append(element("p", "creator-field-help", summary));
        }
        const actions = element("div", "creator-actions");
        const analyze = button(local.busy ? "Working…" : "Preflight render", "button secondary");
        const render = button("Render project", "button primary");
        analyze.disabled = local.busy || !shared.renderAvailability?.available;
        render.disabled = local.busy || !shared.renderAvailability?.available || shared.renderAnalysis === null;
        analyze.addEventListener("click", analyzeRender);
        render.addEventListener("click", submitRender);
        actions.append(analyze, render);
        inspector.append(actions);
        if (shared.renderPreflight) inspector.append(resultPanel("RENDER PREFLIGHT", shared.renderPreflight));
        if (shared.renderAnalysis) inspector.append(resultPanel("RESOURCE ANALYSIS", shared.renderAnalysis));
        const operation = element("section", "vme-import-section");
        operation.append(element("h3", "", "Render status"));
        const operationField = field("Render ID", "View the current render or paste a saved render ID, then refresh.");
        const operationId = input();
        operationId.placeholder = "vme-render-operation-…";
        operationId.value = local.renderLookupId;
        operationId.disabled = local.busy;
        operationId.setAttribute("aria-label", "Render ID");
        operationField.append(operationId);
        const operationActions = element("div", "creator-actions");
        const status = button("Refresh render", "button secondary");
        const events = button("Read render events", "button secondary");
        const recover = button("Recover", "button secondary");
        const cancel = button("Cancel", "button danger");
        const summary = element("p", "creator-result-status");
        summary.setAttribute("role", "status");
        summary.setAttribute("aria-live", "polite");
        const failureDetails = element("details", "vme-render-failure-details");
        const failureCode = element("code", "creator-field-help");
        failureDetails.append(element("summary", "", "Failure code"), failureCode);
        const openOutput = button("Open video", "button primary");
        const previewOutput = button("Preview in editor", "button secondary");
        const knownOperation = () => shared.renderOperation?.operation_id === local.renderLookupId ? shared.renderOperation : null;
        const updateOperationControls = () => {
          const known = knownOperation();
          const terminal = ["completed", "failed", "cancelled"].includes(known?.state);
          status.disabled = events.disabled = local.busy || !local.renderLookupId;
          cancel.disabled = local.busy || !known || terminal;
          recover.disabled = local.busy || known?.state !== "indeterminate";
          summary.textContent = known ? readable(known.execution_phase || known.state) :
            local.renderLookupId ? "Refresh to load this render's status." : "No render selected. Finished videos remain in Media.";
          const failureMessage = renderFailureMessage(known);
          if (failureMessage) summary.textContent += `: ${failureMessage}`;
          const refusal = renderRecoveryRefusalMessage(known);
          if (refusal) summary.textContent = `Not recovered: ${refusal}`;
          failureDetails.hidden = !known?.failure_code;
          failureCode.textContent = known?.failure_code ?? "";
          openOutput.hidden = known?.state !== "completed" || !known.result?.output_artifact?.artifact_id;
          openOutput.disabled = local.busy;
          previewOutput.hidden = renderedVideoPreview(shared.loaded, known) === null;
          previewOutput.disabled = local.busy;
        };
        operationId.addEventListener("input", () => {
          local.renderLookupId = operationId.value.trim(); updateOperationControls();
        });
        openOutput.addEventListener("click", () => {
          const known = knownOperation();
          if (known?.state !== "completed" || !known.result?.output_artifact?.artifact_id) return;
          deps.setSelectedArtifactId(known.result.output_artifact.artifact_id);
          deps.navigate("media", "player");
        });
        previewOutput.addEventListener("click", () => {
          const known = knownOperation();
          if (!renderedVideoPreview(shared.loaded, known)) return;
          shared.renderedOperation = known;
          shared.previewMode = "rendered";
          draw();
          deps.panel().querySelector(".vme-preview-panel")?.scrollIntoView({ block: "center" });
        });
        updateOperationControls();
        const selectedOperationId = () => {
          const value = local.renderLookupId.trim();
          shared.renderOperationId = value;
          shared.renderGeneration = knownOperation()?.generation ?? null;
          return value;
        };
        status.addEventListener("click", () => run("VME render status", (signal) => deps.client.renderAction({ action: "operation", operation_id: selectedOperationId() }, { signal }), (value) => {
          shared.renderGeneration = value.operation?.generation ?? shared.renderGeneration;
        }));
        events.addEventListener("click", () => run("VME render events", (signal) => deps.client.renderEvents(selectedOperationId(), { afterCursor: 0, limit: 200, generation: shared.renderGeneration, signal })));
        recover.addEventListener("click", () => run("VME render recovery", (signal) => deps.client.renderAction({ action: "recover", operation_id: selectedOperationId() }, { signal }), (value) => {
          shared.renderGeneration = value.operation?.generation ?? shared.renderGeneration;
        }));
        cancel.addEventListener("click", () => run("VME render cancellation", (signal) => deps.client.renderAction({ action: "cancel", operation_id: selectedOperationId() }, { signal })));
        operationActions.append(status, events, recover, cancel, previewOutput, openOutput);
        operation.append(summary, failureDetails, operationField, operationActions);
        inspector.append(operation);
      }
      if (shared.latestResult && local.inspector !== "command") inspector.append(resultPanel("LATEST EDITOR RESULT", shared.latestResult));

      const facts = element("aside", "panel vme-project-facts");
      facts.append(
        element("span", "panel-kicker", "PROJECT"),
        element("strong", "", projectLabel(shared.loaded.selector)),
        element("p", "", `Saved revision ${shared.loaded.revision}.`),
        element("p", "creator-field-help", "Renders continue when you leave. Use Cancel to stop a render.")
      );
      if (shared.loaded.recovery.recovered) facts.append(element("p", "inline-notice", `Recovered from ${shared.loaded.recovery.source}.`));
      const projectDetails = element("details", "vme-project-details");
      projectDetails.open = local.projectDetailsOpen === true;
      projectDetails.addEventListener("toggle", () => { local.projectDetailsOpen = projectDetails.open; });
      projectDetails.append(element("summary", "", "Technical details"), element("code", "", shared.loaded.change_token));
      if (shared.timelineEvents) projectDetails.append(resultPanel("TIMELINE EVENTS", shared.timelineEvents));
      facts.append(projectDetails);
      lower.append(facts, inspector);
      stack.append(lower);
      panel.append(stack);
    }

    const revisionWatch = createProjectRevisionWatch({
      client: deps.client, getLoaded: () => shared.loaded,
      canApply: () => lifecycle.isActive() && local.status === "ready" && !local.busy &&
        !(deps.panel()?.contains?.(globalThis.document?.activeElement) &&
          ["INPUT", "TEXTAREA", "SELECT"].includes(globalThis.document?.activeElement?.tagName)),
      apply: loaded => {
        shared.loaded = loaded;
        syncJsonDraft(loaded); // Dirty JSON and its original base remain available for review.
        shared.timelinePreview = null; shared.timelinePreviewSignature = null;
        shared.renderAnalysis = null; shared.renderPreflight = null; shared.renderSignature = null;
        shared.selectedMediaIds = new Set([...shared.selectedMediaIds].filter(id => loaded.project.media_bin.some(item => item.media_id === id)));
        shared.selectedClipIds = new Set([...shared.selectedClipIds].filter(id => loaded.project.timeline.clips.some(clip => clip.id === id)));
        if (!loaded.project.media_bin.some(item => item.media_id === shared.selectedMediaId)) shared.selectedMediaId = loaded.project.media_bin[0]?.media_id ?? null;
        if (!loaded.project.timeline.clips.some(clip => clip.id === shared.selectedClipId)) shared.selectedClipId = loaded.project.timeline.clips[0]?.id ?? null;
        draw(); // Existing inverse-history anchor check protects external edits.
      },
      onError: error => {
        const message = error?.message ?? null;
        if (local.syncError !== message) { local.syncError = message; draw(); }
      }
    });
    // An in-place re-mount (same task) keeps focus mode; anything else leaves it off.
    if (shared.focusReentry) {
      shared.focusReentry = false;
      setEditorFocus(true);
    }
    load();
    return {
      dispose: () => {
        const reentry = shared.focusEditor;
        setEditorFocus(false);
        shared.focusReentry = reentry;
        if (reentry) queueMicrotask(() => { shared.focusReentry = false; });
        revisionWatch.stop(); local.productionWorkflowPanel?.dispose(); local.productionWorkflowPanel = null; local.speechBatchPanel?.dispose(); local.speechBatchPanel = null; local.jsonPanel?.dispose(); local.jsonPanel = null; cleanupMedia({ releaseIngressFile: true }); rst(); lifecycle.dispose();libraryLifecycle.dispose();
      },
      suspend: () => {
        revisionWatch.stop();
        local.speechBatchPanel?.dispose(); local.speechBatchPanel = null;
        local.productionWorkflowPanel?.dispose(); local.productionWorkflowPanel = null;
        local.jsonPanel?.dispose(); local.jsonPanel = null;
        rst();
        cleanupMedia({ releaseIngressFile: true });
        lifecycle.suspend();
        libraryLifecycle.suspend();requestedLibraryArtifact=null;
      },
      resume: () => {
        rst();
        lifecycle.resume();
        libraryLifecycle.resume();
        load();
      },
      onProductState: null
    };
  };
}

export function createProjectDeliverableCard(artifact, { onOpen, thumbnails = null }) {
  const card = element("article", "project-deliverable-card");
  const heading = element("div", "project-deliverable-kind");
  heading.append(mediaTypeIcon(element, artifact.media_type), element("span", "", artifactTypeLabel(artifact)));
  if (/^(image|audio|video)\//.test(artifact.media_type)) {
    const preview = element("div", "media-card-mark project-deliverable-preview");
    preview.setAttribute("aria-hidden", "true");
    preview.append(mediaTypeIcon(element, artifact.media_type));
    card.append(preview);
    // Audio keeps a type icon; decorative previews never fetch its content.
    if (/^(image|video)\//.test(artifact.media_type)) thumbnails?.observe(preview, artifact);
  }
  const title = artifactTitle(artifact);
  card.append(heading, element("strong", "project-deliverable-title", title),
    element("small", "creator-field-help", `${artifact.size_bytes.toLocaleString()} bytes`));
  const details = element("details", "project-deliverable-details");
  details.append(element("summary", "", "File details"));
  for (const [label, value] of [["Artifact ID", artifact.artifact_id], ["File type", artifact.media_type],
    ["Created by", artifact.producer]]) {
    details.append(element("small", "", label), element("code", "", value));
  }
  const open = button("Open in Media", "button primary");
  open.setAttribute("aria-label", `Open in Media: ${title}`);
  open.addEventListener("click", () => onOpen(artifact.artifact_id));
  card.append(open, details);
  return card;
}

function createDeliverablesRenderer(deps, shared) {
  return function renderDeliverables() {
    const lifecycle = createLifecycle(deps.reportError);
    const thumbnails = createMediaThumbnails({ contentPath: id => deps.artifactClient.nativeContentPath(id) });
    const local = { status: "loading", error: null, artifacts: [], revision: null };

    function load() {
      local.status = "loading";
      local.error = null;
      draw();
      lifecycle.run("VME deliverables", (signal) => deps.artifactClient.readPage({ limit: 48, signal }), (page) => {
        local.revision = page.watermark.revision;
        local.artifacts = page.artifacts.filter((artifact) => artifact.producer.toLocaleLowerCase().includes("vme"));
        local.status = "ready";
        draw();
      }, (error) => {
        local.status = "error";
        local.error = error;
        draw();
      });
    }

    function draw() {
      if (!lifecycle.isActive()) return;
      const panel = deps.panel();
      thumbnails.reset();
      panel.replaceChildren();
      const stack = element("div", "project-workspace-stack");
      const outputs = local.artifacts.filter(artifact => /^(image|audio|video)\//.test(artifact.media_type));
      const reports = local.artifacts.filter(artifact => !/^(image|audio|video)\//.test(artifact.media_type));
      stack.append(workspaceHeader(
        "Deliverables",
        "Project videos, audio and images. Open an item in Media to play, inspect or download it.",
        [
          { label: `${outputs.length} media outputs on this page` },
          { label: `${reports.length} technical reports` }
        ]
      ));
      if (local.status === "loading") stack.append(element("section", "panel project-loading", "Loading saved files…"));
      else if (local.status === "error") {
        const error = element("section", "panel project-error");
        error.append(element("p", "inline-error", local.error?.message || "Deliverables are unavailable."));
        const retry = button("Try again", "button primary");
        retry.addEventListener("click", load);
        error.append(retry);
        stack.append(error);
      } else {
        const actions = element("div", "creator-actions");
        const refresh = button("Refresh", "button secondary");
        const library = button("Open all Media", "button secondary");
        refresh.addEventListener("click", load);
        library.addEventListener("click", () => deps.navigate("media", "library"));
        actions.append(refresh, library);
        stack.append(actions);
        const grid = element("section", "project-deliverable-grid");
        const onOpen = id => { deps.setSelectedArtifactId(id); deps.navigate("media", "player"); };
        if (!outputs.length) grid.append(element("p", "creator-empty-copy", "No playable project outputs on this page. Open Media to browse the full library."));
        for (const artifact of outputs) grid.append(createProjectDeliverableCard(artifact, { onOpen, thumbnails }));
        stack.append(grid);
        if (reports.length) {
          const disclosure = element("details", "panel project-deliverable-reports");
          disclosure.append(element("summary", "", `Technical reports (${reports.length})`),
            element("p", "creator-field-help", `Render receipts and supporting files. Artifact inventory revision ${local.revision}.`));
          const reportGrid = element("section", "project-deliverable-grid");
          for (const artifact of reports) reportGrid.append(createProjectDeliverableCard(artifact, { onOpen }));
          disclosure.append(reportGrid);
          stack.append(disclosure);
        }
      }
      panel.append(stack);
    }

    load();
    return {
      dispose: () => { thumbnails.dispose(); lifecycle.dispose(); },
      suspend: () => { thumbnails.reset(); lifecycle.suspend(); },
      resume: () => { lifecycle.resume(); load(); },
      onProductState: null
    };
  };
}

export function createProjectWorkspaceRenderers(dependencies) {
  const callbacks = ["panel", "setSelectedArtifactId", "navigate", "makeIdentity", "notify", "reportError"];
  if (!dependencies?.client || !dependencies?.apiClient ||
      typeof dependencies.apiClient.discover !== "function" ||
      typeof dependencies.applicationClient?.invoke !== "function" ||
      !dependencies?.limits || !dependencies?.artifactClient ||
      callbacks.some((name) => typeof dependencies[name] !== "function")) {
    throw new TypeError("project workspace dependencies are invalid");
  }
  const shared = createSharedState();
  return Object.freeze({
    all: createAllProjectsRenderer(dependencies, shared),
    video: createVideoEditorRenderer(dependencies, shared),
    deliverables: createDeliverablesRenderer(dependencies, shared)
  });
}
