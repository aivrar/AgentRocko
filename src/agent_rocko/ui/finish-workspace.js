"use strict";

import { nativeArtifactContentPath } from "./artifact-client.js";
import {createMediaPicker} from "./media-picker.js";

const RANGE_AUDIO_EFFECTS = new Set(["cut", "trim", "silence", "fade_in", "fade_out"]);
const MAX_WAVEFORM_ZOOM = 8;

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

function readableName(value) {
  return String(value).replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function field(label, help = "", tag = "label") {
  const shell = element(tag, "creator-field");
  shell.append(element("span", "creator-field-label", label));
  if (help) shell.append(element("small", "creator-field-help", help));
  return shell;
}

function appendMediaChoice(shell,control,shared,deps,label,family,viewKey) {
  control.setAttribute("aria-label",`${label} ID`);
  if(typeof deps.artifactClient?.readMediaPage!=="function"){shell.append(control);return;}
  const picker=createMediaPicker({artifactClient:deps.artifactClient,label,family,viewState:shared.mediaPickerViews[viewKey]??=( {} ),allowedFamilies:family==="all"?["audio","video"]:null,disabled:control.disabled,
    selectedName:shared.mediaNames[control.value]||(control.value?"Saved Media item":""),
    onSelect:(artifact,name)=>{control.value=artifact.artifact_id;shared.mediaNames[artifact.artifact_id]=name;
      control.dispatchEvent(new Event("input",{bubbles:true}));}});
  const advanced=element("details","creator-advanced");advanced.append(element("summary","","Advanced: enter a Media ID"),control);
  control.addEventListener("input",()=>picker.setSelectedName(shared.mediaNames[control.value]||(control.value?"Using an entered Media ID":"")));
  shared.mediaPickers.push(picker);shell.append(picker.element,advanced);
}

function input(type = "text") {
  const node = element("input", "creator-input");
  node.type = type;
  return node;
}

function select(options, selected = null) {
  const node = element("select", "creator-input");
  options.forEach(({ value, label = value, disabled = false }) => {
    const option = new Option(label, value);
    option.disabled = disabled;
    node.append(option);
  });
  if (selected !== null) node.value = selected;
  return node;
}

function boundedJson(value) {
  const text = JSON.stringify(value, null, 2);
  return text.length > 32_768 ? `${text.slice(0, 32_768)}\n… bounded display` : text;
}

function resultPanel(label, value) {
  const panel = element("section", "panel creator-result-panel");
  panel.append(element("span", "panel-kicker", label));
  const pre = element("pre", "creator-json");
  pre.textContent = boundedJson(value);
  panel.append(pre);
  return panel;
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

export function defaultFinishPlan(inputArtifactId = "") {
  return {
    schema_version: 1,
    mode: "audio_finish",
    input_artifact_id: inputArtifactId,
    secondary_audio_artifact_id: null,
    trim: {},
    audio: {},
    video: {},
    output: {
      container: "wav",
      audio_codec: "pcm_s16le",
      video_codec: null,
      sample_rate_hz: null,
      channels: null,
      pixel_format: null
    },
    execution: {
      threads: 1,
      timeout_seconds: 3600,
      overwrite_audio_duration_policy: "shortest"
    }
  };
}

export function setFinishMode(plan, mode) {
  const next = structuredClone(plan);
  next.mode = mode;
  if (["measure_loudness", "extract_frame"].includes(plan.mode) && plan.mode !== mode) next.video = {};
  if (mode === "audio_compose") {
    next.composition = {title: "Audio composition", crossfade_seconds:4, segments:[
      {artifact_id:next.input_artifact_id,start_seconds:0,end_seconds:null,gain_db:0,label:""},
      {artifact_id:"",start_seconds:0,end_seconds:null,gain_db:0,label:""}]};
    next.trim = {}; next.audio = {};
  } else delete next.composition;
  next.secondary_audio_artifact_id = ["replace_audio", "add_audio"].includes(mode)
    ? (next.secondary_audio_artifact_id || "")
    : null;
  if (["measure_loudness", "extract_frame"].includes(mode)) {
    next.trim = { start_seconds: 0 }; next.audio = {}; next.video = mode === "extract_frame" ? { width: 640 } : {};
    next.output = { container: mode === "extract_frame" ? "jpg" : "json", audio_codec: null,
      video_codec: mode === "extract_frame" ? "mjpeg" : null, sample_rate_hz: null, channels: null, pixel_format: null };
  } else if (["audio_finish", "extract_audio", "audio_compose"].includes(mode)) {
    next.video = {};
    next.output = {
      container: "wav", audio_codec: "pcm_s16le", video_codec: null,
      sample_rate_hz: null, channels: null, pixel_format: null
    };
  } else if (mode === "remux") {
    next.trim = {};
    next.audio = {};
    next.video = {};
    next.output = {
      container: "mkv", audio_codec: "copy", video_codec: "copy",
      sample_rate_hz: null, channels: null, pixel_format: null
    };
  } else {
    next.output = {
      container: "mp4", audio_codec: "aac", video_codec: "libx264",
      sample_rate_hz: null, channels: null, pixel_format: "yuv420p"
    };
  }
  if (mode === "add_audio") next.audio = {};
  return next;
}

export function effectDraft(effectName, effectCatalog) {
  const contract = effectCatalog[effectName];
  if (!contract) throw new TypeError("Unknown audio effect.");
  const params = {};
  for (const [name, bounds] of Object.entries(contract.params)) {
    if (Object.hasOwn(contract.defaults, name)) params[name] = contract.defaults[name];
    else if (name === "end_sec") params[name] = Math.min(bounds[1], Math.max(bounds[0], 1));
    else params[name] = bounds[0];
  }
  return { type: effectName, params };
}

export function activeAudioEdits(edits) {
  // Bypass is UI draft state; the shared DSP receives only its original contract.
  return edits.filter(edit => edit.enabled !== false).map(edit => ({type: edit.type, params: structuredClone(edit.params)}));
}

export function selectionAudioEdit(effectName, startSeconds, endSeconds, effectCatalog) {
  if (!RANGE_AUDIO_EFFECTS.has(effectName)) throw new TypeError("The selected action is not a range audio effect.");
  const contract = effectCatalog?.[effectName];
  if (!contract?.params?.start_sec || !contract?.params?.end_sec) {
    throw new TypeError("The selected range effect is unavailable.");
  }
  const start = Number(startSeconds);
  const end = Number(endSeconds);
  if (!Number.isFinite(start) || !Number.isFinite(end) || start >= end) {
    throw new RangeError("Select a non-empty audio range first.");
  }
  const [startMinimum, startMaximum] = contract.params.start_sec;
  const [endMinimum, endMaximum] = contract.params.end_sec;
  if (start < startMinimum || start > startMaximum || end < endMinimum || end > endMaximum) {
    throw new RangeError("The selected audio range is outside the effect contract.");
  }
  return { type: effectName, params: { start_sec: start, end_sec: end } };
}

function finiteDuration(state) {
  const duration = Number(state.waveform?.waveform?.duration_sec);
  return Number.isFinite(duration) && duration > 0 ? duration : 0;
}

function boundedTime(value, duration) {
  const selected = Number(value);
  if (!Number.isFinite(selected) || duration <= 0) return 0;
  return Math.min(duration, Math.max(0, selected));
}

function formatTime(value) {
  const selected = Math.max(0, Number.isFinite(value) ? value : 0);
  const minutes = Math.floor(selected / 60);
  const seconds = selected - minutes * 60;
  return `${minutes}:${seconds.toFixed(2).padStart(5, "0")}`;
}

function invalidateAudioPlan(state) {
  state.plan = null;
  state.planSignature = null;
}

function releaseAudioTransport(state) {
  const media = state.mediaElement;
  state.transportRefs = null;
  if (!media) return;
  state.mediaElement = null;
  state.mediaSourceArtifactId = null;
  media.pause();
  media.removeAttribute("src");
  media.load();
  state.playheadSec = 0;
  state.pendingSeekSec = null;
  state.transportError = null;
}

function syncAudioTransport(state) {
  const refs = state.transportRefs;
  const media = state.mediaElement;
  if (!refs || !media) return;
  const duration = finiteDuration(state);
  const current = boundedTime(Number.isFinite(state.pendingSeekSec) ? state.pendingSeekSec : media.currentTime, duration);
  state.playheadSec = current;
  const x = duration > 0 ? (current / duration) * 1000 : 0;
  refs.playhead.setAttribute("x1", String(x));
  refs.playhead.setAttribute("x2", String(x));
  refs.waveform.setAttribute("aria-valuenow", current.toFixed(3));
  refs.waveform.setAttribute("aria-valuetext", `${formatTime(current)} of ${formatTime(duration)}`);
  refs.time.textContent = `${formatTime(current)} / ${formatTime(duration)}`;
  refs.playPause.textContent = media.paused ? "Play" : "Pause";
  refs.playPause.setAttribute("aria-pressed", String(!media.paused));
  const hasSelection = Number.isFinite(state.selectionStartSec) && Number.isFinite(state.selectionEndSec) &&
    state.selectionStartSec < state.selectionEndSec;
  refs.rangeActions?.forEach((control) => {
    control.disabled = !hasSelection || state.edits.length >= refs.maximumAudioEdits;
  });
  if (hasSelection && duration > 0) {
    const startX = (state.selectionStartSec / duration) * 1000;
    const width = ((state.selectionEndSec - state.selectionStartSec) / duration) * 1000;
    refs.selection.setAttribute("x", String(startX));
    refs.selection.setAttribute("width", String(width));
    refs.selection.removeAttribute("visibility");
    refs.range.textContent = `${formatTime(state.selectionStartSec)} – ${formatTime(state.selectionEndSec)} (${(state.selectionEndSec - state.selectionStartSec).toFixed(2)} seconds)`;
  } else {
    refs.selection.setAttribute("visibility", "hidden");
    refs.range.textContent = "No range selected";
  }
  refs.error.textContent = state.transportError || "";
  refs.error.hidden = !state.transportError;
}

function seekAudioTransport(state, media, value) {
  const target = boundedTime(value, finiteDuration(state));
  try {
    media.currentTime = target;
    state.pendingSeekSec = null;
  } catch {
    state.pendingSeekSec = target;
  }
  state.playheadSec = target;
  syncAudioTransport(state);
}

function ensureAudioTransport(state) {
  const sourceArtifactId = state.waveform?.source_artifact_id;
  if (!sourceArtifactId) return null;
  if (state.mediaElement && state.mediaSourceArtifactId === sourceArtifactId) return state.mediaElement;
  releaseAudioTransport(state);
  const media = element("audio", "finish-audio-native");
  media.preload = "metadata";
  media.src = nativeArtifactContentPath(sourceArtifactId);
  media.setAttribute("aria-label", "Audio editor source playback");
  const update = () => { if (state.mediaElement === media) syncAudioTransport(state); };
  media.addEventListener("loadedmetadata", () => {
    if (state.mediaElement !== media) return;
    if (Number.isFinite(state.pendingSeekSec)) {
      const pending = state.pendingSeekSec;
      state.pendingSeekSec = null;
      seekAudioTransport(state, media, pending);
    }
    syncAudioTransport(state);
  });
  ["durationchange", "timeupdate", "play", "pause", "ended"].forEach((eventName) => {
    media.addEventListener(eventName, update);
  });
  media.addEventListener("error", () => {
    if (state.mediaElement !== media) return;
    state.transportError = "The source could not be played in this browser. Editing and server rendering remain available.";
    syncAudioTransport(state);
  });
  state.mediaElement = media;
  state.mediaSourceArtifactId = sourceArtifactId;
  state.playheadSec = 0;
  state.pendingSeekSec = null;
  state.transportError = null;
  return media;
}

function waveformFigure(result, state, deps, draw) {
  const figure = element("figure", "finish-waveform");
  const media = ensureAudioTransport(state);
  const duration = finiteDuration(state);
  const transport = element("div", "finish-transport");
  const playPause = button(media?.paused === false ? "Pause" : "Play", "button secondary");
  const stop = button("Stop", "button secondary");
  const time = element("output", "finish-transport-time", `${formatTime(state.playheadSec)} / ${formatTime(duration)}`);
  playPause.disabled = !media;
  stop.disabled = !media;
  playPause.setAttribute("aria-pressed", String(media?.paused === false));
  playPause.addEventListener("click", () => {
    if (!media) return;
    if (media.paused) {
      state.transportError = null;
      media.play().catch((error) => {
        state.transportError = error?.message || "Playback could not start.";
        syncAudioTransport(state);
      });
    } else {
      media.pause();
    }
  });
  stop.addEventListener("click", () => {
    if (!media) return;
    media.pause();
    seekAudioTransport(state, media, 0);
  });
  transport.append(playPause, stop, time);

  const zoom = element("div", "finish-waveform-toolbar");
  const zoomOut = button("Zoom out", "button secondary");
  const zoomIn = button("Zoom in", "button secondary");
  const fit = button("Fit", "button secondary");
  zoomOut.disabled = state.zoom <= 1;
  zoomIn.disabled = state.zoom >= MAX_WAVEFORM_ZOOM;
  zoomOut.addEventListener("click", () => { state.zoom = Math.max(1, state.zoom / 1.5); draw(); });
  zoomIn.addEventListener("click", () => { state.zoom = Math.min(MAX_WAVEFORM_ZOOM, state.zoom * 1.5); draw(); });
  fit.addEventListener("click", () => { state.zoom = 1; draw(); });
  zoom.append(zoomOut, zoomIn, fit, element("span", "status-chip", state.zoom === 1 ? "Fit" : `${state.zoom.toFixed(1)}×`));

  const scroll = element("div", "finish-waveform-scroll");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 1000 220");
  svg.setAttribute("role", "slider");
  svg.setAttribute("aria-label", "Audio waveform playhead and range selector");
  svg.setAttribute("aria-valuemin", "0");
  svg.setAttribute("aria-valuemax", duration.toFixed(3));
  svg.tabIndex = 0;
  svg.style.width = `${state.zoom * 100}%`;
  const peaks = result.waveform.peaks;
  const stride = Math.max(1, Math.ceil(peaks.length / 320));
  const visible = peaks.filter((_item, index) => index % stride === 0);
  const top = [];
  const bottom = [];
  visible.forEach(([minimum, maximum], index) => {
    const x = visible.length === 1 ? 0 : (index / (visible.length - 1)) * 1000;
    top.push(`${x.toFixed(2)},${(110 - Math.max(-1, Math.min(1, maximum)) * 100).toFixed(2)}`);
    bottom.unshift(`${x.toFixed(2)},${(110 - Math.max(-1, Math.min(1, minimum)) * 100).toFixed(2)}`);
  });
  const polygon = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
  polygon.setAttribute("points", [...top, ...bottom].join(" "));
  polygon.setAttribute("class", "finish-waveform-shape");
  const selection = document.createElementNS("http://www.w3.org/2000/svg", "rect");
  selection.setAttribute("y", "0");
  selection.setAttribute("height", "220");
  selection.setAttribute("class", "finish-waveform-selection");
  const playhead = document.createElementNS("http://www.w3.org/2000/svg", "line");
  playhead.setAttribute("y1", "0");
  playhead.setAttribute("y2", "220");
  playhead.setAttribute("class", "finish-waveform-playhead");
  svg.append(polygon, selection, playhead);
  scroll.append(svg);

  const rangeRow = element("div", "finish-range-row");
  const range = element("output", "finish-range-readout", "No range selected");
  range.setAttribute("aria-live", "polite");
  const clear = button("Clear selection", "button secondary");
  clear.addEventListener("click", () => {
    state.selectionStartSec = null;
    state.selectionEndSec = null;
    state.selectionAnchorSec = null;
    syncAudioTransport(state);
  });
  rangeRow.append(range, clear);

  const quickActions = element("div", "finish-range-actions");
  const rangeActionControls = [];
  [["cut", "Cut selection"], ["trim", "Trim to selection"], ["silence", "Silence selection"],
    ["fade_in", "Fade in selection"], ["fade_out", "Fade out selection"]].forEach(([effectName, label]) => {
    const control = button(label, effectName === "trim" ? "button primary" : "button secondary");
    const hasSelection = Number.isFinite(state.selectionStartSec) && Number.isFinite(state.selectionEndSec) &&
      state.selectionStartSec < state.selectionEndSec;
    control.disabled = !hasSelection || state.edits.length >= deps.limits.maximumAudioEdits;
    control.addEventListener("click", () => {
      try {
        state.edits.push(selectionAudioEdit(effectName, state.selectionStartSec, state.selectionEndSec, deps.effects));
        invalidateAudioPlan(state);
        draw();
      } catch (error) {
        state.transportError = error.message || String(error);
        syncAudioTransport(state);
      }
    });
    quickActions.append(control);
    rangeActionControls.push(control);
  });

  const transportError = element("p", "inline-error finish-transport-error");
  transportError.hidden = true;
  const pointFromEvent = (event) => {
    const bounds = svg.getBoundingClientRect();
    if (!bounds.width) return 0;
    return boundedTime(((event.clientX - bounds.left) / bounds.width) * duration, duration);
  };
  let pointer = null;
  svg.addEventListener("pointerdown", (event) => {
    if (!duration || event.button !== 0) return;
    const anchor = pointFromEvent(event);
    state.selectionAnchorSec = anchor;
    pointer = { id: event.pointerId, anchor, startX: event.clientX, moved: false };
    svg.setPointerCapture?.(event.pointerId);
    event.preventDefault();
  });
  svg.addEventListener("pointermove", (event) => {
    if (!pointer || pointer.id !== event.pointerId) return;
    if (Math.abs(event.clientX - pointer.startX) >= 4) pointer.moved = true;
    if (!pointer.moved) return;
    const current = pointFromEvent(event);
    state.selectionStartSec = Math.min(pointer.anchor, current);
    state.selectionEndSec = Math.max(pointer.anchor, current);
    syncAudioTransport(state);
  });
  const finishPointer = (event) => {
    if (!pointer || pointer.id !== event.pointerId) return;
    const current = pointFromEvent(event);
    if (!pointer.moved && media) {
      seekAudioTransport(state, media, current);
    } else if (pointer.moved) {
      state.selectionStartSec = Math.min(pointer.anchor, current);
      state.selectionEndSec = Math.max(pointer.anchor, current);
    }
    svg.releasePointerCapture?.(event.pointerId);
    pointer = null;
    syncAudioTransport(state);
  };
  svg.addEventListener("pointerup", finishPointer);
  svg.addEventListener("pointercancel", () => { pointer = null; });
  svg.addEventListener("keydown", (event) => {
    if (!duration || !media) return;
    const step = event.ctrlKey || event.metaKey ? 5 : 1;
    let next = state.playheadSec;
    if (event.key === "ArrowLeft") next -= step;
    else if (event.key === "ArrowRight") next += step;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = duration;
    else return;
    event.preventDefault();
    next = boundedTime(next, duration);
    if (event.shiftKey) {
      const anchor = Number.isFinite(state.selectionAnchorSec) ? state.selectionAnchorSec : state.playheadSec;
      state.selectionAnchorSec = anchor;
      state.selectionStartSec = Math.min(anchor, next);
      state.selectionEndSec = Math.max(anchor, next);
    } else {
      state.selectionAnchorSec = next;
    }
    seekAudioTransport(state, media, next);
  });
  const caption = element("figcaption", "", `${result.waveform.duration_sec.toFixed(2)} seconds · ${result.waveform.sample_rate.toLocaleString()} Hz · ${result.waveform.buckets} buckets`);
  figure.append(media, transport, zoom, scroll, rangeRow, quickActions, transportError, caption);
  state.transportRefs = {
    waveform: svg, playhead, selection, playPause, time, range, error: transportError,
    rangeActions: rangeActionControls, maximumAudioEdits: deps.limits.maximumAudioEdits
  };
  syncAudioTransport(state);
  return figure;
}

function createAudioEditor(deps, shared, draw) {
  const state = shared.audio;
  const wrapper = element("div", "creator-editor-layout");
  const editor = element("section", "panel creator-form-panel");
  editor.append(element("span", "panel-kicker", "NON-DESTRUCTIVE AUDIO EDIT"));

  const sourceField = field("Source audio *", "Choose audio from Media. Edits stay when you choose another file; check them again.", "div");
  const source = input();
  source.value = state.sourceArtifactId;
  source.placeholder = `sha256:${"0".repeat(64)}`;
  source.disabled = shared.busy;
  source.addEventListener("input", () => {
    const selected = source.value.trim();
    if (selected !== state.sourceArtifactId) {
      releaseAudioTransport(state);
      const hadWaveform=state.waveform!==null;
      state.waveform = null;
      state.selectionStartSec = null;
      state.selectionEndSec = null;
      state.selectionAnchorSec = null;
      if(hadWaveform)waveformView.replaceChildren(element("p","creator-help",selected?"Source changed. Load its waveform to preview it.":"Choose source audio first."));
    }
    state.sourceArtifactId = selected;
    invalidateAudioPlan(state);
    waveformAction.disabled=shared.busy||!state.sourceArtifactId;
    check.disabled=shared.busy||!state.sourceArtifactId;
    render.disabled=true;
  });
  appendMediaChoice(sourceField,source,shared,deps,"Source audio","audio","source");

  const formatField = field("Output format", "Choose an available file format.");
  const formats = Object.entries(shared.audioCapabilities?.output_formats ?? {})
    .map(([value, ready]) => ({ value, label: `${value.toUpperCase()}${ready ? "" : " · unavailable"}`, disabled: !ready }));
  const format = select(formats, state.outputFormat);
  format.disabled = shared.busy;
  format.addEventListener("change", () => {
    state.outputFormat = format.value;
    invalidateAudioPlan(state);
    render.disabled=true;
  });
  formatField.append(format);
  const primary = element("div", "creator-form-grid two");
  primary.append(sourceField, formatField);
  editor.append(primary);

  const waveformAction = button("Load waveform", "button secondary");
  waveformAction.disabled = shared.busy || !state.sourceArtifactId;
  waveformAction.addEventListener("click", () => deps.run("media.audio waveform", (signal) =>
    deps.client.readAudioPeaks(state.sourceArtifactId, { buckets: 512, signal }),
  (value) => {
    releaseAudioTransport(state);
    state.waveform = value;
    state.playheadSec = 0;
    state.selectionStartSec = null;
    state.selectionEndSec = null;
    state.selectionAnchorSec = null;
  }));
  const waveformView=element("div","audio-waveform-view");
  if(state.waveform)waveformView.append(waveformFigure(state.waveform,state,deps,draw));
  editor.append(waveformAction,waveformView);

  const effectBuilder = element("section", "finish-effect-builder");
  effectBuilder.append(element("h3", "", "Add an effect"));
  const effectNames = Object.keys(deps.effects);
  if (!state.effectName || !deps.effects[state.effectName]) {
    state.effectName = effectNames[0];
    state.effectDraft = effectDraft(state.effectName, deps.effects);
  }
  const effectSelect = select(effectNames.map((value) => ({ value, label: readableName(value) })), state.effectName);
  effectSelect.setAttribute("aria-label", "Audio effect");
  effectSelect.disabled = shared.busy;
  effectSelect.addEventListener("change", () => {
    state.effectName = effectSelect.value;
    state.effectDraft = effectDraft(state.effectName, deps.effects);
    draw();
  });
  effectBuilder.append(effectSelect);
  const params = element("div", "creator-form-grid");
  const contract = deps.effects[state.effectName];
  Object.entries(contract.params).forEach(([name, bounds]) => {
    const shell = field(readableName(name), `${bounds[0]} to ${bounds[1]}`);
    const control = input("number");
    control.min = String(bounds[0]);
    control.max = String(bounds[1]);
    control.step = "any";
    control.value = String(state.effectDraft.params[name]);
    control.disabled = shared.busy;
    control.addEventListener("input", () => { state.effectDraft.params[name] = Number(control.value); });
    shell.append(control);
    params.append(shell);
  });
  effectBuilder.append(params);
  const add = button("Add effect", "button secondary");
  add.disabled = shared.busy || state.edits.length >= deps.limits.maximumAudioEdits;
  add.addEventListener("click", () => {
    state.edits.push(structuredClone(state.effectDraft));
    state.plan = null;
    state.planSignature = null;
    draw();
  });
  effectBuilder.append(add);
  editor.append(effectBuilder);

  const chain = element("section", "finish-effect-chain");
  const chainHeading = element("div", "creator-section-heading");
  chainHeading.append(element("h3", "", `Effect chain (${state.edits.length})`));
  const clear = button("Clear", "button secondary");
  clear.disabled = shared.busy || state.edits.length === 0;
  clear.addEventListener("click", () => {
    state.edits = [];
    state.plan = null;
    state.planSignature = null;
    draw();
  });
  chainHeading.append(clear);
  chain.append(chainHeading);
  if (!state.edits.length) chain.append(element("p", "creator-empty-copy", "No effects yet. Rendering with an empty chain creates a normalized copy in the selected output format."));
  state.edits.forEach((edit, index) => {
    const row = element("article", "finish-effect-row");
    const copy = element("div", "");
    copy.append(element("strong", "", `${index + 1}. ${readableName(edit.type)}`));
    const enabledLabel = element("label", "creator-check");
    const enabled = input("checkbox"); enabled.className = "creator-checkbox";
    enabled.checked = edit.enabled !== false; enabled.disabled = shared.busy;
    enabledLabel.append(enabled, element("span", "", enabled.checked ? "Enabled" : "Bypassed"));
    enabled.addEventListener("change", () => { edit.enabled = enabled.checked; invalidateAudioPlan(state); draw(); });
    copy.append(enabledLabel);
    const parameters = element("div", "creator-form-grid two");
    Object.entries(deps.effects[edit.type].params).forEach(([name, bounds]) => {
      const shell = field(readableName(name), `${bounds[0]} to ${bounds[1]}`);
      const control = input("number"); control.min = String(bounds[0]); control.max = String(bounds[1]); control.step = "any";
      control.value = String(edit.params[name]); control.disabled = shared.busy;
      control.addEventListener("input", () => {
        edit.params[name] = control.value === "" ? NaN : Number(control.value);
        invalidateAudioPlan(state); render.disabled = true;
      });
      shell.append(control); parameters.append(shell);
    });
    copy.append(parameters);
    const actions = element("div", "creator-actions");
    const up = button("↑", "button secondary");
    const down = button("↓", "button secondary");
    const remove = button("Remove", "button danger");
    up.title = "Move earlier";
    down.title = "Move later";
    up.disabled = shared.busy || index === 0;
    down.disabled = shared.busy || index === state.edits.length - 1;
    remove.disabled = shared.busy;
    up.addEventListener("click", () => {
      [state.edits[index - 1], state.edits[index]] = [state.edits[index], state.edits[index - 1]];
      state.plan = null;
      draw();
    });
    down.addEventListener("click", () => {
      [state.edits[index + 1], state.edits[index]] = [state.edits[index], state.edits[index + 1]];
      state.plan = null;
      draw();
    });
    remove.addEventListener("click", () => {
      state.edits.splice(index, 1);
      state.plan = null;
      state.planSignature = null;
      draw();
    });
    actions.append(up, down, remove);
    row.append(copy, actions);
    chain.append(row);
  });
  editor.append(chain);

  const actionRow = element("div", "creator-actions");
  const check = button(shared.busy ? "Working…" : "Check edit", "button secondary");
  const render = button("Render new file", "button primary");
  check.disabled = shared.busy || !state.sourceArtifactId;
  render.disabled = shared.busy || state.plan === null;
  const signature = () => JSON.stringify({ source: state.sourceArtifactId, edits: state.edits, format: state.outputFormat });
  check.addEventListener("click", () => deps.run("media.audio dry run", (signal) => deps.client.dryRunAudio({
    sourceArtifactId: state.sourceArtifactId,
    edits: activeAudioEdits(state.edits),
    outputFormat: state.outputFormat,
    signal
  }), (value) => {
    state.plan = value;
    state.planSignature = signature();
  }));
  render.addEventListener("click", () => {
    if (state.planSignature !== signature()) {
      shared.error = new Error("The edit chain changed. Check it again before rendering.");
      draw();
      return;
    }
    const operationId = deps.makeIdentity("media-audio-operation");
    state.operationId = operationId;
    deps.run("media.audio render", (signal) => deps.client.renderAudio({
      sourceArtifactId: state.sourceArtifactId,
      edits: activeAudioEdits(state.edits),
      outputFormat: state.outputFormat,
      operationId,
      idempotencyKey: deps.makeIdentity("media-audio-idempotency"),
      signal
    }), () => deps.notify("Audio render completed and was saved in your Media library."));
  });
  actionRow.append(check, render);
  editor.append(actionRow);

  const inspector = element("aside", "panel creator-inspector");
  inspector.append(element("span", "panel-kicker", "CURRENT EDIT"));
  if (!shared.audioCapabilities?.available) {
    inspector.append(element("p", "inline-error", `Audio editing is blocked: ${(shared.audioCapabilities?.missing ?? []).join(", ") || "required shared dependencies are unavailable"}.`));
  } else {
    inspector.append(element("span", "status-chip ready", "Audio processing ready"));
  }
  if (shared.error) inspector.append(element("p", "inline-error", shared.error.message || String(shared.error)));
  if (shared.result) inspector.append(resultPanel("LATEST AUDIO RESULT", shared.result));
  else inspector.append(element("p", "creator-empty-copy", "Edits run in order and save a new file. Your original is preserved."));
  if (state.operationId) {
    const operations = element("div", "creator-actions");
    const refresh = button("Refresh operation", "button secondary");
    const recover = button("Recover", "button secondary");
    refresh.disabled = shared.busy;
    recover.disabled = shared.busy;
    refresh.addEventListener("click", () => deps.run("media.audio operation", (signal) => deps.client.readAudioOperation(state.operationId, { signal })));
    recover.addEventListener("click", () => deps.run("media.audio recovery", (signal) => deps.client.recoverAudio(state.operationId, { signal })));
    operations.append(refresh, recover);
    inspector.append(operations);
  }
  wrapper.append(editor, inspector);
  return wrapper;
}

function invalidateFinish(shared) {
  shared.finish.analysis = null;
  shared.finish.analysisSignature = null;
  shared.error = null;
}

function optionalNumberField({ target, key, label, help = "Blank leaves this transform unchanged.", minimum, maximum, step = "any", disabled, shared, onUpdate = null, optional = true }) {
  const shell = field(label, help);
  const control = input("number");
  control.min = String(minimum);
  control.max = String(maximum);
  control.step = String(step);
  control.value = target[key] == null ? "" : String(target[key]);
  control.placeholder = optional ? "Unchanged" : "Required";
  control.required = !optional;
  control.disabled = disabled;
  control.addEventListener("input", () => {
    if (control.value === "" && optional) delete target[key];
    else if (control.value === "") return;
    else target[key] = Number(control.value);
    onUpdate?.(control.value === "" ? null : Number(control.value));
    invalidateFinish(shared);
  });
  if (!optional) {
    control.addEventListener("blur", () => {
      if (control.value === "") control.value = String(target[key]);
    });
  }
  shell.append(control);
  return shell;
}

function transformSection(title, description) {
  const section = element("section", "finish-transform-section");
  const heading = element("div", "creator-section-heading");
  const copy = element("div", "");
  copy.append(element("h3", "", title), element("p", "", description));
  heading.append(copy);
  section.append(heading);
  return section;
}

function createTypedTransforms(shared, draw) {
  const state = shared.finish;
  const plan = state.plan;
  const wrapper = element("div", "finish-transform-stack");
  if (plan.mode === "remux") {
    const notice = transformSection("Transforms", "Remux preserves the streams and does not accept trim, audio, or video transforms.");
    notice.append(element("span", "status-chip", "Stream copy only"));
    wrapper.append(notice);
    return wrapper;
  }

  const trim = transformSection("Trim", "Choose a start point, a duration, or both. The source artifact remains immutable.");
  const trimGrid = element("div", "creator-form-grid two");
  trimGrid.append(
    optionalNumberField({ target: plan.trim, key: "start_seconds", label: "Start (seconds)", minimum: 0, maximum: 604800, step: 0.01, disabled: shared.busy, shared }),
    optionalNumberField({ target: plan.trim, key: "duration_seconds", label: "Duration (seconds)", minimum: 0.01, maximum: 604800, step: 0.01, disabled: shared.busy, shared })
  );
  trim.append(trimGrid);
  wrapper.append(trim);

  const audioAllowed = plan.mode !== "add_audio";
  const audio = transformSection("Audio processing", audioAllowed
    ? "These finishing controls use the shared media tools."
    : "Add audio keeps the added track unchanged; shared audio transforms are not accepted in this mode.");
  if (!audioAllowed) {
    audio.append(element("span", "status-chip", "Unavailable in Add Audio"));
  } else {
    const audioGrid = element("div", "creator-form-grid");
    const audioSpecs = [
      ["fade_in_seconds", "Fade in (seconds)", 0.01, 600, 0.01],
      ["fade_out_seconds", "Fade out (seconds)", 0.01, 600, 0.01],
      ["gain_db", "Gain (dB)", -60, 30, 0.1],
      ["target_lufs", "Target loudness (LUFS)", -36, -5, 0.1],
      ["true_peak_db", "True peak (dB)", -9, 0, 0.1],
      ["loudness_range_lu", "Loudness range (LU)", 1, 50, 0.1],
      ["limiter_db", "Limiter ceiling (dB)", -24, 0, 0.1],
      ["highpass_hz", "High-pass (Hz)", 10, 20000, 1],
      ["lowpass_hz", "Low-pass (Hz)", 20, 48000, 1],
      ["denoise_db", "Denoise floor (dB)", -80, -20, 0.1],
      ["tempo", "Tempo", 0.5, 2, 0.01]
    ];
    audioSpecs.forEach(([key, label, minimum, maximum, step]) => {
      audioGrid.append(optionalNumberField({
        target: plan.audio, key, label, minimum, maximum, step, disabled: shared.busy, shared,
        onUpdate: key === "tempo" ? (value) => {
          if (value === null) delete plan.audio.pitch_policy;
          else plan.audio.pitch_policy = "preserve_pitch";
        } : null
      }));
    });
    audio.append(audioGrid);

    const compressor = element("div", "finish-transform-subsection");
    const compressorToggle = element("label", "creator-check");
    const compressorCheck = input("checkbox");
    compressorCheck.className = "creator-checkbox";
    compressorCheck.checked = Object.hasOwn(plan.audio, "compressor");
    compressorCheck.disabled = shared.busy;
    compressorToggle.append(compressorCheck, element("span", "", "Enable compressor"));
    compressorCheck.addEventListener("change", () => {
      if (compressorCheck.checked) {
        plan.audio.compressor = { threshold_db: -20, ratio: 4, attack_ms: 10, release_ms: 150, makeup_db: 0 };
      } else {
        delete plan.audio.compressor;
      }
      invalidateFinish(shared);
      draw();
    });
    compressor.append(compressorToggle);
    if (plan.audio.compressor) {
      const compressorGrid = element("div", "creator-form-grid");
      [["threshold_db", "Threshold (dB)", -60, 0, 0.1], ["ratio", "Ratio", 1, 20, 0.1],
        ["attack_ms", "Attack (ms)", 0.01, 2000, 0.01], ["release_ms", "Release (ms)", 1, 9000, 1],
        ["makeup_db", "Makeup gain (dB)", 0, 30, 0.1]].forEach(([key, label, minimum, maximum, step]) => {
        compressorGrid.append(optionalNumberField({
          target: plan.audio.compressor, key, label, help: "Required while the compressor is enabled.",
          minimum, maximum, step, disabled: shared.busy, shared, optional: false
        }));
      });
      compressor.append(compressorGrid);
    }
    audio.append(compressor);

    const equalizer = element("div", "finish-transform-subsection");
    const equalizerHeading = element("div", "creator-section-heading");
    const equalizerCopy = element("div", "");
    const bands = Array.isArray(plan.audio.equalizer) ? plan.audio.equalizer : [];
    equalizerCopy.append(element("h4", "", `Equalizer bands (${bands.length}/16)`), element("p", "", "Each band controls center frequency, width, and gain."));
    const addBand = button("Add EQ band", "button secondary");
    addBand.disabled = shared.busy || bands.length >= 16;
    addBand.addEventListener("click", () => {
      if (!Array.isArray(plan.audio.equalizer)) plan.audio.equalizer = [];
      plan.audio.equalizer.push({ frequency_hz: 1000, width_q: 1, gain_db: 0 });
      invalidateFinish(shared);
      draw();
    });
    equalizerHeading.append(equalizerCopy, addBand);
    equalizer.append(equalizerHeading);
    bands.forEach((band, index) => {
      const row = element("div", "finish-equalizer-row");
      row.append(
        optionalNumberField({ target: band, key: "frequency_hz", label: `Band ${index + 1} frequency (Hz)`, help: "Required for this EQ band.", minimum: 10, maximum: 48000, step: 1, disabled: shared.busy, shared, optional: false }),
        optionalNumberField({ target: band, key: "width_q", label: "Width (Q)", help: "Required for this EQ band.", minimum: 0.1, maximum: 20, step: 0.1, disabled: shared.busy, shared, optional: false }),
        optionalNumberField({ target: band, key: "gain_db", label: "Gain (dB)", help: "Required for this EQ band.", minimum: -24, maximum: 24, step: 0.1, disabled: shared.busy, shared, optional: false })
      );
      const remove = button("Remove band", "button danger");
      remove.disabled = shared.busy;
      remove.addEventListener("click", () => {
        plan.audio.equalizer.splice(index, 1);
        if (!plan.audio.equalizer.length) delete plan.audio.equalizer;
        invalidateFinish(shared);
        draw();
      });
      row.append(remove);
      equalizer.append(row);
    });
    audio.append(equalizer);
  }
  wrapper.append(audio);

  const videoAllowed = !["audio_finish", "extract_audio"].includes(plan.mode);
  const video = transformSection("Video processing", videoAllowed
    ? "Use the provided resize and image controls. Custom filter expressions are not accepted."
    : "This audio-only mode does not accept video transforms.");
  if (!videoAllowed) {
    video.append(element("span", "status-chip", "Audio-only mode"));
  } else {
    const resize = element("div", "finish-transform-subsection");
    const resizeToggle = element("label", "creator-check");
    const resizeCheck = input("checkbox");
    resizeCheck.className = "creator-checkbox";
    resizeCheck.checked = Object.hasOwn(plan.video, "width") && Object.hasOwn(plan.video, "height");
    resizeCheck.disabled = shared.busy;
    resizeToggle.append(resizeCheck, element("span", "", "Resize output"));
    resizeCheck.addEventListener("change", () => {
      if (resizeCheck.checked) Object.assign(plan.video, { width: 1920, height: 1080, fit: "contain" });
      else {
        delete plan.video.width;
        delete plan.video.height;
        delete plan.video.fit;
      }
      invalidateFinish(shared);
      draw();
    });
    resize.append(resizeToggle);
    if (resizeCheck.checked) {
      const resizeGrid = element("div", "creator-form-grid");
      resizeGrid.append(
        optionalNumberField({ target: plan.video, key: "width", label: "Width (even pixels)", help: "Required while resize is enabled.", minimum: 16, maximum: 16384, step: 2, disabled: shared.busy, shared, optional: false }),
        optionalNumberField({ target: plan.video, key: "height", label: "Height (even pixels)", help: "Required while resize is enabled.", minimum: 16, maximum: 16384, step: 2, disabled: shared.busy, shared, optional: false })
      );
      const fitField = field("Fit");
      const fitControl = select([{ value: "contain" }, { value: "cover" }, { value: "stretch" }], plan.video.fit ?? "contain");
      fitControl.disabled = shared.busy;
      fitControl.addEventListener("change", () => { plan.video.fit = fitControl.value; invalidateFinish(shared); });
      fitField.append(fitControl);
      resizeGrid.append(fitField);
      resize.append(resizeGrid);
    }
    video.append(resize);
    const videoGrid = element("div", "creator-form-grid");
    [["fps", "Frame rate (fps)", 1, 240, 0.01], ["sharpen", "Sharpen", 0, 2, 0.01],
      ["denoise", "Denoise", 0, 10, 0.01], ["brightness", "Brightness", -1, 1, 0.01],
      ["contrast", "Contrast", 0.01, 2, 0.01], ["saturation", "Saturation", 0.01, 3, 0.01]].forEach(([key, label, minimum, maximum, step]) => {
      videoGrid.append(optionalNumberField({ target: plan.video, key, label, minimum, maximum, step, disabled: shared.busy, shared }));
    });
    video.append(videoGrid);
  }
  wrapper.append(video);
  return wrapper;
}

function createExpertTransforms(shared, draw) {
  const state = shared.finish;
  const details = element("details", "creator-advanced finish-expert-transforms");
  details.append(element("summary", "", "Expert JSON fallback"));
  details.append(element("p", "creator-empty-copy", "Use the documented settings object. Custom FFmpeg arguments and filter expressions are not accepted."));
  const grid = element("div", "creator-form-grid");
  [["trim", "Trim JSON"], ["audio", "Audio JSON"], ["video", "Video JSON"]].forEach(([key, label]) => {
    const shell = field(label, `Exact declarative plan.${key} object.`);
    const control = element("textarea", "creator-input creator-code-editor compact");
    control.rows = 6;
    control.spellcheck = false;
    control.value = JSON.stringify(state.plan[key], null, 2);
    control.disabled = shared.busy || state.plan.mode === "remux" ||
      (key === "audio" && state.plan.mode === "add_audio") ||
      (key === "video" && ["audio_finish", "extract_audio"].includes(state.plan.mode));
    control.addEventListener("change", () => {
      try {
        const parsed = JSON.parse(control.value);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new TypeError(`${label} must be a JSON object.`);
        state.plan[key] = parsed;
        invalidateFinish(shared);
        draw();
      } catch (error) {
        shared.error = error;
        draw();
      }
    });
    shell.append(control);
    grid.append(shell);
  });
  details.append(grid);
  return details;
}

export function createCompositionEditor(shared, draw, deps = {}) {
  const plan = shared.finish.plan, composition = plan.composition;
  const section = transformSection("Compose audio", "Arrange 2–64 saved audio segments. Trim and gain apply before the crossfade. Zero crossfade joins without overlap; originals stay unchanged.");
  section.classList.add("finish-composition");
  const changed = () => { plan.input_artifact_id = composition.segments[0].artifact_id; invalidateFinish(shared); };
  const titleField = field("Title"); const title = input(); title.value = composition.title; title.maxLength = 120; title.disabled = shared.busy;
  title.addEventListener("input", () => { composition.title = title.value; changed(); }); titleField.append(title);
  section.append(titleField, optionalNumberField({target:composition,key:"crossfade_seconds",label:"Crossfade (seconds)",help:"Overlap between segments, from 0 to 30 seconds.",minimum:0,maximum:30,step:0.01,optional:false,disabled:shared.busy,shared}));
  composition.segments.forEach((segment,index) => {
    const details = element("details", "creator-advanced"); details.open = composition.segments.length <= 2;
    details.append(element("summary", "", `Segment ${index+1}${segment.label ? ` · ${segment.label}` : ""}`));
    const grid = element("div", "creator-form-grid two");
    for (const [key,label,maximum] of [["artifact_id","Audio artifact ID",71],["label","Label",200]]) {
      const shell=field(key==="artifact_id"?"Audio clip":label,"",key==="artifact_id"?"div":"label"); const control=input(); control.value=segment[key]; control.maxLength=maximum; control.disabled=shared.busy;
      control.addEventListener("input",()=>{segment[key]=control.value;changed();});if(key==="artifact_id")appendMediaChoice(shell,control,shared,deps,`Audio clip ${index+1}`,"audio",`segment:${index}:artifact_id`);else shell.append(control);grid.append(shell);
    }
    for (const [key,label,minimum,maximum,optional] of [["start_seconds","Start (seconds)",0,604800,false],["end_seconds","End (seconds)",0,604800,true],["gain_db","Gain (dB)",-48,24,false]]) {
      grid.append(optionalNumberField({target:segment,key,label,help:key === "end_seconds" ? "Blank uses the end of the source." : key === "gain_db" ? "0 keeps the original level." : "0 starts at the beginning.",minimum,maximum,step:0.01,optional,disabled:shared.busy,shared}));
    }
    const actions=element("div","creator-actions");
    for (const [label,offset] of [["Move up",-1],["Move down",1]]) {
      const move=button(label,"button secondary");move.disabled=shared.busy || index+offset<0 || index+offset>=composition.segments.length;
      move.addEventListener("click",()=>{[composition.segments[index],composition.segments[index+offset]]=[composition.segments[index+offset],composition.segments[index]];changed();draw();});actions.append(move);
    }
    const remove=button("Remove","button secondary");remove.disabled=shared.busy || composition.segments.length<=2;
    remove.addEventListener("click",()=>{composition.segments.splice(index,1);changed();draw();});actions.append(remove);
    details.append(grid,actions);section.append(details);
  });
  const add=button("Add segment","button secondary");add.disabled=shared.busy || composition.segments.length>=64;
  add.addEventListener("click",()=>{composition.segments.push({artifact_id:"",start_seconds:0,end_seconds:null,gain_db:0,label:""});changed();draw();});section.append(add);
  const loudness=element("section","creator-form-grid");
  loudness.append(optionalNumberField({target:plan.audio,key:"target_lufs",label:"Target loudness (LUFS)",minimum:-36,maximum:-5,step:0.5,disabled:shared.busy,shared}));
  loudness.append(optionalNumberField({target:plan.audio,key:"true_peak_db",label:"True peak ceiling (dB)",minimum:-9,maximum:0,step:0.1,disabled:shared.busy,shared}));
  loudness.append(optionalNumberField({target:plan.audio,key:"loudness_range_lu",label:"Loudness range (LU)",minimum:1,maximum:50,step:0.5,disabled:shared.busy,shared}));
  section.append(element("p","creator-field-help","Leave target loudness blank to skip normalization. Peak and range settings apply only when a target is set."),loudness);
  return section;
}

function createFinishEditor(deps, shared, draw) {
  const state = shared.finish;
  const wrapper = element("div", "creator-editor-layout");
  const editor = element("section", "panel creator-form-panel");
  editor.append(element("span", "panel-kicker", "FINISH & CONVERT"));
  const matrix = shared.finishCapabilities?.capability_matrix;

  const inspection = ["measure_loudness", "extract_frame"].includes(state.plan.mode);
  const modeField = field("Mode", "The mode determines valid transform and codec combinations.");
  const mode = select((matrix?.modes ?? []).map((value) => ({ value, label: readableName(value) })), state.plan.mode);
  mode.disabled = shared.busy;
  mode.addEventListener("change", () => {
    state.plan = setFinishMode(state.plan, mode.value);
    invalidateFinish(shared);
    draw();
  });
  modeField.append(mode);

  const inputField = field("Primary media *", "Choose an audio or video item from Media.", "div");
  const primary = input();
  primary.value = state.plan.input_artifact_id;
  primary.disabled = shared.busy || state.plan.mode === "audio_compose";
  primary.addEventListener("input", () => {
    state.plan.input_artifact_id = primary.value.trim();
    invalidateFinish(shared);
  });
  appendMediaChoice(inputField,primary,shared,deps,"Primary media","all","primary");
  const basics = element("div", "creator-form-grid two");
  basics.append(modeField);
  if (state.plan.mode !== "audio_compose") basics.append(inputField);
  if (["replace_audio", "add_audio"].includes(state.plan.mode)) {
    const secondaryField = field("Additional audio *", "Choose replacement or added audio from Media.", "div");
    const secondary = input();
    secondary.value = state.plan.secondary_audio_artifact_id || "";
    secondary.disabled = shared.busy;
    secondary.addEventListener("input", () => {
      state.plan.secondary_audio_artifact_id = secondary.value.trim();
      invalidateFinish(shared);
    });
    appendMediaChoice(secondaryField,secondary,shared,deps,"Additional audio","audio","secondary");
    basics.append(secondaryField);
  }
  editor.append(basics);

  if (state.plan.mode === "audio_compose") editor.append(createCompositionEditor(shared, draw, deps));
  else if (inspection) {
    const grid = element("div", "creator-form-grid two");
    const numbers = [["trim", "start_seconds", state.plan.mode === "extract_frame" ? "Frame time (seconds)" : "Start (seconds)", 0, 604800, .001]];
    if (state.plan.mode === "extract_frame") numbers.push(["video", "width", "Maximum width (pixels)", 64, 4096, 2]);
    else numbers.push(["trim", "duration_seconds", "Duration (seconds)", .001, 604800, .001]);
    for (const [group, key, label, min, max, step] of numbers) {
      const shell = field(label, key === "duration_seconds" ? "Blank measures to the end." : key === "width" ? "Aspect ratio retained; height is limited to 4096 pixels." : "Seconds from the start of the source.");
      const control = input("number"); control.min = String(min); control.max = String(max); control.step = String(step); control.value = state.plan[group][key] ?? ""; control.disabled = shared.busy;
      control.addEventListener("input", () => { if (!control.value.trim() && key === "duration_seconds") delete state.plan[group][key]; else state.plan[group][key] = control.value.trim() ? Number(control.value) : NaN; invalidateFinish(shared); }); shell.append(control); grid.append(shell);
    }
    editor.append(grid, element("p", "inline-notice", state.plan.mode === "extract_frame" ? "Save one JPEG in Media. The source remains unchanged." : "Measure the first audio stream using EBU R128 and true-peak analysis. Save a report; source audio remains unchanged."));
  } else editor.append(createTypedTransforms(shared, draw), createExpertTransforms(shared, draw));

  const output = element("section", "finish-output-grid");
  output.append(element("h3", "", "Output"));
  const outputGrid = element("div", "creator-form-grid");
  const specs = [
    ["container", "Container", matrix?.containers ?? [], false],
    ["audio_codec", "Audio codec", matrix?.audio_codecs ?? [], true],
    ["video_codec", "Video codec", matrix?.video_codecs ?? [], true]
  ];
  specs.forEach(([key, label, values, nullable]) => {
    values = values.filter(value => !["json", "jpg", "mjpeg"].includes(value));
    if (inspection) { values = state.plan.output[key] === null ? [] : [state.plan.output[key]]; nullable = state.plan.output[key] === null; }
    if (state.plan.mode === "audio_compose") {
      if (key === "video_codec") values = [];
      if (key === "audio_codec") { values = values.filter(value => value !== "copy"); nullable = false; }
    }
    const shell = field(label);
    const options = [...(nullable ? [{ value: "", label: "None" }] : []), ...values.map((value) => ({ value, label: value }))];
    const control = select(options, state.plan.output[key] ?? "");
    control.disabled = shared.busy;
    control.addEventListener("change", () => {
      state.plan.output[key] = nullable && control.value === "" ? null : control.value;
      if (key === "audio_codec" && [null, "copy"].includes(state.plan.output[key])) state.plan.audio = {};
      if (key === "video_codec" && [null, "copy"].includes(state.plan.output[key])) state.plan.video = {};
      invalidateFinish(shared);
      if (["audio_codec", "video_codec"].includes(key)) draw();
    });
    shell.append(control);
    outputGrid.append(shell);
  });
  [["sample_rate_hz", "Sample rate"], ["channels", "Channels"]].forEach(([key, label]) => {
    const shell = field(label, "Blank keeps the source/default.");
    const control = input("number");
    control.value = state.plan.output[key] ?? "";
    control.disabled = shared.busy;
    control.addEventListener("input", () => {
      state.plan.output[key] = control.value === "" ? null : Number(control.value);
      invalidateFinish(shared);
    });
    shell.append(control);
    outputGrid.append(shell);
  });
  const pixelField = field("Pixel format", "Blank when no video codec is selected.");
  const pixel = select([
    { value: "", label: "None" }, { value: "yuv420p" }, { value: "yuv422p" },
    { value: "yuv444p" }, { value: "yuv420p10le" }
  ], state.plan.output.pixel_format ?? "");
  pixel.disabled = shared.busy;
  pixel.addEventListener("change", () => {
    state.plan.output.pixel_format = pixel.value || null;
    invalidateFinish(shared);
  });
  pixelField.append(pixel);
  outputGrid.append(pixelField);
  output.append(outputGrid);
  if (!inspection) editor.append(output);

  const execution = element("details", "creator-advanced");
  execution.append(element("summary", "", "Execution limits"));
  const executionGrid = element("div", "creator-form-grid");
  [["threads", "CPU threads", 1, 32], ["timeout_seconds", "Timeout seconds", 1, 86395]].forEach(([key, label, minimum, maximum]) => {
    const shell = field(label, `${minimum} to ${maximum}`);
    const control = input("number");
    control.min = String(minimum);
    control.max = String(maximum);
    control.value = String(state.plan.execution[key]);
    control.disabled = shared.busy;
    control.addEventListener("input", () => {
      state.plan.execution[key] = Number(control.value);
      invalidateFinish(shared);
    });
    shell.append(control);
    executionGrid.append(shell);
  });
  const durationField = field("Replacement duration policy");
  const duration = select([
    { value: "shortest", label: "Stop at shortest stream" },
    { value: "preserve_video", label: "Preserve video duration" }
  ], state.plan.execution.overwrite_audio_duration_policy);
  duration.disabled = shared.busy;
  duration.addEventListener("change", () => {
    state.plan.execution.overwrite_audio_duration_policy = duration.value;
    invalidateFinish(shared);
  });
  durationField.append(duration);
  executionGrid.append(durationField);
  execution.append(executionGrid);
  editor.append(execution);

  const signature = () => JSON.stringify(state.plan);
  const actions = element("div", "creator-actions");
  const analyze = button(shared.busy ? "Working…" : inspection ? "Check request" : "Analyze finish", "button secondary");
  const submit = button(state.plan.mode === "measure_loudness" ? "Measure loudness" : state.plan.mode === "extract_frame" ? "Save frame" : "Finish media", "button primary");
  analyze.disabled = shared.busy;
  submit.disabled = shared.busy || state.analysis === null;
  analyze.addEventListener("click", () => deps.run("media.finish analysis", (signal) => deps.client.analyzeFinish(state.plan, { signal }), (value) => {
    state.analysis = value;
    state.analysisSignature = signature();
  }));
  submit.addEventListener("click", () => {
    if (state.analysisSignature !== signature()) {
      shared.error = new Error("The finish plan changed. Analyze it again before execution.");
      draw();
      return;
    }
    const operationId = deps.makeIdentity("media-finish-operation");
    state.operationId = operationId;
    deps.run("media.finish submission", (signal) => deps.client.submitFinish({
      plan: state.plan,
      operationId,
      idempotencyKey: deps.makeIdentity("media-finish-idempotency"),
      signal
    }), (value) => {
      state.generation = value.operation?.generation ?? null;
      deps.notify("Finished-media operation submitted.");
    });
  });
  actions.append(analyze, submit);
  editor.append(actions);

  const inspector = element("aside", "panel creator-inspector");
  inspector.append(element("span", "panel-kicker", "SAVED RESULT"));
  const availability = shared.finishCapabilities?.availability;
  inspector.append(element("span", `status-chip ${availability?.available ? "ready" : "warning"}`, availability?.available ? "FFmpeg pipeline ready" : "Pipeline blocked"));
  if (availability?.blockers?.length) inspector.append(element("p", "inline-error", availability.blockers.join(", ")));
  if (shared.error) inspector.append(element("p", "inline-error", shared.error.message || String(shared.error)));
  if (shared.result) {
    const receipt = shared.result.operation?.final_receipt;
    const measurement = receipt?.measurement;
    if (measurement) {
      inspector.append(element("h3", "", "Loudness report"));
      for (const [key, label, unit] of [["integrated_lufs", "Integrated loudness", "LUFS"], ["loudness_range_lu", "Loudness range", "LU"], ["true_peak_dbtp", "True peak", "dBTP"]])
        inspector.append(element("p", "", `${label}: ${typeof measurement[key] === "number" ? `${measurement[key]} ${unit}` : "Not measurable (silence)"}`));
    }
    if (receipt?.output_artifact_id && /^sha256:[a-f0-9]{64}$/.test(receipt.output_artifact_id)) {
      const link = element("a", "button secondary", measurement ? "Download report" : "Open output"); link.href = nativeArtifactContentPath(receipt.output_artifact_id);
      link.target = "_blank"; link.rel = "noopener"; if (measurement) link.download = "loudness-report.json"; inspector.append(link);
    }
    if (inspection) { const details = element("details", "creator-advanced"); details.append(element("summary", "", "Operation details"), resultPanel("RESULT", shared.result)); inspector.append(details); }
    else inspector.append(resultPanel("LATEST FINISH RESULT", shared.result));
  }
  else inspector.append(element("p", "creator-empty-copy", "Analyze is effect-free. It verifies inputs, codecs, temporary space, resource bounds, and executable availability."));
  if (state.operationId) {
    const operations = element("div", "creator-actions");
    const status = button("Refresh status", "button secondary");
    const events = button("Read events", "button secondary");
    const recover = button("Recover", "button secondary");
    const cancel = button("Cancel", "button danger");
    [status, events, recover, cancel].forEach((control) => { control.disabled = shared.busy; });
    status.addEventListener("click", () => deps.run("media.finish status", (signal) => deps.client.readFinishStatus(state.operationId, { signal })));
    events.addEventListener("click", () => deps.run("media.finish events", (signal) => deps.client.readFinishEvents(state.operationId, {
      afterCursor: 0, limit: 200, generation: state.generation, signal
    })));
    const terminal = ["completed", "failed", "cancelled"].includes(shared.result?.operation?.state);
    recover.disabled = shared.busy || terminal; cancel.disabled = shared.busy || terminal;
    recover.addEventListener("click", () => deps.run("media.finish recovery", (signal) => deps.client.recoverFinish(state.operationId, { signal })));
    cancel.addEventListener("click", () => deps.run("media.finish cancellation", (signal) => deps.client.cancelFinish(state.operationId, { signal })));
    operations.append(status, events, recover, cancel);
    inspector.append(operations);
  }
  wrapper.append(editor, inspector);
  return wrapper;
}

export function createFinishWorkspaceRenderer(dependencies) {
  const requiredFunctions = ["panel", "selectedArtifactId", "makeIdentity", "notify", "reportError"];
  if (!dependencies?.client || !dependencies?.effects || !dependencies?.limits ||
      requiredFunctions.some((name) => typeof dependencies[name] !== "function")) {
    throw new TypeError("finish workspace dependencies are invalid");
  }
  return function renderFinishWorkspace() {
    const lifecycle = createLifecycle(dependencies.reportError);
    const selected = dependencies.selectedArtifactId() || "";
    const shared = {
      mediaPickers: [], mediaNames: {}, mediaPickerViews: {},
      view: "audio",
      status: "loading",
      error: null,
      result: null,
      busy: false,
      audioCapabilities: null,
      finishCapabilities: null,
      audio: {
        sourceArtifactId: selected,
        outputFormat: "wav",
        edits: [],
        effectName: null,
        effectDraft: null,
        waveform: null,
        mediaElement: null,
        mediaSourceArtifactId: null,
        playheadSec: 0,
        pendingSeekSec: null,
        selectionStartSec: null,
        selectionEndSec: null,
        selectionAnchorSec: null,
        zoom: 1,
        transportError: null,
        transportRefs: null,
        plan: null,
        planSignature: null,
        operationId: null
      },
      finish: {
        plan: defaultFinishPlan(selected),
        analysis: null,
        analysisSignature: null,
        operationId: null,
        generation: null
      }
    };

    function run(context, operation, onSuccess = null) {
      if (shared.busy) return;
      shared.busy = true;
      shared.error = null;
      draw();
      lifecycle.run(context, operation, (value) => {
        shared.busy = false;
        shared.result = value;
        onSuccess?.(value);
        draw();
      }, (error) => {
        shared.busy = false;
        shared.error = error;
        draw();
      });
    }

    const editorDependencies = {
      ...dependencies,
      run
    };

    function draw() {
      if (!lifecycle.isActive()) return;
      shared.mediaPickers.forEach(p=>p.dispose());shared.mediaPickers=[];
      const panel = dependencies.panel();
      panel.replaceChildren();
      const stack = element("div", "creator-workspace-stack");
      const header = element("header", "creator-workspace-header");
      const copy = element("div", "creator-workspace-heading");
      copy.append(
        element("span", "panel-kicker", "SHARED MEDIA SERVICES"),
        element("h2", "", "Audio Edit & Finish"),
        element("p", "", "Edit and finish saved audio. Processing saves new versions and keeps your originals.")
      );
      const truth = element("div", "creator-chip-row");
      truth.append(
        element("span", "status-chip ready", "Built-in processing"),
        element("span", "status-chip", "Uses CPU"),
        element("span", "status-chip", "Uses saved media")
      );
      header.append(copy, truth);
      stack.append(header);
      const tabs = element("div", "creator-local-tabs");
      tabs.setAttribute("role", "tablist");
      [["audio", "Audio Editor"], ["finish", "Finish & Convert"]].forEach(([id, label]) => {
        const control = button(label, "creator-local-tab");
        control.setAttribute("role", "tab");
        control.setAttribute("aria-selected", String(shared.view === id));
        control.tabIndex = shared.view === id ? 0 : -1;
        control.addEventListener("click", () => {
          if (id !== "audio") shared.audio.mediaElement?.pause();
          shared.view = id;
          shared.error = null;
          shared.result = null;
          draw();
        });
        tabs.append(control);
      });
      stack.append(tabs);
      if (shared.status === "loading") {
        const loading = element("section", "panel creator-loading-panel");
        loading.setAttribute("aria-busy", "true");
        loading.append(element("p", "", "Reading shared audio and finished-media capabilities…"));
        stack.append(loading);
      } else if (shared.status === "error") {
        const error = element("section", "panel creator-error-panel");
        error.append(element("p", "inline-error", shared.error?.message || "Media processing services are unavailable."));
        const retry = button("Try again", "button primary");
        retry.addEventListener("click", load);
        error.append(retry);
        stack.append(error);
      } else {
        stack.append(shared.view === "audio"
          ? createAudioEditor(editorDependencies, shared, draw)
          : createFinishEditor(editorDependencies, shared, draw));
      }
      panel.append(stack);
    }

    function load() {
      shared.status = "loading";
      shared.error = null;
      draw();
      lifecycle.run("media processing workspace load", (signal) => Promise.all([
        dependencies.client.audioCapabilities({ signal }),
        dependencies.client.finishCapabilities({ signal })
      ]), ([audioCapabilities, finishCapabilities]) => {
        shared.audioCapabilities = audioCapabilities;
        shared.finishCapabilities = finishCapabilities;
        const firstReady = Object.entries(audioCapabilities.output_formats).find(([, ready]) => ready)?.[0];
        if (firstReady) shared.audio.outputFormat = firstReady;
        shared.status = "ready";
        draw();
      }, (error) => {
        shared.status = "error";
        shared.error = error;
        draw();
      });
    }

    load();
    return {
      dispose: () => {
        shared.mediaPickers.forEach(p=>p.dispose());
        releaseAudioTransport(shared.audio);
        lifecycle.dispose();
      },
      suspend: () => {
        shared.busy = false;
        shared.mediaPickers.forEach(p=>p.dispose());
        shared.audio.mediaElement?.pause();
        lifecycle.suspend();
      },
      resume: () => {
        shared.busy = false;
        lifecycle.resume();
        load();
      },
      // This workspace owns its capability and operation reads. Global resource
      // updates must not remount it, abort submissions, or discard local drafts.
      onProductState() {}
    };
  };
}
