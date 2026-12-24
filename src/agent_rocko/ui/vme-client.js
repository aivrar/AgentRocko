import { validateProductOperationSnapshot } from "./operations-view-model.js";

"use strict";
import { validateASRRequest } from "./asr-validation.js";

import { ASR_SIZES, isASRChoice, isASRReceiptChoice } from "./asr-choices.js";

const PROJECTS_PATH = "/vme/projects";
const TIMELINE_PATH = "/vme/timeline";
const RENDER_PATH = "/vme/render";
const AUDIO_PATH = "/vme/audio";
const BEATS_PATH = "/vme/beats";
const TRANSCRIPTION_PATH = "/vme/transcription";

const DEFAULT_REQUEST_TIMEOUT_MS = 5000;
const DEFAULT_EFFECT_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_PROJECT_BYTES = 8 * 1024 * 1024;
const MAX_AUDIO_REQUEST_BYTES = 1024 * 1024;
const MAX_BEAT_REQUEST_BYTES = 1024 * 1024;
const MAX_TRANSCRIPTION_REQUEST_BYTES = 2 * 1024 * 1024;
const MAX_INLINE_MEDIA_BYTES = 5 * 1024 * 1024;
const MAX_PROJECTS = 256;
const MAX_MEDIA_ITEMS = 10_000;
const MAX_CLIPS = 10_000;
const MAX_TRACKS = 201;
const MAX_TRANSITIONS = 10_000;
const MAX_TIMELINE_EVENTS = 1000;
const MAX_OPERATION_EVENTS = 10_000;
const MAX_SUBTITLE_CUES = 2000;
const MAX_SUBTITLE_BYTES = 2 * 1024 * 1024;

const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const GIT_COMMIT = /^[0-9a-f]{40}$/;
const ENTITY_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,95}$/;
const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const OPERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$/;
const GENERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const CHANGE_TOKEN = /^(?:current|named):sha256:[0-9a-f]{24}$/;
const PROJECT_NAME = /^[A-Za-z0-9][A-Za-z0-9._ -]{0,95}$/;
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/u;
const MULTILINE_CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/u;
const FORBIDDEN_SOURCE_FIELDS = new Set([
  "path", "source_path", "source_file", "file_path", "file", "thumb", "relative_path",
  "agent_rocko_authority"
]);
const TIMELINE_COMMAND_TYPES = new Set([
  "register_artifact", "remove_media", "insert_artifact_clip", "add_track",
  "update_track", "remove_track", "renumber_tracks", "duplicate_track", "add_clip", "add_graphic_card", "update_clip", "move_clip",
  "remove_clip", "resolve_placeholder", "add_transition", "update_transition",
  "remove_transition", "replace_timeline", "set_audio_ducking", "set_output", "set_subtitle_clips", "compound"
]);
const RENDER_STATES = new Set(["reserved", "completed", "failed", "cancelled", "indeterminate"]);
const RENDER_PHASES = new Set([
  "admitting", "queued", "running", "recovery_required", "recovery_queued",
  "recovering", "completed", "failed", "cancelled"
]);
const AUDIO_STATES = new Set(["reserved", "completed", "failed", "indeterminate"]);
const BEAT_STATES = new Set(["reserved", "completed", "failed", "cancelled", "indeterminate"]);
const PRODUCT_PHASE_SET = new Set([
  "validate", "dry_run", "submit", "admit", "start", "progress", "persist", "verify",
  "review", "complete", "cancel", "fail", "recover", "drain", "unload", "cleanup"
]);
const SAFE_CODE = /^[a-z][a-z0-9_.-]{0,127}$/;
const WHISPER_SIZES = new Set(ASR_SIZES);
const INLINE_MEDIA_TYPES = new Set([
  "audio/aac", "audio/flac", "audio/mp4", "audio/mpeg", "audio/ogg", "audio/opus",
  "audio/wav", "audio/webm", "audio/x-flac", "audio/x-m4a", "audio/x-wav",
  "image/bmp", "image/gif", "image/jpeg", "image/png", "image/tiff", "image/webp",
  "video/mp4", "video/quicktime", "video/webm", "video/x-matroska", "video/x-msvideo"
]);

class VMEProjectionError extends Error {
  constructor(message) {
    super(message);
    this.name = "VMEProjectionError";
  }
}

export class VMEClientError extends Error {
  constructor(message, { code = "vme.client_invalid_response", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "VMEClientError";
    this.code = code;
  }
}

function invalid(message) {
  throw new VMEProjectionError(message);
}

function record(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    invalid(`${name} must be an object`);
  }
  return value;
}

function exactRecord(value, name, required, optional = []) {
  const selected = record(value, name);
  const actual = Object.keys(selected).sort();
  const permitted = new Set([...required, ...optional]);
  if (required.some((field) => !Object.hasOwn(selected, field)) || actual.some((field) => !permitted.has(field))) {
    invalid(`${name} fields differ from the contract`);
  }
  return selected;
}

function inputRecord(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new TypeError(`${name} must be an object`);
  }
  return value;
}

function inputExact(value, name, required, optional = []) {
  const selected = inputRecord(value, name);
  const permitted = new Set([...required, ...optional]);
  if (required.some((field) => !Object.hasOwn(selected, field)) || Object.keys(selected).some((field) => !permitted.has(field))) {
    throw new TypeError(`${name} fields differ from the contract`);
  }
  return selected;
}

function boundedText(value, name, maximum = 2048, { empty = false } = {}) {
  if (
    typeof value !== "string" || value.length > maximum || (!empty && value.length === 0) ||
    CONTROL.test(value)
  ) invalid(`${name} must be bounded control-free text`);
  return value;
}

function inputText(value, name, maximum = 2048, { empty = false, allowWhitespace = false } = {}) {
  const pattern = allowWhitespace ? MULTILINE_CONTROL : CONTROL;
  if (
    typeof value !== "string" || value.length > maximum || (!empty && value.length === 0) ||
    pattern.test(value)
  ) throw new TypeError(`${name} must be bounded control-free text`);
  return value;
}

function integer(value, name, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) invalid(`${name} is invalid`);
  return value;
}

// Python emits wall-clock nanoseconds as JSON numbers. They are integral and
// finite, but contemporary epoch values exceed JavaScript's safe-integer range.
// Treat them as opaque ordering values; never use them as identifiers.
function jsonTimestamp(value, name, minimum = 1) {
  if (typeof value !== "number" || !Number.isFinite(value) || !Number.isInteger(value) || value < minimum) {
    invalid(`${name} is invalid`);
  }
  return value;
}

function inputInteger(value, name, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function finiteNumber(value, name, minimum, maximum) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < minimum || value > maximum) {
    invalid(`${name} must be a finite number in range`);
  }
  return value;
}

function inputNumber(value, name, minimum, maximum) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be a finite number within [${minimum}, ${maximum}]`);
  }
  return value;
}

function booleanValue(value, name) {
  if (typeof value !== "boolean") invalid(`${name} must be boolean`);
  return value;
}

function identifier(value, name, expression = OPAQUE_ID) {
  if (typeof value !== "string" || !expression.test(value)) invalid(`${name} is invalid`);
  return value;
}

function inputIdentifier(value, name, expression = OPAQUE_ID) {
  if (typeof value !== "string" || !expression.test(value)) throw new TypeError(`${name} is invalid`);
  return value;
}

function uniqueArray(value, name, maximum, validate) {
  if (!Array.isArray(value) || value.length > maximum) invalid(`${name} exceeds its item bound`);
  const keys = value.map((item, index) => validate(item, `${name}[${index}]`));
  if (new Set(keys).size !== keys.length) invalid(`${name} must be unique`);
  return value;
}

function responseJson(value, name, maximum = MAX_PROJECT_BYTES) {
  let encoded;
  try {
    encoded = JSON.stringify(value);
  } catch (cause) {
    invalid(`${name} is not finite JSON: ${cause?.message || "serialization failed"}`);
  }
  if (encoded === undefined || new TextEncoder().encode(encoded).byteLength > maximum) {
    invalid(`${name} exceeds its JSON byte bound`);
  }
  return value;
}

function inputJson(value, name, maximum) {
  let encoded;
  try {
    encoded = JSON.stringify(value, (_key, item) => {
      if (typeof item === "number" && !Number.isFinite(item)) throw new TypeError("non-finite number");
      return item;
    });
  } catch (cause) {
    throw new TypeError(`${name} must be finite JSON`, { cause });
  }
  if (encoded === undefined || new TextEncoder().encode(encoded).byteLength > maximum) {
    throw new RangeError(`${name} exceeds its JSON byte bound`);
  }
  return value;
}

function requestTimeout(value, name) {
  return inputInteger(value, name, 1, MAX_TIMEOUT_MS);
}

function optionalSignal(value) {
  if (value === null) return null;
  if (
    !value || typeof value !== "object" || typeof value.aborted !== "boolean" ||
    typeof value.addEventListener !== "function" || typeof value.removeEventListener !== "function"
  ) throw new TypeError("signal must be an AbortSignal or null");
  return value;
}

function checkedResponse(value, validate, message) {
  try {
    return validate(value);
  } catch (cause) {
    if (!(cause instanceof VMEProjectionError)) throw cause;
    throw new VMEClientError(message, { cause });
  }
}

function inputSelector(value, name = "project") {
  const selector = inputRecord(value, name);
  if (selector.kind === "current") {
    inputExact(selector, name, ["kind"]);
    return { kind: "current" };
  }
  inputExact(selector, name, ["kind", "name"]);
  if (selector.kind !== "named") throw new TypeError(`${name}.kind is invalid`);
  const selectedName = inputText(selector.name, `${name}.name`, 96);
  if (!PROJECT_NAME.test(selectedName) || [".", ".."].includes(selectedName)) {
    throw new TypeError(`${name}.name is invalid`);
  }
  return { kind: "named", name: selectedName };
}

function validateSelector(value, name = "project") {
  const selector = record(value, name);
  if (selector.kind === "current") {
    exactRecord(selector, name, ["kind"]);
    return selector;
  }
  exactRecord(selector, name, ["kind", "name"]);
  if (selector.kind !== "named") invalid(`${name}.kind is invalid`);
  boundedText(selector.name, `${name}.name`, 96);
  if (!PROJECT_NAME.test(selector.name) || [".", ".."].includes(selector.name)) invalid(`${name}.name is invalid`);
  return selector;
}

function selectorsEqual(left, right) {
  return left.kind === right.kind && (left.kind === "current" || left.name === right.name);
}

function inputConcurrency(body, selector) {
  if (selector.kind === "current") {
    inputText(body.expected_change_token, "expected_change_token", 128);
    if (!CHANGE_TOKEN.test(body.expected_change_token) || !body.expected_change_token.startsWith("current:")) {
      throw new TypeError("expected_change_token is invalid for the current project");
    }
    if (Object.hasOwn(body, "expected_revision")) throw new TypeError("current project calls cannot contain expected_revision");
  } else {
    inputInteger(body.expected_revision, "expected_revision", 1);
    if (Object.hasOwn(body, "expected_change_token")) throw new TypeError("named project calls cannot contain expected_change_token");
  }
}

function assertChangeToken(value, selector, name = "change_token") {
  identifier(value, name, CHANGE_TOKEN);
  if (!value.startsWith(`${selector.kind}:`)) invalid(`${name} differs from the project kind`);
  return value;
}

function rejectPrivateFields(value, name = "value") {
  if (Array.isArray(value)) {
    value.forEach((item, index) => rejectPrivateFields(item, `${name}[${index}]`));
    return;
  }
  if (value === null || typeof value !== "object") return;
  for (const [key, item] of Object.entries(value)) {
    if (FORBIDDEN_SOURCE_FIELDS.has(key.toLocaleLowerCase())) invalid(`${name}.${key} exposes a private source field`);
    rejectPrivateFields(item, `${name}.${key}`);
  }
}

function validateRecovery(value, name) {
  const recovery = exactRecord(value, name, ["recovered", "source"]);
  booleanValue(recovery.recovered, `${name}.recovered`);
  if (!/^(?:primary|backup_[1-3])$/.test(recovery.source) || recovery.recovered !== (recovery.source !== "primary")) {
    invalid(`${name} is inconsistent`);
  }
  return recovery;
}

function validateMediaItem(value, name) {
  const item = exactRecord(value, name, [
    "media_id", "artifact_id", "sha256", "size_bytes", "media_type"
  ], ["created_at_ns", "status", "display_name"]);
  identifier(item.media_id, `${name}.media_id`, ENTITY_ID);
  identifier(item.artifact_id, `${name}.artifact_id`, ARTIFACT_ID);
  identifier(item.sha256, `${name}.sha256`, SHA256);
  if (item.artifact_id !== `sha256:${item.sha256}`) invalid(`${name} artifact identity differs from sha256`);
  integer(item.size_bytes, `${name}.size_bytes`, 1);
  boundedText(item.media_type, `${name}.media_type`, 255);
  if (!item.media_type.includes("/") || /\s/u.test(item.media_type)) invalid(`${name}.media_type is invalid`);
  if (Object.hasOwn(item, "created_at_ns")) jsonTimestamp(item.created_at_ns, `${name}.created_at_ns`);
  if (Object.hasOwn(item, "status") && item.status !== "ready") invalid(`${name}.status is invalid`);
  if (Object.hasOwn(item, "display_name")) boundedText(item.display_name, `${name}.display_name`, 255);
  return item.media_id;
}

export function validateVMEProject(value, name = "VME project") {
  const project = record(value, name);
  responseJson(project, name, MAX_PROJECT_BYTES);
  rejectPrivateFields(project, name);
  if (project.schema !== "vme.project" || project.version !== 1) invalid(`${name} identity is invalid`);
  integer(project.revision, `${name}.revision`);
  if (Object.hasOwn(project, "name")) boundedText(project.name, `${name}.name`, 96);
  if (Object.hasOwn(project, "updated_at")) {
    boundedText(project.updated_at, `${name}.updated_at`, 128);
    if (Number.isNaN(Date.parse(project.updated_at))) invalid(`${name}.updated_at is invalid`);
  }

  const output = record(project.output, `${name}.output`);
  integer(output.width, `${name}.output.width`, 16, 16_384);
  integer(output.height, `${name}.output.height`, 16, 16_384);
  finiteNumber(output.fps, `${name}.output.fps`, 0.1, 240);
  boundedText(output.filename, `${name}.output.filename`, 255);
  if ([".", ".."].includes(output.filename) || /[\\/]/u.test(output.filename)) invalid(`${name}.output.filename is invalid`);

  if (!Array.isArray(project.media_bin) || project.media_bin.length > MAX_MEDIA_ITEMS) invalid(`${name}.media_bin exceeds its item bound`);
  const media = new Map();
  project.media_bin.forEach((item, index) => {
    const mediaId = validateMediaItem(item, `${name}.media_bin[${index}]`);
    if (media.has(mediaId)) invalid(`${name}.media_bin identities must be unique`);
    media.set(mediaId, item);
  });

  const timeline = record(project.timeline, `${name}.timeline`);
  if (timeline.render_contract !== undefined && timeline.render_contract !== "vme.render-contract/2") {
    invalid(`${name}.timeline.render_contract is invalid`);
  }
  for (const [field, maximum] of [["tracks", MAX_TRACKS], ["clips", MAX_CLIPS], ["transitions", MAX_TRANSITIONS], ["transition_pairs", MAX_TRANSITIONS]]) {
    if (!Array.isArray(timeline[field]) || timeline[field].length > maximum) invalid(`${name}.timeline.${field} exceeds its item bound`);
  }
  const tracks = new Map();
  timeline.tracks.forEach((raw, index) => {
    const track = record(raw, `${name}.timeline.tracks[${index}]`);
    integer(track.track, `${name}.timeline.tracks[${index}].track`, 0, 200);
    if (!["video", "audio", "text"].includes(track.type) || tracks.has(track.track)) invalid(`${name}.timeline track is invalid or duplicated`);
    tracks.set(track.track, track.type);
  });
  const clipIds = new Set();
  timeline.clips.forEach((raw, index) => {
    const clipName = `${name}.timeline.clips[${index}]`;
    const clip = record(raw, clipName);
    identifier(clip.id, `${clipName}.id`, ENTITY_ID);
    if (clipIds.has(clip.id) || !["video", "image", "audio", "text"].includes(clip.type)) invalid(`${clipName} identity or type is invalid`);
    clipIds.add(clip.id);
    integer(clip.track, `${clipName}.track`, 0, 200);
    const expectedType = tracks.get(clip.track);
    if (expectedType !== clip.type && !(clip.type === "image" && expectedType === "video")) invalid(`${clipName} is on an incompatible track`);
    const start = Object.hasOwn(clip, "timeline_start")
      ? clip.timeline_start
      : (Object.hasOwn(clip, "start_at") ? clip.start_at : 0);
    finiteNumber(start, `${clipName}.timeline_start`, 0, 86_400);
    const inTime = Object.hasOwn(clip, "in_time")
      ? clip.in_time
      : (Object.hasOwn(clip, "start") ? clip.start : 0);
    finiteNumber(inTime, `${clipName}.in_time`, 0, 86_400);
    const outTime = Object.hasOwn(clip, "out_time") ? clip.out_time : clip.end;
    if (outTime != null) {
      finiteNumber(outTime, `${clipName}.out_time`, 0, 86_400);
      if (outTime <= inTime) invalid(`${clipName}.out_time must exceed in_time`);
    }
    if (clip.duration != null) finiteNumber(clip.duration, `${clipName}.duration`, 0.001, 86_400);
    if (outTime == null && clip.duration == null) invalid(`${clipName} needs out_time or duration`);
    if (clip.type === "text") {
      if (typeof clip.text !== "string" || clip.text.length < 1 || clip.text.length > 4000) invalid(`${clipName}.text must be a nonempty string of length 1..4000`);
      // Allow only normal whitespace (TAB, LF, CR) and printable characters; reject other C0/C1 controls
      for (let i = 0; i < clip.text.length; ++i) {
        const c = clip.text.charCodeAt(i);
        if (
          (c < 32 && c !== 9 && c !== 10 && c !== 13) || // reject C0 except TAB(9), LF(10), CR(13)
          (c >= 127 && c <= 159) // reject C1 controls
        ) invalid(`${clipName}.text contains disallowed control characters`);
      }
    }
    else if (!media.has(clip.media_id) && clip.placeholder?.state !== "pending") invalid(`${clipName}.media_id is not registered`);
    if (Object.hasOwn(clip, "sidecars")) {
      const sidecars = exactRecord(clip.sidecars, `${clipName}.sidecars`, [], ["srt", "timing"]);
      if (clip.type !== "audio" || Object.keys(sidecars).length === 0) invalid(`${clipName}.sidecars requires an audio clip`);
      for (const [role, artifactId] of Object.entries(sidecars)) identifier(artifactId, `${clipName}.sidecars.${role}`, ARTIFACT_ID);
    }
  });
  for (const field of ["transitions", "transition_pairs"]) {
    timeline[field].forEach((raw, index) => {
      const transition = record(raw, `${name}.timeline.${field}[${index}]`);
      if (transition.from_clip_id !== undefined && !clipIds.has(transition.from_clip_id)) invalid(`${name}.timeline.${field}[${index}] has an unknown source clip`);
      if (transition.to_clip_id !== undefined && !clipIds.has(transition.to_clip_id)) invalid(`${name}.timeline.${field}[${index}] has an unknown target clip`);
      if (transition.duration !== undefined) finiteNumber(transition.duration, `${name}.timeline.${field}[${index}].duration`, 0, 60);
    });
  }
  if (timeline.beat_sources !== undefined && Array.isArray(timeline.beat_sources)) {
    let attached = 0;
    timeline.beat_sources.forEach((raw, index) => {
      if (raw === null || typeof raw !== "object" || Array.isArray(raw)) return;
      const source = raw;
      if (source.mode === "audio_track" && Object.hasOwn(source, "attachments")) {
        const field = `${name}.timeline.beat_sources[${index}]`;
        exactRecord(source, field, ["id", "mode", "audio_track", "attachments"], ["offset"]);
        identifier(source.id, `${field}.id`, ENTITY_ID);
        integer(source.audio_track, `${field}.audio_track`, 0, 200);
        if (source.mode !== "audio_track" || tracks.get(source.audio_track) !== "audio") invalid(`${field} must select an audio track`);
        if (source.offset !== undefined) finiteNumber(source.offset, `${field}.offset`, -3600, 86400);
        if (!Array.isArray(source.attachments) || source.attachments.length > 16) invalid(`${field}.attachments exceeds its bound`);
        const members = new Set();
        for (const member of source.attachments) {
          record(member, `${field}.attachment`);
          exactRecord(member, `${field}.attachment`, ["audio_clip_id", "beat_map_artifact_id", "processing_receipt_artifact_id"]);
          identifier(member.audio_clip_id, `${field}.attachment.audio_clip_id`, ENTITY_ID);
          identifier(member.beat_map_artifact_id, `${field}.attachment.beat_map_artifact_id`, ARTIFACT_ID);
          identifier(member.processing_receipt_artifact_id, `${field}.attachment.processing_receipt_artifact_id`, ARTIFACT_ID);
          if (members.has(member.audio_clip_id) || member.beat_map_artifact_id === member.processing_receipt_artifact_id) invalid(`${field} has duplicate or invalid attachments`);
          members.add(member.audio_clip_id);
        }
        const selected = timeline.clips.filter(clip => clip.track === source.audio_track);
        if (selected.length !== members.size || selected.some(clip => clip.type !== "audio" || clip.placeholder != null || !members.has(clip.id))) invalid(`${field}.attachments must cover every concrete clip on the selected track`);
        attached += members.size;
        return;
      }
      const hasAttachment = Object.hasOwn(source, "beat_map_artifact_id") || Object.hasOwn(source, "processing_receipt_artifact_id");
      if (!hasAttachment) return;
      attached += 1;
      identifier(source.id, `${name}.timeline.beat_sources[${index}].id`, ENTITY_ID);
      identifier(source.beat_map_artifact_id, `${name}.timeline.beat_sources[${index}].beat_map_artifact_id`, ARTIFACT_ID);
      identifier(source.processing_receipt_artifact_id, `${name}.timeline.beat_sources[${index}].processing_receipt_artifact_id`, ARTIFACT_ID);
    });
    if (attached > 16) invalid(`${name} has too many analyzed beat attachments`);
  }
  return project;
}

function validateProjectList(value) {
  const result = exactRecord(value, "VME project list", ["projects", "truncated"]);
  booleanValue(result.truncated, "VME project list.truncated");
  if (!Array.isArray(result.projects) || result.projects.length < 1 || result.projects.length > MAX_PROJECTS + 1) invalid("VME project list size is invalid");
  const identities = new Set();
  let currentCount = 0;
  result.projects.forEach((raw, index) => {
    const name = `VME project list.projects[${index}]`;
    const row = record(raw, name);
    if (row.state === "unavailable") {
      exactRecord(row, name, ["name", "kind", "state"], ["change_token"]);
      if (row.kind !== "named") invalid(`${name}.kind is invalid`);
      boundedText(row.name, `${name}.name`, 512);
      if (/[\\/]/u.test(row.name)) invalid(`${name}.name is invalid`);
      if (row.change_token !== undefined) identifier(row.change_token, `${name}.change_token`, /^vme-project-metadata:hmac-sha256:[a-f0-9]{64}$/u);
    } else {
      exactRecord(row, name, ["name", "kind", "size", "modified", "modified_ns", "change_token", "revision", "recovery"]);
      if (!["current", "named"].includes(row.kind)) invalid(`${name}.kind is invalid`);
      boundedText(row.name, `${name}.name`, 96);
      if (row.kind === "named" && !PROJECT_NAME.test(row.name)) invalid(`${name}.name is invalid`);
      integer(row.size, `${name}.size`, 1, MAX_PROJECT_BYTES);
      boundedText(row.modified, `${name}.modified`, 128);
      if (Number.isNaN(Date.parse(row.modified))) invalid(`${name}.modified is invalid`);
      jsonTimestamp(row.modified_ns, `${name}.modified_ns`);
      integer(row.revision, `${name}.revision`, row.kind === "current" ? 0 : 1);
      if (row.kind === "current" && (row.name !== "current" || row.revision !== 0)) invalid(`${name} current-project identity is invalid`);
      assertChangeToken(row.change_token, { kind: row.kind }, `${name}.change_token`);
      validateRecovery(row.recovery, `${name}.recovery`);
    }
    const identity = `${row.kind}\u0000${row.name}`;
    if (identities.has(identity)) invalid("VME project list identities must be unique");
    identities.add(identity);
    if (row.kind === "current") currentCount += 1;
  });
  if (currentCount !== 1 || result.projects[0].kind !== "current") invalid("VME project list must begin with one current project");
  return result;
}

function validateProjectLoad(value, expectedSelector) {
  const required = ["selector", "project", "change_token", "recovery", "revision"];
  if (expectedSelector.kind === "named") required.push("name");
  const result = exactRecord(value, "VME project load", required);
  const selector = validateSelector(result.selector, "VME project load.selector");
  if (!selectorsEqual(selector, expectedSelector)) invalid("VME project load returned another selector");
  integer(result.revision, "VME project load.revision", expectedSelector.kind === "current" ? 0 : 1);
  if (expectedSelector.kind === "current" && result.revision !== 0) invalid("Current VME project revision must be zero");
  if (expectedSelector.kind === "named" && result.name !== expectedSelector.name) invalid("Named VME project name differs");
  assertChangeToken(result.change_token, selector, "VME project load.change_token");
  validateRecovery(result.recovery, "VME project load.recovery");
  validateVMEProject(result.project, "VME project load.project");
  if (result.project.revision !== result.revision) invalid("VME project document revision differs from its load envelope");
  if (selector.kind === "named" && result.project.name !== selector.name) invalid("VME project document name differs from its selector");
  return result;
}

function validateAffectedIds(value, name) {
  return uniqueArray(value, name, MAX_MEDIA_ITEMS + MAX_CLIPS + MAX_TRACKS + MAX_TRANSITIONS, (item, field) => {
    if (ARTIFACT_ID.test(item)) return identifier(item, field, ARTIFACT_ID);
    return identifier(item, field, ENTITY_ID);
  });
}

function validateCommandReceipt(value, expected, { deleted = false, extras = [] } = {}) {
  const required = [
    "command_id", "project", "revision", "generation", "event_sequence",
    "affected_entity_ids", "inverse", "replayed", deleted ? "deleted" : "change_token",
    ...extras
  ];
  const receipt = exactRecord(value, "VME command receipt", required, ["recovered_after_interruption"]);
  if (receipt.command_id !== expected.commandId) invalid("VME command receipt identity differs");
  const selector = validateSelector(receipt.project, "VME command receipt.project");
  if (!selectorsEqual(selector, expected.selector)) invalid("VME command receipt project differs");
  integer(receipt.revision, "VME command receipt.revision", selector.kind === "current" ? 0 : 1);
  if (selector.kind === "current" && receipt.revision !== 0) invalid("Current VME receipt revision must be zero");
  if (expected.resultRevision !== undefined && receipt.revision !== expected.resultRevision) {
    invalid("VME command receipt revision differs from the requested mutation");
  }
  identifier(receipt.generation, "VME command receipt.generation", GENERATION_ID);
  integer(receipt.event_sequence, "VME command receipt.event_sequence", 1);
  validateAffectedIds(receipt.affected_entity_ids, "VME command receipt.affected_entity_ids");
  record(receipt.inverse, "VME command receipt.inverse");
  responseJson(receipt.inverse, "VME command receipt.inverse", MAX_PROJECT_BYTES);
  if (receipt.replayed !== false) invalid("VME command receipt replay truth is invalid");
  if (Object.hasOwn(receipt, "recovered_after_interruption") && receipt.recovered_after_interruption !== true) invalid("VME recovered receipt flag is invalid");
  if (deleted) {
    if (receipt.deleted !== true) invalid("VME deletion receipt is invalid");
  } else assertChangeToken(receipt.change_token, selector, "VME command receipt.change_token");
  return receipt;
}

function validateTimelinePreview(value, expected) {
  const result = exactRecord(value, "VME timeline preview", [
    "dry_run", "project", "base_revision", "base_change_token", "project_sha256",
    "affected_entity_ids", "inverse", "artifact_references_added", "artifact_references_removed"
  ]);
  if (result.dry_run !== true) invalid("VME timeline preview dry-run truth is invalid");
  const selector = validateSelector(result.project, "VME timeline preview.project");
  if (!selectorsEqual(selector, expected.selector)) invalid("VME timeline preview project differs");
  integer(result.base_revision, "VME timeline preview.base_revision", selector.kind === "current" ? 0 : 1);
  if (selector.kind === "current" && result.base_revision !== 0) invalid("Current preview revision must be zero");
  assertChangeToken(result.base_change_token, selector, "VME timeline preview.base_change_token");
  if (selector.kind === "current" && result.base_change_token !== expected.expectedChangeToken) {
    invalid("VME timeline preview change token differs from its concurrency proof");
  }
  if (selector.kind === "named" && result.base_revision !== expected.expectedRevision) {
    invalid("VME timeline preview revision differs from its concurrency proof");
  }
  identifier(result.project_sha256, "VME timeline preview.project_sha256", SHA256);
  validateAffectedIds(result.affected_entity_ids, "VME timeline preview.affected_entity_ids");
  record(result.inverse, "VME timeline preview.inverse");
  integer(result.artifact_references_added, "VME timeline preview.artifact_references_added");
  integer(result.artifact_references_removed, "VME timeline preview.artifact_references_removed");
  return result;
}

function validateTimelineEvent(value, name, expectedSelector, generation, expectedSequence) {
  const event = exactRecord(value, name, [
    "schema_version", "sequence", "generation", "event_type", "command_id", "project",
    "project_revision", "affected_entity_ids", "inverse", "occurred_at_ns"
  ]);
  if (event.schema_version !== 1 || event.sequence !== expectedSequence || event.generation !== generation) invalid(`${name} sequence identity is invalid`);
  boundedText(event.event_type, `${name}.event_type`, 128);
  identifier(event.command_id, `${name}.command_id`);
  const selector = validateSelector(event.project, `${name}.project`);
  if (!selectorsEqual(selector, expectedSelector)) invalid(`${name} project differs`);
  integer(event.project_revision, `${name}.project_revision`, selector.kind === "current" || event.event_type === "vme.project.quarantined" ? 0 : 1);
  if (selector.kind === "current" && event.project_revision !== 0) invalid(`${name} current-project revision is invalid`);
  validateAffectedIds(event.affected_entity_ids, `${name}.affected_entity_ids`);
  record(event.inverse, `${name}.inverse`);
  jsonTimestamp(event.occurred_at_ns, `${name}.occurred_at_ns`);
  return event;
}

function validateTimelineEventPage(value, expected) {
  const outcome = exactRecord(value, "VME timeline events", ["event_page"]);
  const page = exactRecord(outcome.event_page, "VME timeline event page", [
    "generation", "next_cursor", "has_more", "events", "replacement_snapshot"
  ]);
  identifier(page.generation, "VME timeline event page.generation", GENERATION_ID);
  integer(page.next_cursor, "VME timeline event page.next_cursor", 0);
  booleanValue(page.has_more, "VME timeline event page.has_more");
  if (!Array.isArray(page.events) || page.events.length > expected.limit) invalid("VME timeline event page exceeds its requested limit");
  page.events.forEach((event, index) => validateTimelineEvent(
    event,
    `VME timeline event page.events[${index}]`,
    expected.selector,
    page.generation,
    expected.afterCursor + index + 1
  ));
  if (page.replacement_snapshot === null) {
    if (expected.generation !== null && page.generation !== expected.generation) {
      invalid("VME timeline event generation changed without replacement truth");
    }
    const next = page.events.length ? page.events.at(-1).sequence : expected.afterCursor;
    if (page.next_cursor !== next) invalid("VME timeline event cursor differs from its page tail");
  } else {
    const replacement = exactRecord(page.replacement_snapshot, "VME timeline replacement", ["project", "revision", "change_token"]);
    const selector = validateSelector(replacement.project, "VME timeline replacement.project");
    if (
      expected.generation === null || page.generation === expected.generation ||
      !selectorsEqual(selector, expected.selector) || page.events.length !== 0 || page.has_more !== false
    ) invalid("VME timeline replacement is inconsistent");
    integer(replacement.revision, "VME timeline replacement.revision", selector.kind === "current" ? 0 : 1);
    if (selector.kind === "current" && replacement.revision !== 0) invalid("VME timeline replacement current-project revision is invalid");
    assertChangeToken(replacement.change_token, selector, "VME timeline replacement.change_token");
  }
  return outcome;
}

function validatePublicArtifact(value, name, expectedOperationId = null) {
  const artifact = exactRecord(value, name, [
    "schema_version", "artifact_id", "sha256", "size_bytes", "media_type", "created_at_ns",
    "producer", "operation_id", "job_id", "parent_artifact_ids", "provenance", "metadata"
  ]);
  if (artifact.schema_version !== 1) invalid(`${name}.schema_version is invalid`);
  identifier(artifact.artifact_id, `${name}.artifact_id`, ARTIFACT_ID);
  identifier(artifact.sha256, `${name}.sha256`, SHA256);
  if (artifact.artifact_id !== `sha256:${artifact.sha256}`) invalid(`${name} identity differs from sha256`);
  integer(artifact.size_bytes, `${name}.size_bytes`, 1);
  boundedText(artifact.media_type, `${name}.media_type`, 255);
  jsonTimestamp(artifact.created_at_ns, `${name}.created_at_ns`);
  identifier(artifact.producer, `${name}.producer`);
  if (artifact.operation_id !== null) identifier(artifact.operation_id, `${name}.operation_id`, OPERATION_ID);
  if (expectedOperationId !== null && artifact.operation_id !== expectedOperationId) invalid(`${name} belongs to another operation`);
  if (artifact.job_id !== null) identifier(artifact.job_id, `${name}.job_id`);
  uniqueArray(artifact.parent_artifact_ids, `${name}.parent_artifact_ids`, 256, (item, field) => identifier(item, field, ARTIFACT_ID));
  record(artifact.provenance, `${name}.provenance`);
  record(artifact.metadata, `${name}.metadata`);
  rejectPrivateFields(artifact, name);
  return artifact;
}

function validateArtifactIds(value, name, maximum = 256) {
  return uniqueArray(value, name, maximum, (item, field) => identifier(item, field, ARTIFACT_ID));
}

function validateRenderOperation(value, expectedOperationId = null, expectedProject = null) {
  const operation = exactRecord(value, "VME render operation", [
    "schema_version", "operation_id", "capability_id", "action", "selector", "project_sha256",
    "project_revision", "project_change_token", "input_artifact_ids", "dependency_artifact_ids",
    "plan_descriptor", "state", "execution_phase", "attempt", "recovery_attempt", "artifact_ids",
    "result", "failure_code", "revision", "created_at_ns", "updated_at_ns"
  ]);
  if (operation.schema_version !== 1 || operation.capability_id !== "vme.render" || operation.action !== "render") invalid("VME render operation identity is invalid");
  identifier(operation.operation_id, "VME render operation.operation_id", OPERATION_ID);
  if (expectedOperationId !== null && operation.operation_id !== expectedOperationId) invalid("VME render operation identity differs");
  const selector = validateSelector(operation.selector, "VME render operation.selector");
  identifier(operation.project_sha256, "VME render operation.project_sha256", SHA256);
  integer(operation.project_revision, "VME render operation.project_revision", selector.kind === "current" ? 0 : 1);
  if (selector.kind === "current" && operation.project_revision !== 0) invalid("VME render operation current-project revision is invalid");
  assertChangeToken(operation.project_change_token, selector, "VME render operation.project_change_token");
  if (expectedProject !== null) {
    if (!selectorsEqual(selector, expectedProject.selector)) invalid("VME render operation project differs");
    if (selector.kind === "current" && operation.project_change_token !== expectedProject.expectedChangeToken) {
      invalid("VME render operation change token differs from its submit proof");
    }
    if (selector.kind === "named" && operation.project_revision !== expectedProject.expectedRevision) {
      invalid("VME render operation revision differs from its submit proof");
    }
  }
  validateArtifactIds(operation.input_artifact_ids, "VME render operation.input_artifact_ids");
  validateArtifactIds(operation.dependency_artifact_ids, "VME render operation.dependency_artifact_ids");
  if (!operation.input_artifact_ids.every((item) => operation.dependency_artifact_ids.includes(item))) invalid("VME render dependency lineage omits a positional input");
  if (operation.plan_descriptor !== null) record(operation.plan_descriptor, "VME render operation.plan_descriptor");
  if (!RENDER_STATES.has(operation.state) || !RENDER_PHASES.has(operation.execution_phase) || operation.attempt !== 1) invalid("VME render operation lifecycle is invalid");
  integer(operation.recovery_attempt, "VME render operation.recovery_attempt", 0, 1_000_000);
  validateArtifactIds(operation.artifact_ids, "VME render operation.artifact_ids", 16);
  if (operation.result !== null) {
    const result = record(operation.result, "VME render operation.result");
    if (result.operation_id !== operation.operation_id) invalid("VME render result identity differs");
    if (result.output_artifact !== undefined) {
      // CAS preserves the first creator's metadata when identical bytes recur.
      // This operation's output list and project proof bind the reused content.
      const artifact = validatePublicArtifact(result.output_artifact, "VME render result.output_artifact");
      const project = exactRecord(result.project, "VME render result.project", ["selector", "revision", "change_token", "sha256"]);
      const resultSelector = validateSelector(project.selector, "VME render result.project.selector");
      if (!selectorsEqual(resultSelector, selector) || project.revision !== operation.project_revision ||
          project.change_token !== operation.project_change_token || project.sha256 !== operation.project_sha256) {
        invalid("VME render result project differs");
      }
      identifier(result.processing_receipt_artifact_id, "VME render result.processing_receipt_artifact_id", ARTIFACT_ID);
      if (artifact.media_type !== "video/mp4" || !operation.artifact_ids.includes(artifact.artifact_id) ||
          !operation.artifact_ids.includes(result.processing_receipt_artifact_id)) invalid("VME render output lineage differs");
    }
  }
  if (operation.failure_code !== null) boundedText(operation.failure_code, "VME render operation.failure_code", 256);
  integer(operation.revision, "VME render operation.revision", 1);
  jsonTimestamp(operation.created_at_ns, "VME render operation.created_at_ns");
  jsonTimestamp(operation.updated_at_ns, "VME render operation.updated_at_ns", operation.created_at_ns);
  rejectPrivateFields(operation, "VME render operation");
  return operation;
}

function validateAudioPlan(value, name) {
  const plan = exactRecord(value, name, [
    "style_id", "duration_s", "key", "key_pc", "mode", "tempo", "seed", "finish",
    "kind", "backend", "sample_rate", "estimated_working_bytes"
  ], ["selection"]);
  boundedText(plan.style_id, `${name}.style_id`, 128);
  finiteNumber(plan.duration_s, `${name}.duration_s`, 1, 600);
  boundedText(plan.key, `${name}.key`, 16);
  integer(plan.key_pc, `${name}.key_pc`, 0, 11);
  if (!["major", "minor"].includes(plan.mode) || !["music", "sfx"].includes(plan.kind) || !["numpy", "fluidsynth"].includes(plan.backend) || plan.sample_rate !== 44_100) invalid(`${name} recipe identity is invalid`);
  finiteNumber(plan.tempo, `${name}.tempo`, 20, 320);
  integer(plan.seed, `${name}.seed`, 0, 2 ** 32 - 1);
  record(plan.finish, `${name}.finish`);
  integer(plan.estimated_working_bytes, `${name}.estimated_working_bytes`, 1, 2 * 1024 * 1024 * 1024);
  if (plan.selection !== undefined) {
    const selection = exactRecord(plan.selection, `${name}.selection`, ["algorithm", "master_seed", "family", "mood", "energy", "brightness", "match_score", "wanted_tags", "matched_tags", "recipe_tags"]);
    if (selection.algorithm !== "donor_weighted_top3_v1" || ![null, "electronic", "ambient", "cinematic", "acoustic", "world", "jazz", "classical"].includes(selection.family)) invalid("Recipe selection identity is invalid");
    integer(selection.master_seed, "Selection seed", 0, 2 ** 32 - 1);
    integer(selection.match_score, "Selection score", 0, 64);
    for (const key of ["mood", "energy", "brightness"]) finiteNumber(selection[key], key, 0, 1);
    for (const key of ["wanted_tags", "matched_tags", "recipe_tags"]) uniqueArray(selection[key], key, 64, (item, field) => boundedText(item, field, 64));
  }
  return plan;
}

function assertAudioPlanMatchesRequest(plan, request, name) {
  if ((!request.random && plan.style_id !== request.style_id) || plan.duration_s !== Number(request.duration_s)) {
    invalid(`${name} differs from its audio request`);
  }
  if (request.random) {
    if (!plan.selection || plan.selection.master_seed !== (request.seed ?? 0) || plan.selection.family !== (request.random.family ?? null) ||
        ["mood", "energy", "brightness"].some(key => plan.selection[key] !== (request.random[key] ?? 0.5))) invalid("Recipe selection differs from request");
  } else if (plan.selection) invalid("Unexpected random selection");
  for (const field of (request.random ? ["key", "tempo"] : ["key", "tempo", "seed"])) {
    if (request[field] !== undefined && plan[field] !== request[field]) {
      invalid(`${name}.${field} differs from its audio request`);
    }
  }
}

function validateAudioOperation(value, expectedOperationId = null) {
  const operation = exactRecord(value, "VME audio operation", [
    "schema_version", "operation_id", "capability_id", "action", "plan", "state", "attempt",
    "artifact_ids", "result", "failure_code", "revision", "created_at_ns", "updated_at_ns"
  ]);
  if (operation.schema_version !== 1 || operation.capability_id !== "vme.audio" || operation.action !== "generate") invalid("VME audio operation identity is invalid");
  identifier(operation.operation_id, "VME audio operation.operation_id", OPERATION_ID);
  if (expectedOperationId !== null && operation.operation_id !== expectedOperationId) invalid("VME audio operation identity differs");
  validateAudioPlan(operation.plan, "VME audio operation.plan");
  if (!AUDIO_STATES.has(operation.state) || operation.attempt !== 1) invalid("VME audio operation lifecycle is invalid");
  validateArtifactIds(operation.artifact_ids, "VME audio operation.artifact_ids", 16);
  if (operation.result !== null) validateAudioGeneration(operation.result, operation.operation_id);
  if (operation.failure_code !== null) boundedText(operation.failure_code, "VME audio operation.failure_code", 256);
  integer(operation.revision, "VME audio operation.revision", 1);
  jsonTimestamp(operation.created_at_ns, "VME audio operation.created_at_ns");
  jsonTimestamp(operation.updated_at_ns, "VME audio operation.updated_at_ns", operation.created_at_ns);
  return operation;
}

function validateAudioGeneration(value, expectedOperationId, expectedRequest = null) {
  const result = exactRecord(value, "VME audio generation", [
    "operation_id", "artifact", "artifact_reference", "plan", "technical_validation", "perceptual_review"
  ]);
  if (result.operation_id !== expectedOperationId) invalid("VME audio generation identity differs");
  // Product artifacts are content-addressed and immutable. A deterministic
  // render may therefore reuse an artifact first created by an earlier
  // operation; the new operation is bound through artifact_reference below.
  const artifact = validatePublicArtifact(result.artifact, "VME audio generation.artifact");
  if (artifact.media_type !== "audio/wav" || artifact.producer !== "agent-rocko.vme.audiogen") invalid("VME audio generation artifact is invalid");
  const reference = exactRecord(result.artifact_reference, "VME audio generation.artifact_reference", [
    "reference_id", "artifact_id", "owner_kind", "owner_id", "purpose", "created_at_ns", "retain_until_ns"
  ]);
  if (reference.artifact_id !== artifact.artifact_id || reference.owner_kind !== "operation" || reference.owner_id !== expectedOperationId || reference.purpose !== "vme-audio-output") invalid("VME audio artifact reference is invalid");
  identifier(reference.reference_id, "VME audio artifact reference.reference_id");
  jsonTimestamp(reference.created_at_ns, "VME audio artifact reference.created_at_ns");
  if (reference.retain_until_ns !== null) jsonTimestamp(reference.retain_until_ns, "VME audio artifact reference.retain_until_ns", reference.created_at_ns);
  validateAudioPlan(result.plan, "VME audio generation.plan");
  if (expectedRequest !== null) assertAudioPlanMatchesRequest(result.plan, expectedRequest, "VME audio generation.plan");
  const technical = exactRecord(result.technical_validation, "VME audio generation.technical_validation", ["valid", "media_signature", "sha256", "size_bytes"]);
  if (technical.valid !== true || technical.media_signature !== "riff_wave_passed" || technical.sha256 !== artifact.sha256 || technical.size_bytes !== artifact.size_bytes) invalid("VME audio technical validation is invalid");
  const review = exactRecord(result.perceptual_review, "VME audio generation.perceptual_review", ["status"]);
  if (review.status !== "not_run") invalid("VME audio perceptual review truth is invalid");
  return result;
}

function validateBeatPlan(value, name) {
  const plan = exactRecord(value, name, [
    "source_artifact_id", "source_media_type", "source_size_bytes", "settings",
    "max_duration_seconds", "duration_policy", "decode_probe_seconds", "sample_rate",
    "channels", "sample_format", "max_samples", "max_pcm_bytes", "max_decode_pcm_bytes",
    "estimated_working_bytes", "engine_version", "analysis_backend", "executes_ffmpeg",
    "resource_governance", "whole_operation_wall_timeout_seconds",
    "analysis_window_truncation", "accepts_paths", "accepts_commands", "uses_gpu"
  ]);
  identifier(plan.source_artifact_id, `${name}.source_artifact_id`, ARTIFACT_ID);
  boundedText(plan.source_media_type, `${name}.source_media_type`, 256);
  if (!plan.source_media_type.startsWith("audio/")) invalid(`${name}.source_media_type is invalid`);
  integer(plan.source_size_bytes, `${name}.source_size_bytes`, 1, 8 * 1024 * 1024 * 1024);
  const settings = exactRecord(plan.settings, `${name}.settings`, ["algorithm", "frequency_focus", "sensitivity", "min_interval", "max_beats"]);
  if (settings.algorithm !== "onset_energy_v1" || !["full", "low", "mid", "high"].includes(settings.frequency_focus)) invalid(`${name}.settings identity is invalid`);
  finiteNumber(settings.sensitivity, `${name}.settings.sensitivity`, 0, 1);
  finiteNumber(settings.min_interval, `${name}.settings.min_interval`, 0.05, 2);
  integer(settings.max_beats, `${name}.settings.max_beats`, 1, 20_000);
  finiteNumber(plan.max_duration_seconds, `${name}.max_duration_seconds`, 0.1, 1800);
  const maxSamples = Math.floor(plan.max_duration_seconds * 11_025 + 1e-9);
  const maxDecodeSamples = Math.floor((plan.max_duration_seconds + 0.25) * 11_025 + 1e-9);
  const estimatedWorkingBytes = Math.min(
    1800 * 11_025 * 4 + 11_025 + 32 * 1024 * 1024,
    maxDecodeSamples * 4 + 32 * 1024 * 1024
  );
  if (
    plan.duration_policy !== "reject_source_over_limit" ||
    plan.decode_probe_seconds !== plan.max_duration_seconds + 0.25 || plan.sample_rate !== 11_025 ||
    plan.channels !== 1 || plan.sample_format !== "f32le" || plan.max_samples !== maxSamples ||
    plan.max_pcm_bytes !== maxSamples * 4 || plan.max_decode_pcm_bytes !== maxDecodeSamples * 4 ||
    plan.estimated_working_bytes !== estimatedWorkingBytes ||
    plan.engine_version !== "onset_energy_streaming_v2-ar2" ||
    plan.analysis_backend !== "rolling_mapmul_rms_v1" || plan.executes_ffmpeg !== true ||
    plan.resource_governance !== "required_at_execution" ||
    plan.whole_operation_wall_timeout_seconds !== 360 || plan.analysis_window_truncation !== false ||
    plan.accepts_paths !== false || plan.accepts_commands !== false || plan.uses_gpu !== false
  ) invalid(`${name} safety truth is invalid`);
  return plan;
}

function assertBeatPlanMatchesRequest(plan, request, name) {
  if (plan.source_artifact_id !== request.source_artifact_id) invalid(`${name} source differs from its request`);
  if (request.max_duration_seconds !== undefined && plan.max_duration_seconds !== Number(request.max_duration_seconds)) {
    invalid(`${name}.max_duration_seconds differs from its request`);
  }
  for (const [field, value] of Object.entries(request.settings ?? {})) {
    if (plan.settings[field] !== value) invalid(`${name}.settings.${field} differs from its request`);
  }
}

function validateBeatOperation(value, expectedOperationId = null, expectedSourceArtifactId = null) {
  const operation = exactRecord(value, "VME beat operation", [
    "schema_version", "operation_id", "capability_id", "action", "source_artifact_id", "plan",
    "resource_evidence", "process_evidence", "state", "attempt", "recovery_attempt", "artifact_ids",
    "result", "failure_code", "revision", "created_at_ns", "updated_at_ns"
  ]);
  if (operation.schema_version !== 1 || operation.capability_id !== "vme.beats" || operation.action !== "analyze") invalid("VME beat operation identity is invalid");
  identifier(operation.operation_id, "VME beat operation.operation_id", OPERATION_ID);
  if (expectedOperationId !== null && operation.operation_id !== expectedOperationId) invalid("VME beat operation identity differs");
  identifier(operation.source_artifact_id, "VME beat operation.source_artifact_id", ARTIFACT_ID);
  if (expectedSourceArtifactId !== null && operation.source_artifact_id !== expectedSourceArtifactId) {
    invalid("VME beat operation source differs from its analyze request");
  }
  validateBeatPlan(operation.plan, "VME beat operation.plan");
  if (operation.plan.source_artifact_id !== operation.source_artifact_id) invalid("VME beat source identity differs");
  if (operation.resource_evidence !== null) record(operation.resource_evidence, "VME beat operation.resource_evidence");
  if (operation.process_evidence !== null) record(operation.process_evidence, "VME beat operation.process_evidence");
  if (!BEAT_STATES.has(operation.state) || operation.attempt !== 1) invalid("VME beat operation lifecycle is invalid");
  integer(operation.recovery_attempt, "VME beat operation.recovery_attempt", 0, 1000);
  validateArtifactIds(operation.artifact_ids, "VME beat operation.artifact_ids", 2);
  if (operation.result !== null) {
    const result = record(operation.result, "VME beat operation.result");
    if (result.operation_id !== operation.operation_id || result.source_artifact_id !== operation.source_artifact_id) invalid("VME beat result identity differs");
    if (result.beat_map_artifact !== undefined) {
      const beatMapArtifact = validatePublicArtifact(result.beat_map_artifact, "VME beat result.beat_map_artifact");
      if (beatMapArtifact.media_type !== "application/vnd.agent-rocko.vme-beat-map+json" || JSON.stringify(beatMapArtifact.parent_artifact_ids) !== JSON.stringify([operation.source_artifact_id])) invalid("VME beat result.beat_map_artifact lineage is invalid");
    }
    if (result.processing_receipt_artifact_id !== undefined) identifier(result.processing_receipt_artifact_id, "VME beat result.processing_receipt_artifact_id", ARTIFACT_ID);
  }
  if (operation.failure_code !== null) boundedText(operation.failure_code, "VME beat operation.failure_code", 256);
  integer(operation.revision, "VME beat operation.revision", 1);
  jsonTimestamp(operation.created_at_ns, "VME beat operation.created_at_ns");
  jsonTimestamp(operation.updated_at_ns, "VME beat operation.updated_at_ns", operation.created_at_ns);
  rejectPrivateFields(operation, "VME beat operation");
  return operation;
}

function validateOperationEventPage(value, expected) {
  const outcome = exactRecord(value, "VME operation events", ["event_page"]);
  const page = exactRecord(outcome.event_page, "VME operation event page", [
    "generation", "operation_id", "after_cursor", "next_cursor", "has_more", "events", "replacement_snapshot"
  ]);
  identifier(page.generation, "VME operation event page.generation");
  if (page.operation_id !== expected.operationId) invalid("VME operation event-page identity differs");
  integer(page.after_cursor, "VME operation event page.after_cursor", 0);
  integer(page.next_cursor, "VME operation event page.next_cursor", page.after_cursor);
  booleanValue(page.has_more, "VME operation event page.has_more");
  if (!Array.isArray(page.events) || page.events.length > expected.limit) invalid("VME operation event page exceeds its requested limit");
  if (page.replacement_snapshot === null) {
    if (page.after_cursor !== expected.afterCursor || (expected.generation !== null && page.generation !== expected.generation)) {
      invalid("VME operation event-page request identity differs");
    }
  } else if (
    expected.generation === null || page.generation === expected.generation ||
    page.after_cursor !== 0 || page.next_cursor !== 0 || page.has_more !== true || page.events.length !== 0
  ) {
    invalid("VME operation replacement page is inconsistent");
  }
  page.events.forEach((raw, index) => {
    const name = `VME operation event page.events[${index}]`;
    const event = exactRecord(raw, name, [
      "schema_version", "generation", "event_id", "operation_id", "job_id", "cursor", "event_type",
      "phase", "occurred_at_ns", "causation_id", "correlation_id", "payload", "source_authority", "source_event_hash"
    ]);
    if (
      event.schema_version !== 1 || event.generation !== page.generation ||
      event.operation_id !== expected.operationId || event.cursor !== page.after_cursor + index + 1
    ) invalid(`${name} identity differs`);
    identifier(event.event_id, `${name}.event_id`);
    if (event.job_id !== null) identifier(event.job_id, `${name}.job_id`);
    identifier(event.event_type, `${name}.event_type`, SAFE_CODE);
    if (!PRODUCT_PHASE_SET.has(event.phase)) invalid(`${name}.phase is invalid`);
    jsonTimestamp(event.occurred_at_ns, `${name}.occurred_at_ns`);
    if (event.causation_id !== null) identifier(event.causation_id, `${name}.causation_id`);
    identifier(event.correlation_id, `${name}.correlation_id`);
    record(event.payload, `${name}.payload`);
    responseJson(event.payload, `${name}.payload`);
    identifier(event.source_authority, `${name}.source_authority`);
    identifier(event.source_event_hash, `${name}.source_event_hash`, SHA256);
  });
  const next = page.events.length ? page.events.at(-1).cursor : page.after_cursor;
  if (page.next_cursor !== next) invalid("VME operation event cursor differs from its page tail");
  if (page.replacement_snapshot !== null) {
    let snapshot;
    try {
      snapshot = validateProductOperationSnapshot(page.replacement_snapshot, {
        operationId: expected.operationId
      });
    } catch (cause) {
      invalid(`VME operation replacement is invalid: ${cause?.message || "projection failed"}`);
    }
    if (snapshot.generation !== page.generation) invalid("VME operation replacement generation differs");
  }
  return outcome;
}

function validateProjectCapabilities(value) {
  const result = exactRecord(value, "VME project capabilities", [
    "schema", "actions", "artifact_identity_required", "filesystem_paths_allowed", "production"
  ]);
  const schema = exactRecord(result.schema, "VME project capabilities.schema", [
    "schema", "version", "persistence_contract", "render_contract", "max_project_bytes",
    "artifact_identity_required", "filesystem_paths_allowed", "full_timeline_semantics_qualified",
    "advanced_effect_rendering_qualified", "json_schema", "example"
  ]);
  if (
    schema.schema !== "vme.project" || schema.version !== 1 ||
    schema.persistence_contract !== "ar.vme-project-foundation/1" || schema.render_contract !== "vme.render-contract/2" ||
    schema.max_project_bytes !== MAX_PROJECT_BYTES || schema.artifact_identity_required !== true ||
    schema.filesystem_paths_allowed !== false || schema.full_timeline_semantics_qualified !== true ||
    schema.advanced_effect_rendering_qualified !== false || result.artifact_identity_required !== true ||
    result.filesystem_paths_allowed !== false
  ) invalid("VME project capability truth is invalid");
  validateVMEProject(schema.example, "VME project capabilities.schema.example");
  record(schema.json_schema, "VME project capabilities.schema.json_schema");
  const actions = ["capabilities", "list", "load", "create", "production_preview", "production_create", "replace", "delete", "quarantine"];
  if (result.actions?.includes("import_preview")) actions.push("import_preview", "import_donor");
  if (!Array.isArray(result.actions) || result.actions.join("\u0000") !== actions.join("\u0000")) invalid("VME project actions differ from the contract");
  const production = exactRecord(result.production, "VME project capabilities.production", ["schema", "maximum_shots", "maximum_audio_tracks", "provider_calls", "loads_models"]);
  if (production.schema !== "agent-rocko.vme.production/1" || production.maximum_shots !== 32 || production.maximum_audio_tracks !== 32 || production.provider_calls !== false || production.loads_models !== false) invalid("VME production capability truth is invalid");
  return result;
}

function validateTimelineCapabilities(value) {
  const result = exactRecord(value, "VME timeline capabilities", [
    "schema_version", "actions", "command_types", "limits", "artifact_identity_required",
    "optimistic_concurrency_required", "durable_idempotency", "ordered_events", "media_ingress",
    "subtitle_import", "render_contract", "render_contract_sha256", "transition_types",
    "render_preflight_executes_ffmpeg", "ffmpeg_compiler"
  ]);
  if (result.schema_version !== 1 || result.artifact_identity_required !== true || result.optimistic_concurrency_required !== true || result.durable_idempotency !== true || result.ordered_events !== true || result.render_contract !== "vme.render-contract/2" || result.render_preflight_executes_ffmpeg !== false) invalid("VME timeline capability truth is invalid");
  identifier(result.render_contract_sha256, "VME timeline capabilities.render_contract_sha256", SHA256);
  integer(result.transition_types, "VME timeline capabilities.transition_types", 1);
  const expectedActions = ["capabilities", "render_contract", "render_preflight", "beat_markers", "ingest_media", "import_subtitles", "preview", "apply", "events"];
  if (!Array.isArray(result.actions) || result.actions.join("\u0000") !== expectedActions.join("\u0000")) invalid("VME timeline actions differ from the contract");
  uniqueArray(result.command_types, "VME timeline capabilities.command_types", TIMELINE_COMMAND_TYPES.size, (item, name) => {
    if (!TIMELINE_COMMAND_TYPES.has(item)) invalid(`${name} is unsupported`);
    return item;
  });
  if (result.command_types.length !== TIMELINE_COMMAND_TYPES.size) invalid("VME timeline command catalog is incomplete");
  const limits = exactRecord(result.limits, "VME timeline capabilities.limits", ["media_items", "clips", "tracks", "transitions"]);
  if (limits.media_items !== MAX_MEDIA_ITEMS || limits.clips !== MAX_CLIPS || limits.tracks !== MAX_TRACKS || limits.transitions !== MAX_TRANSITIONS) invalid("VME timeline limits differ from the client contract");
  const ingress = exactRecord(result.media_ingress, "VME timeline capabilities.media_ingress", [
    "action", "content_encoding", "maximum_decoded_bytes", "allowed_media_types",
    "requires_declared_size", "requires_declared_sha256", "filesystem_paths_allowed",
    "urls_allowed", "content_returned", "read_capability_id", "content_capability_id"
  ]);
  if (
    ingress.action !== "ingest_media" || ingress.content_encoding !== "base64" ||
    ingress.maximum_decoded_bytes !== MAX_INLINE_MEDIA_BYTES || ingress.requires_declared_size !== true ||
    ingress.requires_declared_sha256 !== true || ingress.filesystem_paths_allowed !== false ||
    ingress.urls_allowed !== false || ingress.content_returned !== false ||
    ingress.read_capability_id !== "artifacts.read" || ingress.content_capability_id !== "artifacts.content" ||
    !Array.isArray(ingress.allowed_media_types) ||
    ingress.allowed_media_types.join("\u0000") !== [...INLINE_MEDIA_TYPES].sort().join("\u0000")
  ) invalid("VME media-ingress boundary is invalid");
  const subtitles = exactRecord(result.subtitle_import, "VME timeline capabilities.subtitle_import", [
    "action", "input_formats", "maximum_cues", "maximum_srt_utf8_bytes",
    "filesystem_paths_allowed", "urls_allowed", "storage", "render_path"
  ]);
  if (
    subtitles.action !== "import_subtitles" || JSON.stringify(subtitles.input_formats) !== '["cues","srt_text","srt_artifact_id"]' ||
    subtitles.maximum_cues !== MAX_SUBTITLE_CUES || subtitles.maximum_srt_utf8_bytes !== MAX_SUBTITLE_BYTES ||
    subtitles.filesystem_paths_allowed !== false || subtitles.urls_allowed !== false ||
    subtitles.storage !== "typed_text_clips" || subtitles.render_path !== "vme.render"
  ) invalid("VME subtitle-import boundary is invalid");
  record(result.ffmpeg_compiler, "VME timeline capabilities.ffmpeg_compiler");
  rejectPrivateFields(result, "VME timeline capabilities");
  return result;
}

function validateRenderContract(value) {
  const result = exactRecord(value, "VME render contract", ["contract", "sha256", "donor_commit"]);
  const contract = record(result.contract, "VME render contract.contract");
  if (contract.identifier !== "vme.render-contract/2") invalid("VME render contract identity is invalid");
  identifier(result.sha256, "VME render contract.sha256", SHA256);
  identifier(result.donor_commit, "VME render contract.donor_commit", GIT_COMMIT);
  return result;
}

function validateRenderPreflight(value, selector) {
  const result = exactRecord(value, "VME render preflight", [
    "schema_version", "selector", "revision", "change_token", "render_contract",
    "render_contract_sha256", "donor_commit", "preflight", "render_manifest", "ffmpeg_compiler",
    "source_paths_exposed", "executes_ffmpeg", "loads_models"
  ]);
  const observed = validateSelector(result.selector, "VME render preflight.selector");
  if (result.schema_version !== 1 || !selectorsEqual(observed, selector)) invalid("VME render preflight identity differs");
  integer(result.revision, "VME render preflight.revision", selector.kind === "current" ? 0 : 1);
  if (selector.kind === "current" && result.revision !== 0) invalid("VME render preflight current-project revision is invalid");
  assertChangeToken(result.change_token, observed, "VME render preflight.change_token");
  if (result.source_paths_exposed !== false || result.executes_ffmpeg !== false || result.loads_models !== false) invalid("VME render preflight effect truth is invalid");
  const contract = record(result.render_contract, "VME render preflight.render_contract");
  if (contract.identifier !== "vme.render-contract/2") invalid("VME render preflight contract identity is invalid");
  identifier(result.render_contract_sha256, "VME render preflight.render_contract_sha256", SHA256);
  identifier(result.donor_commit, "VME render preflight.donor_commit", GIT_COMMIT);
  const preflight = record(result.preflight, "VME render preflight.preflight");
  if (preflight.ok !== true || preflight.renderer !== "positioned-v2") invalid("VME render preflight result is invalid");
  const manifest = record(result.render_manifest, "VME render preflight.render_manifest");
  if (manifest.contract !== "vme.render-contract/2") invalid("VME render manifest identity is invalid");
  record(result.ffmpeg_compiler, "VME render preflight.ffmpeg_compiler");
  rejectPrivateFields(result, "VME render preflight");
  return result;
}

function validateRenderAnalysis(value, selector, expectedConcurrency) {
  const result = exactRecord(value, "VME render analysis", [
    "schema_version", "project", "inputs", "input_artifact_ids", "dependency_artifact_ids",
    "analyzed_beat_attachments", "estimated_working_bytes", "temporary_space", "availability",
    "execution_ready", "starts_process", "loads_weights", "accepts_paths", "accepts_ffmpeg_arguments"
  ]);
  if (result.schema_version !== 1 || result.starts_process !== false || result.loads_weights !== false || result.accepts_paths !== false || result.accepts_ffmpeg_arguments !== false) invalid("VME render analysis effect truth is invalid");
  const identity = exactRecord(result.project, "VME render analysis.project", [
    "selector", "revision", "change_token", "project_sha256"
  ]);
  const observed = validateSelector(identity.selector, "VME render analysis.project.selector");
  if (!selectorsEqual(observed, selector)) invalid("VME render analysis project differs");
  integer(identity.revision, "VME render analysis.project.revision", selector.kind === "current" ? 0 : 1);
  if (selector.kind === "current" && identity.revision !== 0) invalid("VME render analysis current-project revision is invalid");
  assertChangeToken(identity.change_token, observed, "VME render analysis.project.change_token");
  if (selector.kind === "current" && identity.change_token !== expectedConcurrency.expectedChangeToken) {
    invalid("VME render analysis change token differs from its request proof");
  }
  if (selector.kind === "named" && identity.revision !== expectedConcurrency.expectedRevision) {
    invalid("VME render analysis revision differs from its request proof");
  }
  identifier(identity.project_sha256, "VME render analysis.project.project_sha256", SHA256);
  if (!Array.isArray(result.inputs) || result.inputs.length > MAX_MEDIA_ITEMS) invalid("VME render analysis inputs exceed their bound");
  const observedInputs = result.inputs.map((raw, index) => {
    const name = `VME render analysis.inputs[${index}]`;
    const input = exactRecord(raw, name, ["media_id", "artifact_id", "media_type", "size_bytes"]);
    identifier(input.media_id, `${name}.media_id`, ENTITY_ID);
    identifier(input.artifact_id, `${name}.artifact_id`, ARTIFACT_ID);
    boundedText(input.media_type, `${name}.media_type`, 255);
    integer(input.size_bytes, `${name}.size_bytes`, 1);
    return input;
  });
  if (new Set(observedInputs.map((input) => input.media_id)).size !== observedInputs.length) invalid("VME render analysis media identities are duplicated");
  validateArtifactIds(result.input_artifact_ids, "VME render analysis.input_artifact_ids", MAX_MEDIA_ITEMS);
  validateArtifactIds(result.dependency_artifact_ids, "VME render analysis.dependency_artifact_ids", MAX_MEDIA_ITEMS + 16);
  const derivedInputIds = [...new Set(observedInputs.map((input) => input.artifact_id))];
  if (derivedInputIds.join("\u0000") !== result.input_artifact_ids.join("\u0000") || !result.input_artifact_ids.every((item) => result.dependency_artifact_ids.includes(item))) {
    invalid("VME render analysis input lineage is inconsistent");
  }
  integer(result.estimated_working_bytes, "VME render analysis.estimated_working_bytes", 1);
  const temporary = exactRecord(result.temporary_space, "VME render analysis.temporary_space", ["estimated_bytes", "available_bytes", "reserved_headroom_bytes"]);
  integer(temporary.estimated_bytes, "VME render analysis.temporary_space.estimated_bytes", 1);
  integer(temporary.available_bytes, "VME render analysis.temporary_space.available_bytes", 0);
  integer(temporary.reserved_headroom_bytes, "VME render analysis.temporary_space.reserved_headroom_bytes", 1);
  if (temporary.estimated_bytes !== result.estimated_working_bytes) invalid("VME render analysis temporary estimate differs");
  const availability = record(result.availability, "VME render analysis.availability");
  booleanValue(availability.available, "VME render analysis.availability.available");
  booleanValue(result.execution_ready, "VME render analysis.execution_ready");
  if (result.execution_ready !== availability.available) invalid("VME render analysis readiness is inconsistent");
  record(result.analyzed_beat_attachments, "VME render analysis.analyzed_beat_attachments");
  rejectPrivateFields(result, "VME render analysis");
  return result;
}

function validateRenderCapabilities(value) {
  const result = exactRecord(value, "VME render capabilities", [
    "schema_version", "actions", "runtime", "project_to_ffmpeg", "generic_finished_media_alias",
    "artifact_identity_required", "optimistic_project_revision_required", "durable_idempotency",
    "asynchronous_submit", "poll_action", "supports_cancellation", "accepts_paths",
    "accepts_ffmpeg_arguments", "accepts_filter_expressions"
  ]);
  const actions = ["capabilities", "analyze", "submit", "operation", "recover", "cancel", "events"];
  if (result.actions?.includes("probe_encoders")) actions.push("probe_encoders");
  if (result.schema_version !== 1 || !Array.isArray(result.actions) || result.actions.join("\u0000") !== actions.join("\u0000") || result.project_to_ffmpeg !== true || result.generic_finished_media_alias !== false || result.artifact_identity_required !== true || result.optimistic_project_revision_required !== true || result.durable_idempotency !== true || result.asynchronous_submit !== true || result.poll_action !== "operation" || result.supports_cancellation !== true || result.accepts_paths !== false || result.accepts_ffmpeg_arguments !== false || result.accepts_filter_expressions !== false) invalid("VME render capability truth is invalid");
  record(result.runtime, "VME render capabilities.runtime");
  rejectPrivateFields(result, "VME render capabilities");
  return result;
}

function validateAudioCapabilities(value) {
  const result = exactRecord(value, "VME audio capabilities", ["schema_version", "actions", "recipe_counts", "runtime", "donor_runtime_used", "private_port_used"]);
  const actions = ["capabilities", "styles", "dry_run", "generate", "operation", "recover"];
  if (result.schema_version !== 1 || !Array.isArray(result.actions) || result.actions.join("\u0000") !== actions.join("\u0000") || result.donor_runtime_used !== false || result.private_port_used !== false) invalid("VME audio capability truth is invalid");
  const counts = exactRecord(result.recipe_counts, "VME audio capabilities.recipe_counts", ["total", "numpy_music", "numpy_sfx", "fluidsynth_music"]);
  Object.entries(counts).forEach(([field, count]) => integer(count, `VME audio capabilities.recipe_counts.${field}`, 0, 10_000));
  if (counts.total !== counts.numpy_music + counts.numpy_sfx + counts.fluidsynth_music) invalid("VME audio recipe counts are inconsistent");
  record(result.runtime, "VME audio capabilities.runtime");
  return result;
}

function validateAudioStyles(value) {
  const result = exactRecord(value, "VME audio styles", ["styles", "runtime"]);
  if (!Array.isArray(result.styles) || result.styles.length > 512) invalid("VME audio styles exceed their item bound");
  const identities = result.styles.map((raw, index) => {
    const name = `VME audio styles.styles[${index}]`;
    const style = exactRecord(raw, name, ["style_id", "name", "description", "backend", "kind", "tempo_range", "key_bias", "has_drums", "role_families", "execution_status"]);
    boundedText(style.style_id, `${name}.style_id`, 128);
    boundedText(style.name, `${name}.name`, 256);
    boundedText(style.description, `${name}.description`, 2048, { empty: true });
    if (!["numpy", "fluidsynth"].includes(style.backend) || !["music", "sfx"].includes(style.kind)) invalid(`${name} backend or kind is invalid`);
    if (!Array.isArray(style.tempo_range) || style.tempo_range.length !== 2) invalid(`${name}.tempo_range is invalid`);
    finiteNumber(style.tempo_range[0], `${name}.tempo_range[0]`, 1, 1000);
    finiteNumber(style.tempo_range[1], `${name}.tempo_range[1]`, style.tempo_range[0], 1000);
    uniqueArray(style.key_bias, `${name}.key_bias`, 64, (item, field) => boundedText(item, field, 16));
    booleanValue(style.has_drums, `${name}.has_drums`);
    uniqueArray(style.role_families, `${name}.role_families`, 128, (item, field) => boundedText(item, field, 128));
    boundedText(style.execution_status, `${name}.execution_status`, 128);
    return style.style_id;
  });
  if (new Set(identities).size !== identities.length || identities.some((item, index) => index > 0 && identities[index - 1] >= item)) invalid("VME audio style identities must be unique and sorted");
  record(result.runtime, "VME audio styles.runtime");
  return result;
}

function validateBeatCapabilities(value) {
  // Accept and strictly validate the added manual_preview fields and new source_modes/algorithms arrays.
  const result = exactRecord(value, "VME beat capabilities", [
    "schema_version", "available", "blockers", "source_modes", "algorithms", "frequency_focus",
    "sample_rate", "max_duration_seconds", "whole_operation_wall_timeout_seconds", "max_source_bytes",
    "max_pcm_bytes", "h2_outer_operation_governance_configured", "contained", "accepts_artifact_ids",
    "accepts_paths", "accepts_commands", "accepts_ffmpeg_arguments", "downloads_implicitly", "loads_models",
    "uses_gpu", "adds_worker", "adds_listener", "adds_python_environment", "unsupported_source_modes",
    "unsupported_frequency_focus", "render_reactor_attachment",
    "manual_preview_available", "manual_preview_max_beats"
  ]);
  if (
    result.schema_version !== 1 ||
    typeof result.available !== "boolean" ||
    result.sample_rate !== 11_025 ||
    result.max_duration_seconds !== 1800 ||
    result.whole_operation_wall_timeout_seconds !== 360 ||
    result.accepts_artifact_ids !== true ||
    result.accepts_paths !== false ||
    result.accepts_commands !== false ||
    result.accepts_ffmpeg_arguments !== false ||
    result.downloads_implicitly !== false ||
    result.loads_models !== false ||
    result.uses_gpu !== false ||
    result.adds_worker !== false ||
    result.adds_listener !== false ||
    result.adds_python_environment !== false ||
    result.render_reactor_attachment !== false
  ) invalid("VME beat capability truth is invalid");

  uniqueArray(result.blockers, "VME beat capabilities.blockers", 64, (item, name) => boundedText(item, name, 256));
  if (result.available !== (result.blockers.length === 0)) invalid("VME beat availability is inconsistent");

  // Accept only the new valid arrays for source_modes and algorithms
  if (
    JSON.stringify(result.source_modes) !== '["audio_clip","manual_bpm"]' ||
    JSON.stringify(result.algorithms) !== '["manual_grid_v1","onset_energy_v1"]' ||
    JSON.stringify(result.frequency_focus) !== '["full","low","mid","high"]'
  ) invalid("VME beat analysis catalog differs from the contract");

  if (
    result.max_source_bytes !== 8 * 1024 * 1024 * 1024 ||
    result.max_pcm_bytes !== 1800 * 11_025 * 4 ||
    typeof result.h2_outer_operation_governance_configured !== "boolean" ||
    typeof result.contained !== "boolean" ||
    JSON.stringify(result.unsupported_source_modes) !== '["audio_track","generated","mix"]' ||
    JSON.stringify(result.unsupported_frequency_focus) !== "[]"
  ) invalid("VME beat resource capability truth is invalid");

  // Strictly validate manual_preview fields
  if (result.manual_preview_available !== true) invalid("VME beat manual_preview_available must be true");
  if (result.manual_preview_max_beats !== 20000) invalid("VME beat manual_preview_max_beats must be 20000");

  return result;
}

function validateProductionPreview(value, selector) {
  const result = exactRecord(value, "VME production preview", ["project", "summary", "warnings", "dry_run", "project_selector"]);
  if (result.dry_run !== true) invalid("VME production preview dry-run truth is invalid");
  const observed = validateSelector(result.project_selector, "VME production preview.project_selector");
  if (!selectorsEqual(observed, selector)) invalid("VME production preview selector differs");
  validateVMEProject(result.project, "VME production preview.project");
  const summary = exactRecord(result.summary, "VME production preview.summary", ["schema", "plan_sha256", "duration_seconds", "shot_count", "audio_track_count", "transition_count", "media_count"]);
  if (summary.schema !== "agent-rocko.vme.production/1") invalid("VME production summary identity is invalid");
  identifier(summary.plan_sha256, "VME production summary.plan_sha256", SHA256);
  finiteNumber(summary.duration_seconds, "VME production summary.duration_seconds", 0.001, 86_400);
  for (const field of ["shot_count", "audio_track_count", "transition_count", "media_count"]) integer(summary[field], `VME production summary.${field}`, 0, MAX_MEDIA_ITEMS);
  if (!Array.isArray(result.warnings) || result.warnings.length > 256) invalid("VME production warnings exceed their bound");
  result.warnings.forEach((item, index) => boundedText(item, `VME production warnings[${index}]`, 2048));
  return result;
}

function validateTranscriptionResult(value, expected) {
  const result = exactRecord(value, "VME transcription result", [
    "schema_version", "operation_id", "request_sha256", "input_artifact_id", "transcription",
    "subtitle_timing", "timeline_command_id", "timeline", "composition"
  ]);
  if (result.schema_version !== 1 || result.operation_id !== expected.operationId || result.input_artifact_id !== expected.inputArtifactId) invalid("VME transcription identity differs");
  identifier(result.request_sha256, "VME transcription result.request_sha256", SHA256);
  identifier(result.timeline_command_id, "VME transcription result.timeline_command_id");
  const transcription = exactRecord(result.transcription, "VME transcription result.transcription", ["operation_id", "artifact_id", "sha256", "size_bytes", "whisper_size", "language", "task", "word_timestamps"]);
  identifier(transcription.operation_id, "VME transcription result.transcription.operation_id", OPERATION_ID);
  identifier(transcription.artifact_id, "VME transcription result.transcription.artifact_id", ARTIFACT_ID);
  identifier(transcription.sha256, "VME transcription result.transcription.sha256", SHA256);
  if (transcription.artifact_id !== `sha256:${transcription.sha256}` || transcription.whisper_size !== expected.whisperSize || transcription.language !== expected.language || transcription.task !== expected.task || transcription.word_timestamps !== true) invalid("VME transcription artifact identity is invalid");
  integer(transcription.size_bytes, "VME transcription result.transcription.size_bytes", 1, 16 * 1024 * 1024);
  const timing = exactRecord(result.subtitle_timing, "VME transcription result.subtitle_timing", ["source", "cue_count", "word_group_max_chars", "word_group_max_seconds", "word_group_pause_seconds"]);
  if (!["segments", "grouped_words"].includes(timing.source) || timing.word_group_max_chars !== 84 || timing.word_group_max_seconds !== 6 || timing.word_group_pause_seconds !== 0.75) invalid("VME subtitle timing contract is invalid");
  integer(timing.cue_count, "VME transcription result.subtitle_timing.cue_count", 1, MAX_SUBTITLE_CUES);
  validateCommandReceipt(result.timeline, { commandId: result.timeline_command_id, selector: expected.selector }, { extras: ["subtitle_import"] });
  validateSubtitleImport(result.timeline.subtitle_import, {
    inputFormat: "cues",
    track: expected.track,
    startOffsetSeconds: expected.startOffsetSeconds,
    replaceExisting: expected.replaceExisting
  });
  if (timing.cue_count !== result.timeline.subtitle_import.cue_count) {
    invalid("VME transcription timing differs from its timeline import");
  }
  const composition = exactRecord(result.composition, "VME transcription result.composition", ["shared_tts_capability", "shared_optional_component", "timeline_capability", "adds_runtime", "adds_worker", "adds_listener", "adds_python_environment", "executes_ffmpeg"]);
  if (composition.shared_tts_capability !== "tts.transcribe" || composition.shared_optional_component !== "tts.whisper" || composition.timeline_capability !== "vme.timeline" || composition.adds_runtime !== false || composition.adds_worker !== false || composition.adds_listener !== false || composition.adds_python_environment !== false || composition.executes_ffmpeg !== false) invalid("VME transcription composition truth is invalid");
  rejectPrivateFields(result, "VME transcription result");
  return result;
}

function validateSubtitleImport(value, expected = null) {
  const result = exactRecord(value, "VME subtitle import", ["input_format", "cue_count", "clip_count", "track", "start_offset_seconds", "replace_existing", "filesystem_paths_accepted", "urls_accepted", "stored_as"]);
  if (!["cues", "srt_text", "srt_artifact_id"].includes(result.input_format) || result.filesystem_paths_accepted !== false || result.urls_accepted !== false || result.stored_as !== "typed_text_clips") invalid("VME subtitle import contract is invalid");
  integer(result.cue_count, "VME subtitle import.cue_count", 1, MAX_SUBTITLE_CUES);
  integer(result.clip_count, "VME subtitle import.clip_count", 1, MAX_SUBTITLE_CUES);
  integer(result.track, "VME subtitle import.track", 0, 200);
  finiteNumber(result.start_offset_seconds, "VME subtitle import.start_offset_seconds", -86_400, 86_400);
  booleanValue(result.replace_existing, "VME subtitle import.replace_existing");
  if (result.clip_count !== result.cue_count) invalid("VME subtitle import cue and clip counts differ");
  if (expected !== null && (
    result.input_format !== expected.inputFormat || result.track !== expected.track ||
    result.start_offset_seconds !== expected.startOffsetSeconds ||
    result.replace_existing !== expected.replaceExisting
  )) invalid("VME subtitle import differs from its request");
  return result;
}

function validateProjectActionInput(value) {
  const body = inputRecord(value, "project action");
  if (body.action === "import_donor") {
    inputExact(body, "donor import", ["action", "project", "command_id", "idempotency_key", "source_text", "expected_source_sha256"], ["media_map"]);
    const selector = inputSelector(body.project);
    if (selector.kind !== "named") throw new TypeError("Import requires a new named project");
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    inputIdentifier(body.expected_source_sha256, "expected_source_sha256", SHA256);
    inputText(body.source_text, "source_text", 4 * 1024 * 1024, { allowWhitespace: true });
    if (new TextEncoder().encode(body.source_text).length > 4 * 1024 * 1024) throw new RangeError("Donor JSON exceeds 4 MiB");
    return {body,selector,commandId:body.command_id,resultRevision:1};
  }
  if (body.action === "quarantine") {
    inputExact(body, "project action", ["action", "project", "expected_change_token", "confirm", "command_id", "idempotency_key"]);
    const selector = inputSelector(body.project);
    if (selector.kind !== "named" || body.confirm !== true) throw new TypeError("project quarantine requires a named project and confirm=true");
    inputIdentifier(body.expected_change_token, "expected_change_token", /^vme-project-metadata:hmac-sha256:[a-f0-9]{64}$/u);
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    return { body, selector, commandId: body.command_id };
  }
  if (body.action === "create") {
    inputExact(body, "project action", ["action", "project", "command_id", "idempotency_key"], ["document"]);
    const selector = inputSelector(body.project);
    if (selector.kind !== "named") throw new TypeError("project create requires a named selector");
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    if (body.document !== undefined) inputJson(inputRecord(body.document, "document"), "document", MAX_PROJECT_BYTES);
    return { body, selector, commandId: body.command_id, resultRevision: 1 };
  }
  if (body.action === "production_create") {
    inputExact(body, "project action", ["action", "project", "command_id", "idempotency_key", "production"]);
    const selector = inputSelector(body.project);
    if (selector.kind !== "named") throw new TypeError("production create requires a named selector");
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    validateProductionInput(body.production);
    return { body, selector, commandId: body.command_id, resultRevision: 1 };
  }
  if (body.action === "replace") {
    inputExact(body, "project action", ["action", "project", "command_id", "idempotency_key", "document"], ["expected_revision", "expected_change_token"]);
    const selector = inputSelector(body.project);
    inputConcurrency(body, selector);
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    inputJson(inputRecord(body.document, "document"), "document", MAX_PROJECT_BYTES);
    return {
      body,
      selector,
      commandId: body.command_id,
      resultRevision: selector.kind === "current" ? 0 : body.expected_revision + 1
    };
  }
  if (body.action === "delete") {
    inputExact(body, "project action", ["action", "project", "expected_revision", "confirm", "command_id", "idempotency_key"]);
    const selector = inputSelector(body.project);
    if (selector.kind !== "named") throw new TypeError("project delete requires a named selector");
    inputInteger(body.expected_revision, "expected_revision", 1);
    if (body.confirm !== true) throw new TypeError("project delete requires confirm=true");
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    return { body, selector, commandId: body.command_id, resultRevision: body.expected_revision };
  }
  throw new TypeError("project action is unsupported");
}

function validateProductionInput(value) {
  const production = inputRecord(value, "production");
  inputJson(production, "production", MAX_PROJECT_BYTES);
  inputText(production.title, "production.title", 160);
  if (!Array.isArray(production.shots) || production.shots.length < 1 || production.shots.length > 32) throw new RangeError("production.shots must contain between 1 and 32 entries");
  production.shots.forEach((shot, index) => {
    inputRecord(shot, `production.shots[${index}]`);
    inputIdentifier(shot.artifact_id, `production.shots[${index}].artifact_id`, ARTIFACT_ID);
    inputNumber(shot.duration, `production.shots[${index}].duration`, 1, 600);
  });
  if (production.audio_tracks !== undefined && (!Array.isArray(production.audio_tracks) || production.audio_tracks.length > 32)) throw new RangeError("production.audio_tracks exceeds its item bound");
  return production;
}

function validateTimelineCommandInput(value) {
  const command = inputRecord(value, "command");
  if (!TIMELINE_COMMAND_TYPES.has(command.type)) throw new TypeError("command.type is unsupported");
  inputJson(command, "command", MAX_PROJECT_BYTES);
  return command;
}

function validateTimelineActionInput(value) {
  const body = inputRecord(value, "timeline action");
  if (body.action === "apply") {
    inputExact(body, "timeline action", ["action", "project", "command", "command_id", "idempotency_key"], ["expected_revision", "expected_change_token"]);
    const selector = inputSelector(body.project);
    inputConcurrency(body, selector);
    validateTimelineCommandInput(body.command);
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    return {
      body,
      selector,
      commandId: body.command_id,
      kind: "apply",
      resultRevision: selector.kind === "current" ? 0 : body.expected_revision + 1
    };
  }
  if (body.action === "ingest_media") {
    inputExact(body, "timeline action", [
      "action", "project", "command_id", "idempotency_key", "media_id", "media_type",
      "size_bytes", "sha256", "content_encoding", "content"
    ], ["expected_revision", "expected_change_token", "display_name"]);
    const selector = inputSelector(body.project);
    inputConcurrency(body, selector);
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    inputIdentifier(body.media_id, "media_id", ENTITY_ID);
    inputText(body.media_type, "media_type", 64);
    if (!INLINE_MEDIA_TYPES.has(body.media_type.toLowerCase())) throw new TypeError("media_type is unsupported for inline VME ingress");
    inputInteger(body.size_bytes, "size_bytes", 1, MAX_INLINE_MEDIA_BYTES);
    inputIdentifier(body.sha256, "sha256", SHA256);
    if (body.content_encoding !== "base64" || typeof body.content !== "string" || body.content.length !== 4 * Math.ceil(body.size_bytes / 3)) throw new TypeError("inline media content is not canonical bounded base64");
    let decoded;
    try {
      decoded = globalThis.atob(body.content);
    } catch (_cause) {
      throw new TypeError("inline media content is not canonical bounded base64");
    }
    if (decoded.length !== body.size_bytes || globalThis.btoa(decoded) !== body.content) {
      throw new TypeError("inline media content is not canonical bounded base64");
    }
    if (body.display_name !== undefined) {
      inputText(body.display_name, "display_name", 255);
      if ([".", ".."].includes(body.display_name) || /[\\/]/u.test(body.display_name)) {
        throw new TypeError("display_name must not contain a filesystem path");
      }
    }
    return {
      body,
      selector,
      commandId: body.command_id,
      kind: "ingest_media",
      resultRevision: selector.kind === "current" ? 0 : body.expected_revision + 1
    };
  }
  if (body.action === "import_subtitles") {
    inputExact(body, "timeline action", ["action", "project", "command_id", "idempotency_key"], [
      "expected_revision", "expected_change_token", "cues", "srt_text", "srt_artifact_id", "track",
      "start_offset_seconds", "text_style", "replace_existing"
    ]);
    const selector = inputSelector(body.project);
    inputConcurrency(body, selector);
    inputIdentifier(body.command_id, "command_id");
    inputText(body.idempotency_key, "idempotency_key", 256);
    if (["cues", "srt_text", "srt_artifact_id"].filter((key) => Object.hasOwn(body, key)).length !== 1) throw new TypeError("subtitle import requires exactly one source");
    if (body.cues !== undefined && (!Array.isArray(body.cues) || body.cues.length < 1 || body.cues.length > MAX_SUBTITLE_CUES)) throw new RangeError("cues exceeds its item bound");
    if (body.srt_text !== undefined && (typeof body.srt_text !== "string" || new TextEncoder().encode(body.srt_text).byteLength > MAX_SUBTITLE_BYTES)) throw new RangeError("srt_text exceeds its byte bound");
    if (body.srt_artifact_id !== undefined) inputIdentifier(body.srt_artifact_id, "srt_artifact_id", ARTIFACT_ID);
    if (body.track !== undefined) inputInteger(body.track, "track", 0, 200);
    if (body.start_offset_seconds !== undefined) inputNumber(body.start_offset_seconds, "start_offset_seconds", -86_400, 86_400);
    if (body.text_style !== undefined && body.text_style !== null) {
      inputJson(inputRecord(body.text_style, "text_style"), "text_style", MAX_SUBTITLE_BYTES);
    }
    if (body.replace_existing !== undefined && typeof body.replace_existing !== "boolean") throw new TypeError("replace_existing must be boolean");
    return {
      body,
      selector,
      commandId: body.command_id,
      kind: "import_subtitles",
      resultRevision: selector.kind === "current" ? 0 : body.expected_revision + 1
    };
  }
  throw new TypeError("timeline action is unsupported");
}

function renderRequest(value, allowedActions) {
  const body = inputRecord(value, "render action");
  if (!allowedActions.has(body.action)) throw new TypeError("render action is unsupported");
  if (["operation", "cancel", "recover"].includes(body.action)) {
    inputExact(body, "render action", ["action", "operation_id"]);
    return { body, operationId: inputIdentifier(body.operation_id, "operation_id", OPERATION_ID) };
  }
  if (body.action === "submit") {
    inputExact(body, "render action", ["action", "project", "operation_id", "idempotency_key"], ["expected_revision", "expected_change_token"]);
  } else {
    inputExact(body, "render action", ["action", "project"], ["expected_revision", "expected_change_token"]);
  }
  const selector = inputSelector(body.project);
  inputConcurrency(body, selector);
  if (body.action === "submit") {
    inputIdentifier(body.operation_id, "operation_id", OPERATION_ID);
    inputText(body.idempotency_key, "idempotency_key", 256);
  }
  return {
    body,
    selector,
    operationId: body.operation_id ?? null,
    expectedRevision: selector.kind === "named" ? body.expected_revision : null,
    expectedChangeToken: selector.kind === "current" ? body.expected_change_token : null
  };
}

function audioRequest(value, allowedActions) {
  const body = inputRecord(value, "audio action");
  if (!allowedActions.has(body.action)) throw new TypeError("audio action is unsupported");
  if (["operation", "recover"].includes(body.action)) {
    inputExact(body, "audio action", ["action", "operation_id"]);
    return { body, operationId: inputIdentifier(body.operation_id, "operation_id", OPERATION_ID) };
  }
  inputExact(body, "audio action", ["action", "request"], body.action === "generate" ? ["operation_id", "idempotency_key"] : []);
  const request = inputExact(body.request, "audio request", ["style_id", "duration_s"], ["key", "tempo", "seed", "finish", "random"]);
  inputText(request.style_id, "audio request.style_id", 128);
  inputNumber(request.duration_s, "audio request.duration_s", 1, 600);
  if (request.key !== undefined) inputText(request.key, "audio request.key", 16);
  if (request.tempo !== undefined) inputNumber(request.tempo, "audio request.tempo", 20, 320);
  if (request.seed !== undefined) inputInteger(request.seed, "audio request.seed", 0, 2 ** 32 - 1);
  if (request.random !== undefined) {
    const selection = inputExact(request.random, "random selection", [], ["family", "mood", "energy", "brightness"]);
    if (request.style_id !== "__random__" || ![undefined, null, "electronic", "ambient", "cinematic", "acoustic", "world", "jazz", "classical"].includes(selection.family)) throw new TypeError("Random recipe identity is invalid");
    for (const key of ["mood", "energy", "brightness"]) if (selection[key] !== undefined) inputNumber(selection[key], key, 0, 1);
  }
  inputJson(request, "audio request", MAX_AUDIO_REQUEST_BYTES);
  if (body.action === "generate") {
    inputIdentifier(body.operation_id, "operation_id", OPERATION_ID);
    inputText(body.idempotency_key, "idempotency_key", 256);
  }
  return { body, operationId: body.operation_id ?? null };
}

function beatRequest(value, allowedActions) {
  const body = inputRecord(value, "beat action");
  if (!allowedActions.has(body.action)) throw new TypeError("beat action is unsupported");
  if (["operation", "cancel", "recover"].includes(body.action)) {
    inputExact(body, "beat action", ["action", "operation_id"]);
    return { body, operationId: inputIdentifier(body.operation_id, "operation_id", OPERATION_ID) };
  }
  if (body.action === "analyze") {
    inputExact(body, "beat action", ["action", "source_artifact_id", "operation_id", "idempotency_key"], ["settings", "max_duration_seconds"]);
  } else {
    inputExact(body, "beat action", ["action", "source_artifact_id"], ["settings", "max_duration_seconds"]);
  }
  inputIdentifier(body.source_artifact_id, "source_artifact_id", ARTIFACT_ID);
  if (body.settings !== undefined) {
    const settings = inputExact(body.settings, "beat settings", [], ["algorithm", "frequency_focus", "sensitivity", "min_interval", "max_beats"]);
    if (settings.algorithm !== undefined && settings.algorithm !== "onset_energy_v1") throw new TypeError("beat settings.algorithm is unsupported");
    if (settings.frequency_focus !== undefined && !["full", "low", "mid", "high"].includes(settings.frequency_focus)) throw new TypeError("beat settings.frequency_focus is unsupported");
    if (settings.sensitivity !== undefined) inputNumber(settings.sensitivity, "beat settings.sensitivity", 0, 1);
    if (settings.min_interval !== undefined) inputNumber(settings.min_interval, "beat settings.min_interval", 0.05, 2);
    if (settings.max_beats !== undefined) inputInteger(settings.max_beats, "beat settings.max_beats", 1, 20_000);
  }
  if (body.max_duration_seconds !== undefined) inputNumber(body.max_duration_seconds, "max_duration_seconds", 0.1, 1800);
  if (body.action === "analyze") {
    inputIdentifier(body.operation_id, "operation_id", OPERATION_ID);
    inputText(body.idempotency_key, "idempotency_key", 256);
  }
  return { body, operationId: body.operation_id ?? null, sourceArtifactId: body.source_artifact_id };
}

function requestOptions(body, timeoutMs, signal, maximum) {
  inputJson(body, "VME request", maximum);
  return { method: "POST", body, timeoutMs, signal: optionalSignal(signal) };
}

function readRequestOptions(body, timeoutMs, signal, maximum) {
  return { ...requestOptions(body, timeoutMs, signal, maximum), readOnly: true };
}

export class VMEClient {
  constructor(applicationClient, {
    requestTimeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
    effectTimeoutMs = DEFAULT_EFFECT_TIMEOUT_MS
  } = {}) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") {
      throw new TypeError("applicationClient must provide invoke()");
    }
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = requestTimeout(requestTimeoutMs, "requestTimeoutMs");
    this._effectTimeoutMs = requestTimeout(effectTimeoutMs, "effectTimeoutMs");
  }

  async projectCapabilities({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(PROJECTS_PATH, readRequestOptions({ action: "capabilities" }, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, validateProjectCapabilities, "VME project-capability response is invalid");
  }

  async listProjects({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(PROJECTS_PATH, readRequestOptions({ action: "list" }, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, validateProjectList, "VME project-list response is invalid");
  }

  async loadProject(project = { kind: "current" }, { signal = null } = {}) {
    const selector = inputSelector(project);
    const result = await this._applicationClient.invoke(PROJECTS_PATH, readRequestOptions({ action: "load", project: selector }, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => validateProjectLoad(value, selector), "VME project-load response is invalid");
  }

  async productionPreview({ project, production, signal = null }) {
    const selector = inputSelector(project);
    const selectedProduction = validateProductionInput(production);
    const body = { action: "production_preview", project: selector, production: selectedProduction };
    const result = await this._applicationClient.invoke(PROJECTS_PATH, requestOptions(body, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => validateProductionPreview(value, selector), "VME production-preview response is invalid");
  }

  async inspectDonorProject(sourceText, {mediaMap = {}, signal = null} = {}) {
    inputText(sourceText, "source_text", 4 * 1024 * 1024, { allowWhitespace: true });
    if (new TextEncoder().encode(sourceText).length > 4 * 1024 * 1024) throw new RangeError("Donor JSON exceeds 4 MiB");
    const result = await this._applicationClient.invoke(PROJECTS_PATH, readRequestOptions({action:"import_preview",source_text:sourceText,media_map:mediaMap},this._effectTimeoutMs,signal,MAX_PROJECT_BYTES));
    return checkedResponse(result, value => {
      record(value,"Donor import review");
      if (value.schema_version !== 1 || value.reads_source_paths !== false || !Array.isArray(value.sources) || value.sources.length > 10000) invalid("Donor import review is invalid");
      identifier(value.source_sha256,"Donor source SHA",SHA256);
      validateVMEProject(value.project);
      integer(value.missing_count,"Missing sources",0,value.sources.length);
      if (!Array.isArray(value.warnings) || value.warnings.length > 100) invalid("Donor warnings are invalid");
      for (const warning of value.warnings) boundedText(warning,"Donor warning",2000);
      for (const row of value.sources) {
        identifier(row.source_key,"Donor source key",SHA256);
        boundedText(row.label,"Donor media label",255);
        if (!Array.isArray(row.clip_ids) || row.clip_ids.length > 10000 || typeof row.missing !== "boolean") invalid("Donor source record is invalid");
      }
      rejectPrivateFields(value,"Donor review");
      return value;
    },"Donor project review is invalid");
  }

  async projectAction(request, { signal = null } = {}) {
    const expected = validateProjectActionInput(request);
    const result = await this._applicationClient.invoke(PROJECTS_PATH, requestOptions(expected.body, this._effectTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => {
      if (expected.body.action === "quarantine") {
        const receipt = exactRecord(value, "VME quarantine receipt", ["command_id", "project", "quarantined", "quarantine_id", "generation", "event_sequence", "preserved"]);
        if (receipt.command_id !== expected.commandId || !selectorsEqual(validateSelector(receipt.project), expected.selector) || receipt.quarantined !== true || receipt.preserved !== true) invalid("VME quarantine receipt differs");
        identifier(receipt.quarantine_id, "quarantine_id", SHA256);
        identifier(receipt.generation, "generation", GENERATION_ID);
        integer(receipt.event_sequence, "event_sequence", 1);
        return receipt;
      }
      if (expected.body.action === "delete") return validateCommandReceipt(value, expected, { deleted: true });
      if (expected.body.action === "production_create") {
        const receipt = validateCommandReceipt(value, expected, { extras: ["production_summary", "warnings"] });
        validateProductionSummaryAndWarnings(receipt.production_summary, receipt.warnings);
        return receipt;
      }
      return validateCommandReceipt(value, expected);
    }, "VME project-action response is invalid");
  }

  async timelineCapabilities({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(TIMELINE_PATH, readRequestOptions({ action: "capabilities" }, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, validateTimelineCapabilities, "VME timeline-capability response is invalid");
  }

  async beatMarkers({ project, sourceId, expectedRevision, expectedChangeToken, limit = 500, signal = null }) {
    const selector = inputSelector(project);
    const body = { action: "beat_markers", project: selector,
      source_id: inputIdentifier(sourceId, "sourceId"), limit: inputInteger(limit, "limit", 1, 20000) };
    if (selector.kind === "current") body.expected_change_token = expectedChangeToken;
    else body.expected_revision = expectedRevision;
    inputConcurrency(body, selector);
    const result = await this._applicationClient.invoke(TIMELINE_PATH,
      readRequestOptions(body, this._effectTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => {
      const r = exactRecord(value, "VME beat markers", ["schema_version", "selector", "revision", "change_token",
        "source_id", "source_mode", "events", "total_events", "truncated", "qualified", "paths_exposed", "executes"]);
      if (r.schema_version !== 1 || !selectorsEqual(validateSelector(r.selector), selector) || r.source_id !== sourceId ||
          !["audio_clip", "audio_track"].includes(r.source_mode) || r.qualified !== true || r.paths_exposed !== false || r.executes !== false) {
        invalid("VME beat marker identity or verification differs");
      }
      if (r.revision !== (selector.kind === "current" ? 0 : expectedRevision)) invalid("VME beat marker revision differs");
      assertChangeToken(r.change_token, selector);
      if (selector.kind === "current" && r.change_token !== expectedChangeToken) invalid("VME beat marker project changed");
      integer(r.total_events, "total_events", 0, 20000);
      if (!Array.isArray(r.events) || r.events.length !== Math.min(r.total_events, limit) ||
          r.truncated !== (r.total_events > limit)) invalid("VME beat marker count differs");
      let previous = -1;
      for (const raw of r.events) {
        const event = exactRecord(raw, "beat marker", ["time", "strength", "kind"]);
        finiteNumber(event.time, "beat time", 0, 86400);
        finiteNumber(event.strength, "beat strength", 0, 1);
        if (event.time <= previous || !["beat", "strong", "downbeat"].includes(event.kind)) invalid("VME beat markers are unordered or invalid");
        previous = event.time;
      }
      return r;
    }, "VME analyzed beat marker response is invalid");
  }

  async renderContract({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(TIMELINE_PATH, readRequestOptions({ action: "render_contract" }, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, validateRenderContract, "VME render-contract response is invalid");
  }

  async renderPreflight(project = { kind: "current" }, { signal = null } = {}) {
    const selector = inputSelector(project);
    const result = await this._applicationClient.invoke(TIMELINE_PATH, requestOptions({ action: "render_preflight", project: selector }, this._effectTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => validateRenderPreflight(value, selector), "VME render-preflight response is invalid");
  }

  async previewTimeline({ project, expectedRevision, expectedChangeToken, command, signal = null }) {
    const selector = inputSelector(project);
    const body = { action: "preview", project: selector, command: validateTimelineCommandInput(command) };
    if (selector.kind === "current") body.expected_change_token = expectedChangeToken;
    else body.expected_revision = expectedRevision;
    inputConcurrency(body, selector);
    const result = await this._applicationClient.invoke(TIMELINE_PATH, requestOptions(body, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => validateTimelinePreview(value, {
      selector,
      expectedRevision: selector.kind === "named" ? expectedRevision : null,
      expectedChangeToken: selector.kind === "current" ? expectedChangeToken : null
    }), "VME timeline-preview response is invalid");
  }

  async applyTimeline({ project, expectedRevision, expectedChangeToken, commandId, idempotencyKey, command, signal = null }) {
    const selector = inputSelector(project);
    const body = {
      action: "apply",
      project: selector,
      command: validateTimelineCommandInput(command),
      command_id: commandId,
      idempotency_key: idempotencyKey
    };
    if (selector.kind === "current") body.expected_change_token = expectedChangeToken;
    else body.expected_revision = expectedRevision;
    return this.timelineAction(body, { signal });
  }

  async timelineAction(request, { signal = null } = {}) {
    const expected = validateTimelineActionInput(request);
    const result = await this._applicationClient.invoke(TIMELINE_PATH, requestOptions(expected.body, this._effectTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => {
      const extras = expected.kind === "ingest_media" ? ["media", "ingress"] : expected.kind === "import_subtitles" ? ["subtitle_import"] : [];
      const receipt = validateCommandReceipt(value, expected, { extras });
      if (expected.kind === "ingest_media") validateMediaIngress(receipt, expected.body);
      if (expected.kind === "import_subtitles") validateSubtitleImport(receipt.subtitle_import, {
        inputFormat: Object.hasOwn(expected.body, "cues") ? "cues" : Object.hasOwn(expected.body, "srt_text") ? "srt_text" : "srt_artifact_id",
        track: expected.body.track ?? 2,
        startOffsetSeconds: expected.body.start_offset_seconds ?? 0,
        replaceExisting: expected.body.replace_existing ?? false
      });
      return receipt;
    }, "VME timeline-action response is invalid");
  }

  async timelineEvents(project = { kind: "current" }, { afterCursor = 0, limit = 100, generation = null, signal = null } = {}) {
    const selector = inputSelector(project);
    const expected = {
      selector,
      afterCursor: inputInteger(afterCursor, "afterCursor", 0),
      limit: inputInteger(limit, "limit", 1, MAX_TIMELINE_EVENTS),
      generation: generation === null ? null : inputIdentifier(generation, "generation", GENERATION_ID)
    };
    const body = { action: "events", project: selector, after_cursor: expected.afterCursor, limit: expected.limit };
    if (expected.generation !== null) body.generation = expected.generation;
    const result = await this._applicationClient.invoke(TIMELINE_PATH, readRequestOptions(body, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => validateTimelineEventPage(value, expected), "VME timeline-event response is invalid");
  }

  async renderCapabilities({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(RENDER_PATH, readRequestOptions({ action: "capabilities" }, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, validateRenderCapabilities, "VME render-capability response is invalid");
  }

  async probeEncoders({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(RENDER_PATH, requestOptions({ action: "probe_encoders" }, 125000, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => {
      record(value, "Encoder check");
      if (value.schema_version !== 1 || !Array.isArray(value.devices) || value.devices.length > 8) invalid("Encoder inventory is invalid");
      identifier(value.ffmpeg_sha256, "Encoder FFmpeg identity", SHA256);
      if (!Array.isArray(value.unavailable_families) || value.unavailable_families.length > 4) invalid("Encoder family inventory is invalid");
      for (const row of [value.cpu, ...value.devices]) {
        record(row, "Encoder result");
        if (typeof row.available !== "boolean" || !["libx264", "h264_nvenc"].includes(row.encoder)) invalid("Encoder result is invalid");
        boundedText(row.name, "Encoder device", 256);
        if (row.encoder === "h264_nvenc" && !/^GPU-[a-zA-Z0-9-]{8,80}$/.test(row.device_uuid)) invalid("Encoder GPU identity is invalid");
        if (row.encoder === "libx264" && row.device_uuid !== null) invalid("CPU encoder cannot select a GPU");
      }
      rejectPrivateFields(value, "Encoder check");
      return value;
    }, "VME encoder-check response is invalid");
  }

  async analyzeRender({ project, expectedRevision, expectedChangeToken, signal = null }) {
    const selector = inputSelector(project);
    const body = { action: "analyze", project: selector };
    if (selector.kind === "current") body.expected_change_token = expectedChangeToken;
    else body.expected_revision = expectedRevision;
    const expected = renderRequest(body, new Set(["analyze"]));
    const result = await this._applicationClient.invoke(RENDER_PATH, requestOptions(body, this._effectTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => validateRenderAnalysis(value, expected.selector, expected), "VME render-analysis response is invalid");
  }

  async renderAction(request, { signal = null } = {}) {
    const expected = renderRequest(request, new Set(["submit", "operation", "cancel", "recover"]));
    const result = await this._applicationClient.invoke(RENDER_PATH, requestOptions(expected.body, this._effectTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "VME render action", ["operation"]);
      validateRenderOperation(
        outcome.operation,
        expected.operationId,
        expected.body.action === "submit" ? expected : null
      );
      return outcome;
    }, "VME render-action response is invalid");
  }

  async renderEvents(operationId, { afterCursor = 0, limit = 1000, generation = null, signal = null } = {}) {
    const expected = operationEventRequest(operationId, afterCursor, limit, generation);
    const body = operationEventBody(expected);
    const result = await this._applicationClient.invoke(RENDER_PATH, requestOptions(body, this._requestTimeoutMs, signal, MAX_PROJECT_BYTES));
    return checkedResponse(result, (value) => validateOperationEventPage(value, expected), "VME render-event response is invalid");
  }

  async audioCapabilities({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(AUDIO_PATH, readRequestOptions({ action: "capabilities" }, this._requestTimeoutMs, signal, MAX_AUDIO_REQUEST_BYTES));
    return checkedResponse(result, validateAudioCapabilities, "VME audio-capability response is invalid");
  }

  async audioStyles({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions({ action: "styles" }, this._requestTimeoutMs, signal, MAX_AUDIO_REQUEST_BYTES));
    return checkedResponse(result, validateAudioStyles, "VME audio-style response is invalid");
  }

  async previewAudio(request, { signal = null } = {}) {
    const expected = audioRequest({ action: "dry_run", request }, new Set(["dry_run"]));
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions(expected.body, this._requestTimeoutMs, signal, MAX_AUDIO_REQUEST_BYTES));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "VME audio preview", ["status", "plan", "runtime", "renders_audio", "downloads_dependencies"]);
      if (outcome.status !== "planned" || outcome.renders_audio !== false || outcome.downloads_dependencies !== false) invalid("VME audio preview effect truth is invalid");
      validateAudioPlan(outcome.plan, "VME audio preview.plan");
      assertAudioPlanMatchesRequest(outcome.plan, expected.body.request, "VME audio preview.plan");
      record(outcome.runtime, "VME audio preview.runtime");
      return outcome;
    }, "VME audio-preview response is invalid");
  }

  async audioAction(request, { signal = null } = {}) {
    const expected = audioRequest(request, new Set(["generate", "operation", "recover"]));
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions(expected.body, this._effectTimeoutMs, signal, MAX_AUDIO_REQUEST_BYTES));
    return checkedResponse(result, (value) => expected.body.action !== "operation"
      ? validateAudioGeneration(
        value,
        expected.operationId,
        expected.body.action === "generate" ? expected.body.request : null
      )
      : validateAudioOperation(value, expected.operationId), "VME audio-action response is invalid");
  }

  async beatCapabilities({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(BEATS_PATH, readRequestOptions({ action: "capabilities" }, this._requestTimeoutMs, signal, MAX_BEAT_REQUEST_BYTES));
    return checkedResponse(result, validateBeatCapabilities, "VME beat-capability response is invalid");
  }

  async previewBeats({ sourceArtifactId, settings = {}, maxDurationSeconds = 1800, signal = null }) {
    const body = { action: "dry_run", source_artifact_id: sourceArtifactId, settings, max_duration_seconds: maxDurationSeconds };
    const expected = beatRequest(body, new Set(["dry_run"]));
    const result = await this._applicationClient.invoke(BEATS_PATH, requestOptions(expected.body, this._effectTimeoutMs, signal, MAX_BEAT_REQUEST_BYTES));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "VME beat preview", ["plan", "executes"]);
      if (outcome.executes !== false) invalid("VME beat preview effect truth is invalid");
      validateBeatPlan(outcome.plan, "VME beat preview.plan");
      assertBeatPlanMatchesRequest(outcome.plan, expected.body, "VME beat preview.plan");
      return outcome;
    }, "VME beat-preview response is invalid");
  }

  async beatAction(request, { signal = null } = {}) {
    const expected = beatRequest(request, new Set(["analyze", "operation", "cancel", "recover"]));
    const result = await this._applicationClient.invoke(BEATS_PATH, requestOptions(expected.body, this._effectTimeoutMs, signal, MAX_BEAT_REQUEST_BYTES));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "VME beat action", ["operation"]);
      validateBeatOperation(
        outcome.operation,
        expected.operationId,
        expected.body.action === "analyze" ? expected.sourceArtifactId : null
      );
      if (expected.body.action === "analyze") {
        assertBeatPlanMatchesRequest(outcome.operation.plan, expected.body, "VME beat operation.plan");
      }
      return outcome;
    }, "VME beat-action response is invalid");
  }

  async beatEvents(operationId, { afterCursor = 0, limit = 1000, generation = null, signal = null } = {}) {
    const expected = operationEventRequest(operationId, afterCursor, limit, generation);
    const body = operationEventBody(expected);
    const result = await this._applicationClient.invoke(BEATS_PATH, requestOptions(body, this._requestTimeoutMs, signal, MAX_BEAT_REQUEST_BYTES));
    return checkedResponse(result, (value) => validateOperationEventPage(value, expected), "VME beat-event response is invalid");
  }

  async transcriptionAction(request, { signal = null } = {}) {
    const body = inputExact(request, "transcription action", ["action", "input_artifact_id", "operation_id", "idempotency_key"], [
      "whisper_size", "language", "task", "project", "expected_revision", "expected_change_token",
      "track", "start_offset_seconds", "text_style", "replace_existing"
    ]);
    if (body.action !== "transcribe_to_subtitles") throw new TypeError("transcription action is unsupported");
    const expected = {
      operationId: inputIdentifier(body.operation_id, "operation_id", OPERATION_ID),
      inputArtifactId: inputIdentifier(body.input_artifact_id, "input_artifact_id", ARTIFACT_ID),
      selector: inputSelector(body.project ?? { kind: "current" }),
      whisperSize: body.whisper_size === undefined ? "base" : body.whisper_size,
      language: body.language === undefined ? null : body.language,
      task: body.task === undefined ? "transcribe" : body.task
    };
    expected.track = body.track ?? 2;
    expected.startOffsetSeconds = body.start_offset_seconds ?? 0;
    expected.replaceExisting = body.replace_existing ?? false;
    inputIdentifier(body.idempotency_key, "idempotency_key", OPAQUE_ID);
    if (!WHISPER_SIZES.has(expected.whisperSize)) throw new TypeError("whisper_size is unsupported");
    if (expected.language !== null) inputText(expected.language, "language", 32);
    if (!["transcribe", "translate"].includes(expected.task)) throw new TypeError("task is unsupported");
    validateASRRequest(expected.whisperSize, expected.task, expected.language);
    inputConcurrency(body, expected.selector);
    if (body.track !== undefined) inputInteger(body.track, "track", 0, 200);
    if (body.start_offset_seconds !== undefined) inputNumber(body.start_offset_seconds, "start_offset_seconds", -86_400, 86_400);
    if (body.text_style !== undefined && body.text_style !== null) inputJson(inputRecord(body.text_style, "text_style"), "text_style", MAX_SUBTITLE_BYTES);
    if (body.replace_existing !== undefined && typeof body.replace_existing !== "boolean") throw new TypeError("replace_existing must be boolean");
    expected.resultRevision = expected.selector.kind === "current" ? 0 : body.expected_revision + 1;
    const result = await this._applicationClient.invoke(TRANSCRIPTION_PATH, requestOptions(body, this._effectTimeoutMs, signal, MAX_TRANSCRIPTION_REQUEST_BYTES));
    return checkedResponse(result, (value) => validateTranscriptionResult(value, expected), "VME transcription response is invalid");
  }

  async productionAction(request, { signal = null } = {}) {
    const actions = { preview: ["plan"], start: ["production_id", "plan"], status: ["production_id"],
      resume: ["production_id", "retry_failed"], cancel: ["production_id"], list: ["after_document_id", "limit"],
      approve: ["production_id", "expected_review_token", "notes"], forget: ["production_id", "confirmation"] };
    if (!Object.hasOwn(actions, request?.action)) throw new TypeError("Unsupported production action");
    const body = inputExact(request, "Production", ["action"], actions[request.action]);
    if (!["preview", "list"].includes(body.action)) inputIdentifier(body.production_id, "production_id", OPERATION_ID);
    if (["preview", "start"].includes(body.action)) {
      inputRecord(body.plan, "plan");
      if (Object.hasOwn(body.plan, "source_project")) {
        inputExact(body.plan, "Saved project plan", ["source_project", "expected_revision"], ["render", "timeout_seconds", "source_render_operation_id"]);
        const selector = inputSelector(body.plan.source_project);
        if (selector.kind !== "named") throw new TypeError("Save the project with a name first");
        inputConcurrency(body.plan, selector);
        if (body.plan.render !== undefined && typeof body.plan.render !== "boolean") throw new TypeError("render must be boolean");
        if (body.plan.timeout_seconds !== undefined) inputInteger(body.plan.timeout_seconds, "timeout_seconds", 30, 7200);
        if (body.plan.source_render_operation_id !== undefined) inputIdentifier(body.plan.source_render_operation_id, "source_render_operation_id", OPERATION_ID);
      } else validateProductionInput(body.plan.production);
    }
    if (body.action === "list") {
      if (body.limit !== undefined) inputInteger(body.limit, "limit", 1, 100);
      if (body.after_document_id !== undefined) inputIdentifier(body.after_document_id, "after_document_id", OPERATION_ID);
    }
    inputJson(body, "Production", MAX_TRANSCRIPTION_REQUEST_BYTES);
    const result = await this._applicationClient.invoke("/vme/production", requestOptions(body, 30_000, signal, MAX_TRANSCRIPTION_REQUEST_BYTES));
    return checkedResponse(result, value => {
      record(value, "Production response");
      if (body.action === "preview") {
        if (value.provider_calls !== false || value.starts_process !== false || value.review_required !== true || !Array.isArray(value.warnings)) invalid("Invalid production preview");
        validateVMEProject(value.document);
      } else if (body.action === "list") {
        if (!Array.isArray(value.productions) || value.productions.length > 100) invalid("Invalid production list");
        for (const row of value.productions) { identifier(row.production_id, "Production ID", OPERATION_ID); validateSelector(row.project); }
      if (value.next_cursor !== undefined && value.next_cursor !== null) identifier(value.next_cursor, "Production cursor", OPERATION_ID);
      } else if (body.action === "forget") {
        if (value.production_id !== body.production_id || value.forgotten !== true || value.media_deleted !== false || value.project_deleted !== false) invalid("Invalid production forget receipt");
      } else {
        if (value.production_id !== body.production_id || typeof value.active !== "boolean" ||
          !["pending", "running", "paused", "speech_paused", "cleanup_required", "awaiting_review", "completed"].includes(value.state)) invalid("Invalid production status");
        validateSelector(value.project); record(value.receipts, "Production receipts");
        if (value.automatic_continuation !== undefined) {
          const continuation = exactRecord(value.automatic_continuation, "Automatic continuation", ["enrolled", "stop_requested"], ["delivery"]);
          booleanValue(continuation.enrolled, "Continuation enrollment"); booleanValue(continuation.stop_requested, "Continuation stop");
          if (continuation.delivery !== undefined) {
            const delivery = exactRecord(continuation.delivery, "Continuation delivery", ["schema_version", "production_id", "root_id",
              "occurrence_id", "request_id", "project_revision", "project_change_token", "state", "reason"]);
            if (delivery.schema_version !== 1 || delivery.production_id !== value.production_id || value.active || !continuation.enrolled ||
              !["not_published", "unconfirmed", "stale", "pending", "deferred", "resume_requested", "waiting_approval", "cleanup_required",
                "delivered", "failed", "cancelled", "blocked", "indeterminate"].includes(delivery.state)) invalid("Invalid continuation checkpoint");
            for (const key of ["root_id", "request_id"]) if (delivery[key] !== null) identifier(delivery[key], key, OPERATION_ID);
            if (delivery.occurrence_id !== null) identifier(delivery.occurrence_id, "Occurrence", SHA256);
            if (delivery.project_revision !== null) integer(delivery.project_revision, "Checkpoint revision", 1);
            if (delivery.project_change_token !== null) identifier(delivery.project_change_token, "Checkpoint change token", CHANGE_TOKEN);
            if ((delivery.project_revision === null) !== (delivery.project_change_token === null)) invalid("Incomplete checkpoint identity");
            if (delivery.reason !== null && !["continuation_expired", "authorization_or_control_unavailable", "checkpoint_or_saved_evidence_unavailable",
              "continuation_budget_exhausted", "execution_outcome_unconfirmed", "notification_cleanup_required", "deferrals_exhausted", "host_interrupted", "other"].includes(delivery.reason)) invalid("Invalid continuation reason");
            const unresolved = ["unconfirmed", "stale", "not_published"].includes(delivery.state);
            if ((!unresolved && [delivery.root_id, delivery.occurrence_id, delivery.request_id].includes(null)) ||
              (unresolved && (delivery.reason !== null || delivery.request_id !== null))) invalid("Invalid continuation evidence");
            if (value.review && !["stale", "unconfirmed"].includes(delivery.state) &&
              (delivery.project_revision !== value.review.revision || delivery.project_change_token !== value.review.change_token)) invalid("Continuation review differs");
          }
        }
        if (value.state === "awaiting_review") {
          record(value.review, "Production review"); identifier(value.review_token, "Review token", SHA256);
          if (!selectorsEqual(value.review.project, value.project) || typeof value.review.render_requested !== "boolean") invalid("Invalid production review");
        }
      }
      return value;
    }, "Creator production response is invalid");
  }

  async speechAction(request, { signal = null } = {}) {
    const actions = { preview: ["project", "expected_revision", "expected_change_token", "options"],
      start: ["batch_id", "project", "expected_revision", "expected_change_token", "options"],
      resume: ["batch_id", "retry_failed", "expected_revision", "expected_change_token"],
      status: ["batch_id"], cancel: ["batch_id"], list: [], forget: ["batch_id", "confirmation"] };
    if (!Object.hasOwn(actions, request?.action)) throw new TypeError("Unsupported timeline Speech action");
    const body = inputExact(request, "Speech batch", ["action"], actions[request.action]);
    if (!["list", "preview"].includes(body.action)) inputIdentifier(body.batch_id, "batch_id", /^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
    if (["start", "preview"].includes(body.action)) { inputSelector(body.project); inputConcurrency(body, body.project); inputRecord(body.options, "options"); }
    inputJson(body, "Speech batch", MAX_TRANSCRIPTION_REQUEST_BYTES);
    const value = await this._applicationClient.invoke("/vme/speech", requestOptions(body, 30_000, signal, MAX_TRANSCRIPTION_REQUEST_BYTES));
    return checkedResponse(value, result => {
      record(result, "Speech batch response");
      if (body.action === "preview") {
        record(result.plan, "Speech plan");
        if (!Array.isArray(result.plan.items) || result.plan.items.length < 1 || result.plan.items.length > 100 || result.plan.provider_calls !== false) invalid("Invalid Speech preview");
        if (!selectorsEqual(result.project, body.project)) invalid("Speech preview project differs");
      } else if (body.action === "list") {
        if (!Array.isArray(result.batches) || result.batches.length > 100) invalid("Speech batch list exceeds limit");
        result.batches.forEach(row => { identifier(row.batch_id, "batch ID", OPERATION_ID); validateSelector(row.project); });
      } else if (body.action === "forget") {
        if (result.batch_id !== body.batch_id || result.forgotten !== true || result.media_deleted !== false) invalid("Invalid batch forget receipt");
      } else {
        if (result.batch_id !== body.batch_id || result.schema_version !== 1 || typeof result.active !== "boolean" ||
          !["pending", "running", "placing", "paused", "project_conflict", "completed"].includes(result.state) ||
          !Array.isArray(result.items) || result.items.length < 1 || result.items.length > 100) invalid("Invalid Speech batch status");
        validateSelector(result.project);
        if (body.project && !selectorsEqual(result.project, body.project)) invalid("Speech batch project differs");
        for (const row of result.items) {
          identifier(row.clip_id, "Speech text clip", ENTITY_ID); integer(row.attempt, "Speech attempt", 1, 4);
          if (!["pending", "running", "failed", "completed"].includes(row.state)) invalid("Invalid Speech item state");
          if (row.result) {
            identifier(row.result.audio_artifact_id, "Speech audio", ARTIFACT_ID);
            finiteNumber(row.result.duration_seconds, "Speech duration", 0.001, 86400);
          }
        }
        if (result.completed_items !== result.items.filter(row => row.state === "completed").length) invalid("Speech completion count differs");
        if (result.state === "completed") {
          if (![1, 2, 3, 4].some(attempt => result.placement_receipt?.command_id === `${result.batch_id}:place:${attempt}`)) invalid("Completed Speech batch lacks its own placement");
          validateCommandReceipt(result.placement_receipt, { commandId: result.placement_receipt?.command_id, selector: result.project });
        }
      }
      return result;
    }, "Timeline Speech response is invalid");
  }
}

function validateProductionSummaryAndWarnings(summary, warnings) {
  const value = exactRecord(summary, "VME production summary", ["schema", "plan_sha256", "duration_seconds", "shot_count", "audio_track_count", "transition_count", "media_count"]);
  if (value.schema !== "agent-rocko.vme.production/1") invalid("VME production summary identity is invalid");
  identifier(value.plan_sha256, "VME production summary.plan_sha256", SHA256);
  finiteNumber(value.duration_seconds, "VME production summary.duration_seconds", 0.001, 86_400);
  ["shot_count", "audio_track_count", "transition_count", "media_count"].forEach((field) => integer(value[field], `VME production summary.${field}`, 0, MAX_MEDIA_ITEMS));
  if (!Array.isArray(warnings) || warnings.length > 256) invalid("VME production warnings exceed their bound");
  warnings.forEach((item, index) => boundedText(item, `VME production warnings[${index}]`, 2048));
}

function validateMediaIngress(receipt, request) {
  validateMediaItem(receipt.media, "VME media-ingress receipt.media");
  if (receipt.media.media_id !== request.media_id || receipt.media.sha256 !== request.sha256 || receipt.media.size_bytes !== request.size_bytes || receipt.media.media_type !== request.media_type.toLowerCase()) invalid("VME media-ingress identity differs");
  const ingress = exactRecord(receipt.ingress, "VME media-ingress receipt.ingress", ["content_encoding", "verified_size_bytes", "verified_sha256", "content_returned", "source_paths_exposed", "read_capability_id", "content_capability_id"]);
  if (ingress.content_encoding !== "base64" || ingress.verified_size_bytes !== request.size_bytes || ingress.verified_sha256 !== request.sha256 || ingress.content_returned !== false || ingress.source_paths_exposed !== false || ingress.read_capability_id !== "artifacts.read" || ingress.content_capability_id !== "artifacts.content") invalid("VME media-ingress verification differs");
}

function operationEventRequest(operationId, afterCursor, limit, generation) {
  return {
    operationId: inputIdentifier(operationId, "operationId", OPERATION_ID),
    afterCursor: inputInteger(afterCursor, "afterCursor", 0),
    limit: inputInteger(limit, "limit", 1, MAX_OPERATION_EVENTS),
    generation: generation === null ? null : inputIdentifier(generation, "generation")
  };
}

function operationEventBody(expected) {
  const body = { action: "events", operation_id: expected.operationId, after_cursor: expected.afterCursor, limit: expected.limit };
  if (expected.generation !== null) body.generation = expected.generation;
  return body;
}

export const VME_CLIENT_LIMITS = Object.freeze({
  maximumProjectBytes: MAX_PROJECT_BYTES,
  maximumInlineMediaBytes: MAX_INLINE_MEDIA_BYTES,
  maximumProjects: MAX_PROJECTS,
  maximumMediaItems: MAX_MEDIA_ITEMS,
  maximumClips: MAX_CLIPS,
  maximumTracks: MAX_TRACKS,
  maximumTransitions: MAX_TRANSITIONS,
  maximumTimelineEvents: MAX_TIMELINE_EVENTS,
  maximumOperationEvents: MAX_OPERATION_EVENTS,
  maximumSubtitleCues: MAX_SUBTITLE_CUES,
  maximumSubtitleBytes: MAX_SUBTITLE_BYTES,
  whisperSizes: Object.freeze([...WHISPER_SIZES]),
  timelineCommandTypes: Object.freeze([...TIMELINE_COMMAND_TYPES])
});
