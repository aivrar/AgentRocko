"use strict";

import { ArtifactClientError, validArtifactMediaType, validateArtifactSummary } from "./artifact-client.js";
import {
  OperationsViewModelError,
  validateProductOperationSnapshot
} from "./operations-view-model.js";

const AUDIO_PATH = "/media/audio";
const FINISH_PATH = "/media/finish";
const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;
const DEFAULT_EFFECT_TIMEOUT_MS = 15 * 60 * 1000;
const DEFAULT_STREAM_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_REQUEST_BYTES = 1024 * 1024;
const MAX_BROWSER_RESPONSE_BYTES = 8 * 1024 * 1024;
const MAX_FINISH_PLAN_BYTES = 64 * 1024;
const MAX_AUDIO_SOURCE_BYTES = 512 * 1024 * 1024;
const MAX_AUDIO_WORKING_BYTES = 2 * 1024 * 1024 * 1024;
const MAX_AUDIO_DURATION_SECONDS = 4 * 60 * 60;
const MAX_AUDIO_EDITS = 128;
const MAX_AUDIO_PEAK_BUCKETS = 4096;
const MIN_AUDIO_PEAK_BUCKETS = 64;
const MAX_FINISH_EVENTS = 10_000;
const MAX_JSON_DEPTH = 24;
const MAX_JSON_NODES = 500_000;
const MAX_JSON_STRING_BYTES = 1024 * 1024;

const TEXT_ENCODER = new TextEncoder();
const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const OPERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$/;
const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const SAFE_CODE = /^[a-z][a-z0-9_.-]{0,127}$/;
const MEDIA_TYPE = /^[^\s\0/]+\/[^\s\0/]+$/u;
const PHASES = new Set([
  "validate", "dry_run", "submit", "admit", "start", "progress", "persist",
  "verify", "review", "complete", "cancel", "fail", "recover", "drain",
  "unload", "cleanup"
]);
const AUDIO_OUTPUT_MEDIA_TYPES = Object.freeze({
  wav: "audio/wav", flac: "audio/flac", ogg: "audio/ogg", mp3: "audio/mpeg"
});
const FINISH_MODES = new Set([
  "audio_compose", "measure_loudness", "extract_frame",
  "audio_finish", "video_finish", "extract_audio", "replace_audio", "add_audio", "remux"
]);
const FINISH_CONTAINERS = new Set(["json", "jpg", "flac", "m4a", "mkv", "mov", "mp3", "mp4", "ogg", "wav", "webm"]);
const FINISH_AUDIO_CODECS = new Set(["aac", "copy", "flac", "libmp3lame", "libopus", "pcm_s16le", "pcm_s24le"]);
const FINISH_VIDEO_CODECS = new Set(["mjpeg", "copy", "libaom-av1", "libvpx-vp9", "libx264", "libx265"]);
const PRIVATE_RESPONSE_FIELDS = new Set([
  "relative_path", "path", "url", "endpoint", "token", "auth", "argv",
  "arguments", "command", "environment", "env", "stdout", "stderr"
]);

const AUDIO_EFFECTS = Object.freeze({
  cut: { params: { start_sec: [0, 14_400], end_sec: [0, 14_400] }, defaults: null, range: true },
  trim: { params: { start_sec: [0, 14_400], end_sec: [0, 14_400] }, defaults: null, range: true },
  silence: { params: { start_sec: [0, 14_400], end_sec: [0, 14_400] }, defaults: null, range: true },
  fade_in: { params: { start_sec: [0, 14_400], end_sec: [0, 14_400] }, defaults: null, range: true },
  fade_out: { params: { start_sec: [0, 14_400], end_sec: [0, 14_400] }, defaults: null, range: true },
  gain: { params: { db: [-60, 30] }, defaults: { db: 0 } },
  pad: { params: { front_sec: [0, 60], end_sec: [0, 60] }, defaults: { front_sec: 0, end_sec: 0 } },
  tempo: { params: { factor: [0.25, 4] }, defaults: { factor: 1 } },
  pitch: { params: { semitones: [-24, 24] }, defaults: { semitones: 0 } },
  eq_highpass: { params: { cutoff_hz: [20, 192_000] }, defaults: { cutoff_hz: 80 } },
  eq_lowpass: { params: { cutoff_hz: [100, 192_000] }, defaults: { cutoff_hz: 12_000 } },
  eq_shelf_low: { params: { cutoff_hz: [20, 192_000], gain_db: [-24, 24] }, defaults: { cutoff_hz: 200, gain_db: 0 } },
  eq_shelf_high: { params: { cutoff_hz: [100, 192_000], gain_db: [-24, 24] }, defaults: { cutoff_hz: 4_000, gain_db: 0 } },
  reverb: { params: { room_size: [0, 1], damping: [0, 1], wet: [0, 1] }, defaults: { room_size: 0.5, damping: 0.5, wet: 0.3 } },
  echo: { params: { delay_sec: [0.01, 2], feedback: [0, 0.95], wet: [0, 1] }, defaults: { delay_sec: 0.25, feedback: 0.4, wet: 0.4 } },
  compressor: {
    params: { threshold_db: [-60, 0], ratio: [1, 30], attack_ms: [0.1, 500], release_ms: [1, 2_000], makeup_db: [0, 30] },
    defaults: { threshold_db: -20, ratio: 4, attack_ms: 10, release_ms: 150, makeup_db: 0 }
  },
  de_reverb: { params: { strength: [0, 1] }, defaults: { strength: 0.5 } },
  de_ess: { params: { strength: [0, 1] }, defaults: { strength: 0.5 } },
  noise_gate: { params: { threshold_db: [-90, 0], attack_ms: [0.1, 100], release_ms: [1, 1_000] }, defaults: { threshold_db: -50, attack_ms: 5, release_ms: 100 } },
  normalize_lufs: { params: { target_lufs: [-36, -6] }, defaults: { target_lufs: -16 } },
  normalize_peak: { params: { target: [0.1, 1] }, defaults: { target: 0.95 } }
});

export class MediaProcessClientError extends Error {
  constructor(message, { code = "media.client_invalid_response", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "MediaProcessClientError";
    this.code = code;
  }
}

function invalid(message) {
  throw new MediaProcessClientError(message);
}

function record(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) invalid(`${name} must be an object`);
  return value;
}

function inputRecord(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) throw new TypeError(`${name} must be an object`);
  return value;
}

function exactFields(value, fields, name, { input = false } = {}) {
  const selected = input ? inputRecord(value, name) : record(value, name);
  const actual = Object.keys(selected).sort();
  const expected = [...fields].sort();
  if (actual.length !== expected.length || actual.some((field, index) => field !== expected[index])) {
    if (input) throw new TypeError(`${name} fields differ from the contract`);
    invalid(`${name} fields differ from the contract`);
  }
  return selected;
}

function allowedFields(value, allowed, name) {
  const selected = inputRecord(value, name);
  const unexpected = Object.keys(selected).filter((field) => !allowed.has(field));
  if (unexpected.length) throw new TypeError(`${name} contains unsupported fields: ${unexpected.sort().join(", ")}`);
  return selected;
}

function integer(value, name, minimum = 0, maximum = Number.MAX_SAFE_INTEGER, { response = false } = {}) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    if (response) invalid(`${name} is outside its bound`);
    throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function positiveJsonInteger(value, name) {
  if (!Number.isFinite(value) || !Number.isInteger(value) || value < 1) invalid(`${name} must be a positive JSON integer`);
  return value;
}

function finite(value, name, minimum, maximum, { exclusiveMinimum = false, response = false } = {}) {
  const valid = typeof value === "number" && Number.isFinite(value) &&
    (exclusiveMinimum ? value > minimum : value >= minimum) && value <= maximum;
  if (!valid) {
    if (response) invalid(`${name} is outside its bound`);
    throw new RangeError(`${name} must be within its finite bound`);
  }
  return value;
}

function inputArtifactId(value, name = "artifactId") {
  if (typeof value !== "string" || !ARTIFACT_ID.test(value)) throw new TypeError(`${name} is invalid`);
  return value;
}

function responseArtifactId(value, name = "artifact_id") {
  if (typeof value !== "string" || !ARTIFACT_ID.test(value)) invalid(`${name} is invalid`);
  return value;
}

function inputOperationId(value, name = "operationId") {
  if (typeof value !== "string" || !OPERATION_ID.test(value)) throw new TypeError(`${name} is invalid`);
  return value;
}

function responseOpaqueId(value, name) {
  if (typeof value !== "string" || !OPAQUE_ID.test(value)) invalid(`${name} is invalid`);
  return value;
}

function idempotencyKey(value) {
  if (typeof value !== "string" || value.length === 0) throw new TypeError("idempotencyKey is invalid");
  for (const character of value) {
    if (character !== " " && /[\p{C}\p{Z}]/u.test(character)) throw new TypeError("idempotencyKey must be printable text");
  }
  if (TEXT_ENCODER.encode(value).byteLength > 256) throw new RangeError("idempotencyKey exceeds 256 UTF-8 bytes");
  return value;
}

function optionalSignal(value) {
  if (value === null) return null;
  if (!value || typeof value !== "object" || typeof value.aborted !== "boolean" ||
      typeof value.addEventListener !== "function" || typeof value.removeEventListener !== "function") {
    throw new TypeError("signal must be an AbortSignal or null");
  }
  return value;
}

function jsonBytes(value, name, maximum) {
  let encoded;
  try {
    encoded = JSON.stringify(value);
  } catch (cause) {
    throw new TypeError(`${name} must be finite acyclic JSON`, { cause });
  }
  if (encoded === undefined) throw new TypeError(`${name} must be finite JSON`);
  const size = TEXT_ENCODER.encode(encoded).byteLength;
  if (size > maximum) throw new RangeError(`${name} exceeds ${maximum} bytes`);
  return size;
}

function safeJson(value, name) {
  const ancestors = new Set();
  let nodes = 0;
  const visit = (item, path, depth) => {
    nodes += 1;
    if (nodes > MAX_JSON_NODES || depth > MAX_JSON_DEPTH) invalid(`${name} exceeds its JSON bound`);
    if (item === null || typeof item === "boolean") return;
    if (typeof item === "number") {
      if (!Number.isFinite(item)) invalid(`${path} must be finite`);
      return;
    }
    if (typeof item === "string") {
      if (TEXT_ENCODER.encode(item).byteLength > MAX_JSON_STRING_BYTES) invalid(`${path} exceeds its text bound`);
      return;
    }
    if (typeof item !== "object" || ancestors.has(item)) invalid(`${path} must be acyclic JSON`);
    ancestors.add(item);
    if (Array.isArray(item)) {
      if (item.length > MAX_FINISH_EVENTS) invalid(`${path} exceeds its array bound`);
      item.forEach((child, index) => visit(child, `${path}[${index}]`, depth + 1));
    } else {
      const keys = Object.keys(item);
      if (keys.length > 512) invalid(`${path} exceeds its field bound`);
      for (const key of keys) {
        if (PRIVATE_RESPONSE_FIELDS.has(key)) invalid(`${path}.${key} exposes a private field`);
        visit(item[key], `${path}.${key}`, depth + 1);
      }
    }
    ancestors.delete(item);
  };
  visit(value, name, 0);
  return value;
}

function requestOptions(body, timeoutMs, signal) {
  optionalSignal(signal);
  jsonBytes(body, "media request", MAX_REQUEST_BYTES);
  return { method: "POST", body, timeoutMs, signal };
}

function checked(value, validate, message) {
  try {
    safeJson(value, message);
    return validate(value);
  } catch (cause) {
    if (cause instanceof MediaProcessClientError) throw cause;
    if (!(cause instanceof ArtifactClientError) && !(cause instanceof OperationsViewModelError)) throw cause;
    throw new MediaProcessClientError(message, { cause });
  }
}

function sameJson(left, right) {
  const canonical = (value) => {
    if (Array.isArray(value)) return value.map(canonical);
    if (value !== null && typeof value === "object") {
      return Object.fromEntries(Object.keys(value).sort().map((key) => [key, canonical(value[key])]));
    }
    return value;
  };
  return JSON.stringify(canonical(left)) === JSON.stringify(canonical(right));
}

function normalizeAudioEdits(value) {
  if (!Array.isArray(value) || value.length > MAX_AUDIO_EDITS) throw new RangeError(`edits must contain at most ${MAX_AUDIO_EDITS} items`);
  return value.map((raw, index) => {
    const edit = exactFields(raw, ["type", "params"], `edits[${index}]`, { input: true });
    const contract = AUDIO_EFFECTS[edit.type];
    if (!contract) throw new TypeError(`edits[${index}].type is unsupported`);
    const params = allowedFields(edit.params, new Set(Object.keys(contract.params)), `edits[${index}].params`);
    const merged = { ...(contract.defaults ?? {}), ...params };
    const normalized = {};
    for (const [field, bounds] of Object.entries(contract.params)) {
      if (!Object.hasOwn(merged, field)) throw new TypeError(`edits[${index}].params.${field} is required`);
      normalized[field] = finite(merged[field], `edits[${index}].params.${field}`, bounds[0], bounds[1]);
    }
    if (contract.range && normalized.end_sec <= normalized.start_sec) {
      throw new RangeError(`edits[${index}].params.end_sec must be greater than start_sec`);
    }
    return { type: edit.type, params: normalized };
  });
}

function audioRequest(sourceArtifactId, edits, outputFormat) {
  const format = typeof outputFormat === "string" ? outputFormat.toLowerCase().replace(/^\./u, "") : "";
  if (!Object.hasOwn(AUDIO_OUTPUT_MEDIA_TYPES, format)) throw new TypeError("outputFormat is unsupported");
  return {
    source_artifact_id: inputArtifactId(sourceArtifactId, "sourceArtifactId"),
    edits: normalizeAudioEdits(edits),
    output_format: format
  };
}

// A media type may carry parameters ("audio/wav; codecs=pcm"). The bare lower-case type/subtype
// must be well formed, and every check or comparison below uses that bare type; null when invalid.
function responseMediaType(value) {
  const type = validArtifactMediaType(value);
  return type !== null && MEDIA_TYPE.test(type) ? type : null;
}

function validateAudioPlan(value, expected = null) {
  const plan = exactFields(value, [
    "source_artifact_id", "source_media_type", "source_size_bytes", "source_duration_s",
    "sample_rate", "channels", "edits", "output_format", "output_media_type",
    "estimated_working_bytes", "loads_models", "downloads_implicitly"
  ], "media.audio plan");
  responseArtifactId(plan.source_artifact_id, "media.audio plan.source_artifact_id");
  const sourceType = responseMediaType(plan.source_media_type);
  if (sourceType === null || !sourceType.startsWith("audio/")) invalid("media.audio source media type is invalid");
  integer(plan.source_size_bytes, "media.audio plan.source_size_bytes", 1, MAX_AUDIO_SOURCE_BYTES, { response: true });
  finite(plan.source_duration_s, "media.audio plan.source_duration_s", 0, MAX_AUDIO_DURATION_SECONDS, { exclusiveMinimum: true, response: true });
  integer(plan.sample_rate, "media.audio plan.sample_rate", 1, 1_000_000, { response: true });
  integer(plan.channels, "media.audio plan.channels", 1, 1024, { response: true });
  let normalized;
  try {
    normalized = normalizeAudioEdits(plan.edits);
  } catch (cause) {
    throw new MediaProcessClientError("media.audio plan edits are invalid", { cause });
  }
  if (!sameJson(normalized, plan.edits)) invalid("media.audio plan edits are not normalized");
  if (!Object.hasOwn(AUDIO_OUTPUT_MEDIA_TYPES, plan.output_format) ||
      plan.output_media_type !== AUDIO_OUTPUT_MEDIA_TYPES[plan.output_format]) invalid("media.audio output format is invalid");
  integer(plan.estimated_working_bytes, "media.audio plan.estimated_working_bytes", 1, MAX_AUDIO_WORKING_BYTES, { response: true });
  if (plan.loads_models !== false || plan.downloads_implicitly !== false) invalid("media.audio plan effect truth is invalid");
  if (expected && (plan.source_artifact_id !== expected.source_artifact_id ||
      plan.output_format !== expected.output_format || !sameJson(plan.edits, expected.edits))) {
    invalid("media.audio plan differs from the request");
  }
  return plan;
}

function validateAudioCapabilities(value) {
  const result = exactFields(value, [
    "available", "missing", "effects", "output_formats", "max_source_bytes",
    "max_working_bytes", "max_duration_s", "max_edits", "one_python", "venv",
    "downloads_implicitly", "loads_models", "donor_sha256"
  ], "media.audio capabilities");
  if (typeof result.available !== "boolean" || !Array.isArray(result.missing) || result.missing.length > 8) invalid("media.audio availability is invalid");
  const missing = new Set();
  result.missing.forEach((item) => {
    responseOpaqueId(item, "media.audio missing dependency");
    if (missing.has(item)) invalid("media.audio missing dependencies are duplicated");
    missing.add(item);
  });
  const formats = exactFields(result.output_formats, Object.keys(AUDIO_OUTPUT_MEDIA_TYPES), "media.audio output formats");
  Object.values(formats).forEach((item) => { if (typeof item !== "boolean") invalid("media.audio output-format readiness is invalid"); });
  const effects = record(result.effects, "media.audio effects");
  const effectNames = Object.keys(AUDIO_EFFECTS);
  if (result.available && (Object.keys(effects).length !== effectNames.length || effectNames.some((name) => !Object.hasOwn(effects, name)))) invalid("media.audio effect catalog is incomplete");
  if (!result.available && Object.keys(effects).length !== 0) invalid("blocked media.audio capabilities expose unverified effects");
  for (const [name, raw] of Object.entries(effects)) {
    if (!Object.hasOwn(AUDIO_EFFECTS, name)) invalid("media.audio effect catalog contains an unsupported effect");
    const effect = exactFields(raw, ["available", "missing", "defaults"], `media.audio effect ${name}`);
    if (typeof effect.available !== "boolean" || !Array.isArray(effect.missing) || effect.missing.length > 8) invalid(`media.audio effect ${name} readiness is invalid`);
    effect.missing.forEach((item) => responseOpaqueId(item, `media.audio effect ${name} missing dependency`));
    record(effect.defaults, `media.audio effect ${name} defaults`);
    if (!sameJson(effect.defaults, AUDIO_EFFECTS[name].defaults ?? {})) invalid(`media.audio effect ${name} defaults differ`);
  }
  if (result.max_source_bytes !== MAX_AUDIO_SOURCE_BYTES || result.max_working_bytes !== MAX_AUDIO_WORKING_BYTES ||
      result.max_duration_s !== MAX_AUDIO_DURATION_SECONDS || result.max_edits !== MAX_AUDIO_EDITS ||
      result.one_python !== true || result.venv !== false || result.downloads_implicitly !== false || result.loads_models !== false ||
      typeof result.donor_sha256 !== "string" || !SHA256.test(result.donor_sha256)) invalid("media.audio capability limits or effect truth differ");
  return result;
}

function validateWaveform(value, expectedArtifactId, requestedBuckets) {
  const result = exactFields(value, ["source_artifact_id", "waveform"], "media.audio peaks");
  if (result.source_artifact_id !== expectedArtifactId) invalid("media.audio peaks crossed artifact identity");
  const waveform = exactFields(result.waveform, ["duration_sec", "sample_rate", "buckets", "peaks", "rms"], "media.audio waveform");
  finite(waveform.duration_sec, "media.audio waveform.duration_sec", 0, MAX_AUDIO_DURATION_SECONDS, { response: true });
  integer(waveform.sample_rate, "media.audio waveform.sample_rate", 1, 1_000_000, { response: true });
  integer(waveform.buckets, "media.audio waveform.buckets", 0, requestedBuckets, { response: true });
  if (!Array.isArray(waveform.peaks) || !Array.isArray(waveform.rms) ||
      waveform.peaks.length !== waveform.buckets || waveform.rms.length !== waveform.buckets) invalid("media.audio waveform arrays disagree with buckets");
  waveform.peaks.forEach((raw, index) => {
    if (!Array.isArray(raw) || raw.length !== 2 || raw.some((item) => typeof item !== "number" || !Number.isFinite(item))) invalid(`media.audio waveform.peaks[${index}] is invalid`);
    if (raw[0] > raw[1]) invalid(`media.audio waveform.peaks[${index}] is reversed`);
  });
  waveform.rms.forEach((item, index) => {
    if (typeof item !== "number" || !Number.isFinite(item) || item < 0) invalid(`media.audio waveform.rms[${index}] is invalid`);
  });
  return result;
}

function validateArtifactManifest(value, name, { operationId: expectedOperation, sourceArtifactId }) {
  const artifact = exactFields(value, [
    "schema_version", "artifact_id", "sha256", "size_bytes", "media_type", "created_at_ns",
    "producer", "operation_id", "job_id", "parent_artifact_ids", "provenance", "metadata"
  ], name);
  validateArtifactSummary({
    schema_version: artifact.schema_version,
    artifact_id: artifact.artifact_id,
    sha256: artifact.sha256,
    size_bytes: artifact.size_bytes,
    media_type: artifact.media_type,
    created_at_ns: artifact.created_at_ns,
    producer: artifact.producer,
    operation_id: artifact.operation_id,
    job_id: artifact.job_id,
    parent_artifact_ids: artifact.parent_artifact_ids
  }, name);
  if (artifact.operation_id !== expectedOperation || artifact.job_id !== `media-audio:${expectedOperation}` ||
      artifact.producer !== "agent-rocko.tts.audio-editor" || !artifact.media_type.startsWith("audio/") ||
      artifact.parent_artifact_ids.length !== 1 || artifact.parent_artifact_ids[0] !== sourceArtifactId) {
    invalid(`${name} lineage differs from the render request`);
  }
  record(artifact.provenance, `${name}.provenance`);
  record(artifact.metadata, `${name}.metadata`);
  return artifact;
}

function validateAudioRender(value, expectedOperation, expectedPlan = null) {
  const result = exactFields(value, [
    "operation_id", "artifact", "artifact_reference", "plan", "render",
    "technical_validation", "perceptual_review", "private_fields_redacted"
  ], "media.audio render result");
  if (result.operation_id !== expectedOperation || result.private_fields_redacted !== true) invalid("media.audio render identity or redaction truth differs");
  const plan = validateAudioPlan(result.plan, expectedPlan);
  const artifact = validateArtifactManifest(result.artifact, "media.audio output artifact", {
    operationId: expectedOperation,
    sourceArtifactId: plan.source_artifact_id
  });
  if (artifact.media_type !== plan.output_media_type) invalid("media.audio output artifact media type differs from its plan");
  const reference = exactFields(result.artifact_reference, [
    "reference_id", "artifact_id", "owner_kind", "owner_id", "purpose", "created_at_ns", "retain_until_ns"
  ], "media.audio artifact reference");
  responseOpaqueId(reference.reference_id, "media.audio artifact reference.reference_id");
  if (reference.artifact_id !== artifact.artifact_id || reference.owner_kind !== "operation" ||
      reference.owner_id !== expectedOperation || reference.purpose !== "media-audio-output" ||
      reference.retain_until_ns !== null) invalid("media.audio artifact reference lineage differs");
  positiveJsonInteger(reference.created_at_ns, "media.audio artifact reference.created_at_ns");
  const render = record(result.render, "media.audio render metrics");
  if (Object.keys(render).length !== 0) {
    exactFields(render, ["duration_sec", "sample_rate", "size_bytes", "samples"], "media.audio render metrics");
    finite(render.duration_sec, "media.audio render.duration_sec", 0, MAX_AUDIO_DURATION_SECONDS, { response: true });
    integer(render.sample_rate, "media.audio render.sample_rate", 1, 1_000_000, { response: true });
    integer(render.size_bytes, "media.audio render.size_bytes", 1, Number.MAX_SAFE_INTEGER, { response: true });
    integer(render.samples, "media.audio render.samples", 0, Number.MAX_SAFE_INTEGER, { response: true });
    if (render.size_bytes !== artifact.size_bytes) invalid("media.audio render metrics differ from the output artifact");
  }
  const technical = exactFields(result.technical_validation, ["valid", "sha256", "size_bytes", "strict_effect_application"], "media.audio technical validation");
  if (technical.valid !== true || technical.sha256 !== artifact.sha256 || technical.size_bytes !== artifact.size_bytes || technical.strict_effect_application !== true) invalid("media.audio technical validation differs from its artifact");
  const review = exactFields(result.perceptual_review, ["status"], "media.audio perceptual review");
  if (review.status !== "not_run") invalid("media.audio perceptual-review truth is invalid");
  return result;
}

function validateAudioOperation(value, expectedOperation) {
  const result = exactFields(value, ["operation"], "media.audio operation response");
  const operation = exactFields(result.operation, [
    "schema_version", "operation_id", "capability_id", "action", "plan", "state", "attempt",
    "artifact_ids", "result", "failure_code", "revision", "created_at_ns", "updated_at_ns"
  ], "media.audio operation");
  if (operation.schema_version !== 1 || operation.operation_id !== expectedOperation ||
      operation.capability_id !== "media.audio" || operation.action !== "render" || operation.attempt !== 1 ||
      !new Set(["reserved", "completed", "failed", "indeterminate"]).has(operation.state)) invalid("media.audio operation identity or state is invalid");
  validateAudioPlan(operation.plan);
  if (!Array.isArray(operation.artifact_ids) || operation.artifact_ids.length > 16 ||
      operation.artifact_ids.some((item) => typeof item !== "string" || !ARTIFACT_ID.test(item)) ||
      new Set(operation.artifact_ids).size !== operation.artifact_ids.length) invalid("media.audio operation artifact identities are invalid");
  if (operation.result === null) {
    if (operation.state === "completed" || operation.artifact_ids.length !== 0) invalid("media.audio operation result truth is inconsistent");
  } else {
    if (operation.state !== "completed") invalid("media.audio operation result is nonterminal");
    const completed = validateAudioRender(operation.result, expectedOperation, operation.plan);
    if (operation.artifact_ids.length !== 1 || operation.artifact_ids[0] !== completed.artifact.artifact_id) invalid("media.audio operation artifacts differ from its result");
  }
  if (operation.failure_code !== null && (typeof operation.failure_code !== "string" ||
      TEXT_ENCODER.encode(operation.failure_code).byteLength > 256)) invalid("media.audio operation failure_code is invalid");
  integer(operation.revision, "media.audio operation.revision", 1, Number.MAX_SAFE_INTEGER, { response: true });
  positiveJsonInteger(operation.created_at_ns, "media.audio operation.created_at_ns");
  positiveJsonInteger(operation.updated_at_ns, "media.audio operation.updated_at_ns");
  if (operation.updated_at_ns < operation.created_at_ns) invalid("media.audio operation timestamps are reversed");
  return result;
}

function normalizeFinishTrim(value) {
  const trim = allowedFields(value, new Set(["start_seconds", "duration_seconds"]), "plan.trim");
  const result = {};
  if (Object.hasOwn(trim, "start_seconds")) result.start_seconds = finite(trim.start_seconds, "plan.trim.start_seconds", 0, 604_800);
  if (Object.hasOwn(trim, "duration_seconds")) result.duration_seconds = finite(trim.duration_seconds, "plan.trim.duration_seconds", 0, 604_800, { exclusiveMinimum: true });
  return result;
}

function normalizeFinishAudio(value) {
  const allowed = new Set([
    "fade_in_seconds", "fade_out_seconds", "gain_db", "target_lufs", "true_peak_db",
    "loudness_range_lu", "limiter_db", "compressor", "equalizer", "highpass_hz",
    "lowpass_hz", "denoise_db", "tempo", "pitch_policy"
  ]);
  const audio = allowedFields(value, allowed, "plan.audio");
  const result = {};
  const bounds = {
    fade_in_seconds: [0, 600, true], fade_out_seconds: [0, 600, true], gain_db: [-60, 30],
    target_lufs: [-36, -5], true_peak_db: [-9, 0], loudness_range_lu: [1, 50],
    limiter_db: [-24, 0], highpass_hz: [10, 20_000], lowpass_hz: [20, 48_000],
    denoise_db: [-80, -20], tempo: [0.5, 2]
  };
  for (const [field, contract] of Object.entries(bounds)) {
    if (Object.hasOwn(audio, field)) result[field] = finite(audio[field], `plan.audio.${field}`, contract[0], contract[1], { exclusiveMinimum: contract[2] === true });
  }
  if (Object.hasOwn(result, "target_lufs")) {
    if (!Object.hasOwn(result, "true_peak_db")) result.true_peak_db = -1;
    if (!Object.hasOwn(result, "loudness_range_lu")) result.loudness_range_lu = 11;
  }
  if (Object.hasOwn(result, "highpass_hz") && Object.hasOwn(result, "lowpass_hz") && result.highpass_hz >= result.lowpass_hz) throw new RangeError("plan.audio highpass_hz must be below lowpass_hz");
  if (Object.hasOwn(result, "tempo")) {
    if (audio.pitch_policy !== "preserve_pitch") throw new TypeError("plan.audio tempo requires pitch_policy=preserve_pitch");
    result.pitch_policy = "preserve_pitch";
  } else if (Object.hasOwn(audio, "pitch_policy")) throw new TypeError("plan.audio.pitch_policy requires tempo");
  if (Object.hasOwn(audio, "compressor")) {
    const compressor = exactFields(audio.compressor, ["threshold_db", "ratio", "attack_ms", "release_ms", "makeup_db"], "plan.audio.compressor", { input: true });
    result.compressor = {
      threshold_db: finite(compressor.threshold_db, "plan.audio.compressor.threshold_db", -60, 0),
      ratio: finite(compressor.ratio, "plan.audio.compressor.ratio", 1, 20),
      attack_ms: finite(compressor.attack_ms, "plan.audio.compressor.attack_ms", 0.01, 2_000),
      release_ms: finite(compressor.release_ms, "plan.audio.compressor.release_ms", 1, 9_000),
      makeup_db: finite(compressor.makeup_db, "plan.audio.compressor.makeup_db", 0, 30)
    };
  }
  if (Object.hasOwn(audio, "equalizer")) {
    if (!Array.isArray(audio.equalizer) || audio.equalizer.length > 16) throw new RangeError("plan.audio.equalizer must contain at most 16 bands");
    const bands = audio.equalizer.map((raw, index) => {
      const band = exactFields(raw, ["frequency_hz", "width_q", "gain_db"], `plan.audio.equalizer[${index}]`, { input: true });
      return {
        frequency_hz: finite(band.frequency_hz, `plan.audio.equalizer[${index}].frequency_hz`, 10, 48_000),
        width_q: finite(band.width_q, `plan.audio.equalizer[${index}].width_q`, 0.1, 20),
        gain_db: finite(band.gain_db, `plan.audio.equalizer[${index}].gain_db`, -24, 24)
      };
    });
    if (bands.length) result.equalizer = bands;
  }
  return result;
}

function normalizeFrameVideo(value) {
  const video = allowedFields(value, new Set(["width"]), "frame settings");
  return Object.hasOwn(video, "width") ? { width: integer(video.width, "Frame width", 64, 4096) } : {};
}

function normalizeFinishVideo(value) {
  const video = allowedFields(value, new Set(["width", "height", "fit", "fps", "sharpen", "denoise", "brightness", "contrast", "saturation"]), "plan.video");
  const result = {};
  if (Object.hasOwn(video, "width") !== Object.hasOwn(video, "height")) throw new TypeError("plan.video width and height must be supplied together");
  if (Object.hasOwn(video, "width")) {
    result.width = integer(video.width, "plan.video.width", 16, 16_384);
    result.height = integer(video.height, "plan.video.height", 16, 16_384);
    if (result.width % 2 || result.height % 2) throw new RangeError("plan.video width and height must be even");
    result.fit = video.fit ?? "contain";
    if (!new Set(["contain", "cover", "stretch"]).has(result.fit)) throw new TypeError("plan.video.fit is unsupported");
  } else if (Object.hasOwn(video, "fit")) throw new TypeError("plan.video.fit requires width and height");
  const bounds = { fps: [1, 240], sharpen: [0, 2], denoise: [0, 10], brightness: [-1, 1], contrast: [0, 2, true], saturation: [0, 3, true] };
  for (const [field, contract] of Object.entries(bounds)) {
    if (Object.hasOwn(video, field)) result[field] = finite(video[field], `plan.video.${field}`, contract[0], contract[1], { exclusiveMinimum: contract[2] === true });
  }
  return result;
}

function normalizeFinishOutput(value) {
  const output = allowedFields(value, new Set(["container", "audio_codec", "video_codec", "sample_rate_hz", "channels", "pixel_format"]), "plan.output");
  if (!Object.hasOwn(output, "container") || !Object.hasOwn(output, "audio_codec") || !Object.hasOwn(output, "video_codec")) {
    throw new TypeError("plan.output requires container, audio_codec, and video_codec");
  }
  if (!FINISH_CONTAINERS.has(output.container)) throw new TypeError("plan.output.container is unsupported");
  if (output.audio_codec !== null && !FINISH_AUDIO_CODECS.has(output.audio_codec)) throw new TypeError("plan.output.audio_codec is unsupported");
  if (output.video_codec !== null && !FINISH_VIDEO_CODECS.has(output.video_codec)) throw new TypeError("plan.output.video_codec is unsupported");
  if (output.audio_codec === null && output.video_codec === null && output.container !== "json") throw new TypeError("plan.output requires at least one codec");
  const audioCompatibility = {
    json: new Set([null]), jpg: new Set([null]),
    wav: new Set(["pcm_s16le", "pcm_s24le"]), flac: new Set(["flac"]), mp3: new Set(["libmp3lame"]),
    ogg: new Set(["libopus", "flac"]), m4a: new Set(["aac"]), webm: new Set(["libopus", "copy", null]),
    mp4: new Set(["aac", "copy", null]), mov: new Set(["aac", "copy", "pcm_s16le", "pcm_s24le", null]),
    mkv: new Set([...FINISH_AUDIO_CODECS, null])
  };
  const videoCompatibility = {
    json: new Set([null]), jpg: new Set(["mjpeg"]),
    webm: new Set(["libaom-av1", "libvpx-vp9", "copy", null]),
    mp4: new Set(["libaom-av1", "libx264", "libx265", "copy", null]),
    mov: new Set(["libx264", "libx265", "copy", null]),
    mkv: new Set([...FINISH_VIDEO_CODECS, null]), flac: new Set([null]), m4a: new Set([null]),
    mp3: new Set([null]), ogg: new Set([null]), wav: new Set([null])
  };
  if (!audioCompatibility[output.container].has(output.audio_codec)) throw new TypeError("plan.output audio codec is incompatible with its container");
  if (!videoCompatibility[output.container].has(output.video_codec)) throw new TypeError("plan.output video codec is incompatible with its container");
  const result = {
    container: output.container,
    audio_codec: output.audio_codec,
    video_codec: output.video_codec,
    sample_rate_hz: null,
    channels: null,
    pixel_format: null
  };
  if (output.sample_rate_hz !== undefined && output.sample_rate_hz !== null) result.sample_rate_hz = integer(output.sample_rate_hz, "plan.output.sample_rate_hz", 8_000, 384_000);
  if (output.channels !== undefined && output.channels !== null) result.channels = integer(output.channels, "plan.output.channels", 1, 16);
  if (output.pixel_format !== undefined && output.pixel_format !== null) {
    if (!new Set(["yuv420p", "yuv422p", "yuv444p", "yuv420p10le"]).has(output.pixel_format)) throw new TypeError("plan.output.pixel_format is unsupported");
    result.pixel_format = output.pixel_format;
  }
  if (result.audio_codec === null && (result.sample_rate_hz !== null || result.channels !== null)) throw new TypeError("plan.output audio settings require an audio codec");
  if (result.video_codec === null && result.pixel_format !== null) throw new TypeError("plan.output pixel format requires a video codec");
  return result;
}

function normalizeFinishExecution(value) {
  const execution = allowedFields(value, new Set(["threads", "timeout_seconds", "overwrite_audio_duration_policy"]), "plan.execution");
  const policy = execution.overwrite_audio_duration_policy ?? "shortest";
  if (!new Set(["shortest", "preserve_video"]).has(policy)) throw new TypeError("plan.execution overwrite policy is unsupported");
  return {
    threads: integer(execution.threads ?? 1, "plan.execution.threads", 1, 32),
    timeout_seconds: integer(execution.timeout_seconds ?? 3_600, "plan.execution.timeout_seconds", 1, 86_395),
    overwrite_audio_duration_policy: policy
  };
}

export function normalizeFinishedMediaPlan(value) {
  const plan = exactFields(value, [
    "schema_version", "mode", "input_artifact_id", "secondary_audio_artifact_id",
    "trim", "audio", "video", "output", "execution", ...(Object.hasOwn(value ?? {}, "composition") ? ["composition"] : [])
  ], "plan", { input: true });
  if (plan.schema_version !== 1) throw new TypeError("plan.schema_version is unsupported");
  if (!FINISH_MODES.has(plan.mode)) throw new TypeError("plan.mode is unsupported");
  const primary = inputArtifactId(plan.input_artifact_id, "plan.input_artifact_id");
  const secondary = plan.secondary_audio_artifact_id === null
    ? null
    : inputArtifactId(plan.secondary_audio_artifact_id, "plan.secondary_audio_artifact_id");
  if (new Set(["replace_audio", "add_audio"]).has(plan.mode)) {
    if (secondary === null) throw new TypeError(`${plan.mode} requires plan.secondary_audio_artifact_id`);
  } else if (secondary !== null) throw new TypeError("plan.secondary_audio_artifact_id is only valid for add_audio or replace_audio");
  const normalized = {
    schema_version: 1,
    mode: plan.mode,
    input_artifact_id: primary,
    secondary_audio_artifact_id: secondary,
    trim: normalizeFinishTrim(plan.trim),
    audio: normalizeFinishAudio(plan.audio),
    video: plan.mode === "extract_frame" ? normalizeFrameVideo(plan.video) : normalizeFinishVideo(plan.video),
    output: normalizeFinishOutput(plan.output),
    execution: normalizeFinishExecution(plan.execution)
  };
  if (plan.mode === "audio_compose") {
    const composition = allowedFields(plan.composition, new Set(["segments", "crossfade_seconds", "title"]), "composition");
    if (!Array.isArray(composition.segments) || composition.segments.length < 2 || composition.segments.length > 64) throw new RangeError("Composition requires 2–64 segments.");
    const fade = finite(composition.crossfade_seconds ?? 4, "crossfade_seconds", 0, 30);
    const text = (value, name, maximum) => {
      if (typeof value !== "string" || [...value].length > maximum || /[\u0000-\u001f\u007f]/u.test(value)) throw new TypeError(`${name} is invalid`);
      return value;
    };
    const segments = composition.segments.map(raw => {
      allowedFields(raw, new Set(["artifact_id", "start_seconds", "end_seconds", "gain_db", "label"]), "segment");
      const start = finite(raw.start_seconds ?? 0, "segment start", 0, 604800);
      const end = raw.end_seconds == null ? null : finite(raw.end_seconds, "segment end", 0, 604800);
      if (end !== null && end - start <= fade) throw new RangeError("Each segment must exceed its crossfade.");
      return {artifact_id:inputArtifactId(raw.artifact_id), start_seconds:start, end_seconds:end,
        gain_db:finite(raw.gain_db ?? 0, "segment gain", -48, 24), label:text(raw.label ?? "", "segment label", 200)};
    });
    if (segments[0].artifact_id !== primary) throw new TypeError("First segment must match the primary artifact.");
    if (Object.keys(normalized.trim).length || Object.keys(normalized.video).length || Object.keys(normalized.audio).some(key => !["target_lufs", "true_peak_db", "loudness_range_lu"].includes(key))) throw new TypeError("Composition accepts segment trims/gain and master loudness only.");
    if (normalized.output.video_codec !== null || [null,"copy"].includes(normalized.output.audio_codec) || ![null,1,2].includes(normalized.output.channels)) throw new TypeError("Composition requires encoded mono/stereo audio.");
    normalized.composition = {segments, crossfade_seconds:fade, title:text(composition.title ?? "Audio composition", "composition title", 120)};
  } else if (plan.composition !== undefined && plan.composition !== null) throw new TypeError("Composition is only valid in audio_compose mode.");
  if (normalized.mode === "measure_loudness") {
    if (Object.keys(normalized.audio).length || Object.keys(normalized.video).length || normalized.output.container !== "json") throw new TypeError("Loudness measurement requires unchanged audio and a JSON report.");
  } else if (normalized.mode === "extract_frame") {
    if (Object.keys(normalized.audio).length || Object.keys(normalized.video).some(key => key !== "width") || Object.hasOwn(normalized.trim, "duration_seconds") || normalized.output.container !== "jpg" || normalized.output.pixel_format !== null) throw new TypeError("Frame extraction accepts a timestamp, optional width and JPEG output only.");
    if (normalized.video.width !== undefined) integer(normalized.video.width, "Frame width", 64, 4096);
  } else if (["json", "jpg"].includes(normalized.output.container) || normalized.output.video_codec === "mjpeg") throw new TypeError("JSON/JPEG outputs require a media inspection mode.");
  if (normalized.mode === "remux" && (Object.keys(normalized.trim).length || Object.keys(normalized.audio).length || Object.keys(normalized.video).length)) throw new TypeError("remux cannot include transforms or trim");
  if (new Set(["audio_finish", "extract_audio"]).has(normalized.mode) && Object.keys(normalized.video).length) throw new TypeError(`${normalized.mode} cannot include video transforms`);
  if (new Set(["audio_finish", "extract_audio"]).has(normalized.mode) && normalized.output.video_codec !== null) throw new TypeError(`${normalized.mode} cannot select a video codec`);
  if (new Set(["video_finish", "replace_audio", "add_audio"]).has(normalized.mode) && normalized.output.video_codec === null) throw new TypeError(`${normalized.mode} requires an output video codec`);
  if (new Set(["replace_audio", "add_audio"]).has(normalized.mode) && normalized.output.audio_codec === null) throw new TypeError(`${normalized.mode} requires an output audio codec`);
  if (normalized.mode === "add_audio" && Object.keys(normalized.audio).length) throw new TypeError("add_audio does not accept a shared audio transform");
  if (normalized.mode === "remux" && (!new Set([null, "copy"]).has(normalized.output.audio_codec) || !new Set([null, "copy"]).has(normalized.output.video_codec))) throw new TypeError("remux codecs must be copy or null");
  if (normalized.mode !== "remux" && normalized.output.audio_codec === "copy" && Object.keys(normalized.audio).length) throw new TypeError("audio transforms cannot use codec copy");
  if (normalized.mode !== "remux" && normalized.output.video_codec === "copy" && Object.keys(normalized.video).length) throw new TypeError("video transforms cannot use codec copy");
  jsonBytes(normalized, "plan", MAX_FINISH_PLAN_BYTES);
  return normalized;
}

function validateStringArray(value, name, maximum = 256) {
  if (!Array.isArray(value) || value.length > maximum) invalid(`${name} exceeds its item bound`);
  const seen = new Set();
  value.forEach((item, index) => {
    if (typeof item !== "string" || item.length === 0 || TEXT_ENCODER.encode(item).byteLength > 1024) invalid(`${name}[${index}] is invalid`);
    if (seen.has(item)) invalid(`${name} contains duplicates`);
    seen.add(item);
  });
  return value;
}

function validateCapabilityMatrix(value) {
  const matrix = exactFields(value, [
    "schema_version", "modes", "containers", "audio_codecs", "video_codecs",
    "audio_operations", "video_operations", "deferred_operations", "accepts_filesystem_paths",
    "accepts_ffmpeg_arguments", "accepts_filter_expressions", "gpu_required",
    ...(value && Object.hasOwn(value, "loudness_normalization") ? ["loudness_normalization"] : [])
  ], "media.finish capability matrix");
  if (matrix.schema_version !== 1) invalid("media.finish capability schema is unsupported");
  validateStringArray(matrix.modes, "media.finish modes");
  validateStringArray(matrix.containers, "media.finish containers");
  validateStringArray(matrix.audio_codecs, "media.finish audio codecs");
  validateStringArray(matrix.video_codecs, "media.finish video codecs");
  if (matrix.modes.length !== FINISH_MODES.size || matrix.containers.length !== FINISH_CONTAINERS.size ||
      matrix.audio_codecs.length !== FINISH_AUDIO_CODECS.size || matrix.video_codecs.length !== FINISH_VIDEO_CODECS.size ||
      matrix.modes.some((item) => !FINISH_MODES.has(item)) || matrix.containers.some((item) => !FINISH_CONTAINERS.has(item)) ||
      matrix.audio_codecs.some((item) => !FINISH_AUDIO_CODECS.has(item)) || matrix.video_codecs.some((item) => !FINISH_VIDEO_CODECS.has(item))) invalid("media.finish capability values are unsupported");
  validateStringArray(matrix.audio_operations, "media.finish audio operations");
  validateStringArray(matrix.video_operations, "media.finish video operations");
  validateStringArray(matrix.deferred_operations, "media.finish deferred operations");
  if (Object.hasOwn(matrix, "loudness_normalization")) {
    const normalization = exactFields(matrix.loudness_normalization, [
      "calibration_passes_per_audio_stream", "encoded_verification", "public_measurement_mode", "perceptual_review"
    ], "media.finish loudness normalization");
    if (normalization.calibration_passes_per_audio_stream !== 2 ||
        normalization.encoded_verification !== "EBU R128 per selected audio stream" ||
        normalization.public_measurement_mode !== "measure_loudness" ||
        normalization.perceptual_review !== false) invalid("media.finish loudness normalization truth differs");
  }
  if (matrix.accepts_filesystem_paths !== false || matrix.accepts_ffmpeg_arguments !== false ||
      matrix.accepts_filter_expressions !== false || matrix.gpu_required !== false) invalid("media.finish safety or resource truth differs");
  return matrix;
}

function validateFinishAvailability(value) {
  const availability = exactFields(value, ["available", "blockers", "ffmpeg", "ffprobe", "resource_governed"], "media.finish availability");
  if (typeof availability.available !== "boolean" || typeof availability.resource_governed !== "boolean") invalid("media.finish availability truth is invalid");
  validateStringArray(availability.blockers, "media.finish blockers", 16);
  for (const field of ["ffmpeg", "ffprobe"]) {
    if (availability[field] !== null) {
      const binary = exactFields(availability[field], ["name", "sha256"], `media.finish ${field}`);
      if (typeof binary.name !== "string" || binary.name.length === 0 || binary.name.length > 256 || /[\\/\0]/u.test(binary.name) || typeof binary.sha256 !== "string" || !SHA256.test(binary.sha256)) invalid(`media.finish ${field} identity is invalid`);
    }
  }
  if (availability.available !== (availability.blockers.length === 0)) invalid("media.finish availability disagrees with blockers");
  return availability;
}

function validateResourceVector(value, name) {
  const vector = exactFields(value, [
    "cpu_millicores", "ram_bytes", "process_slots", "io_read_bytes_per_second",
    "io_write_bytes_per_second", "vram_bytes_by_device", "network_receive_bytes_per_second",
    "network_send_bytes_per_second", "provider_slots_by_provider"
  ], name);
  for (const field of ["cpu_millicores", "ram_bytes", "process_slots", "io_read_bytes_per_second", "io_write_bytes_per_second", "network_receive_bytes_per_second", "network_send_bytes_per_second"]) {
    integer(vector[field], `${name}.${field}`, 0, Number.MAX_SAFE_INTEGER, { response: true });
  }
  for (const field of ["vram_bytes_by_device", "provider_slots_by_provider"]) {
    const mapping = record(vector[field], `${name}.${field}`);
    if (Object.keys(mapping).length > 256) invalid(`${name}.${field} exceeds its entry bound`);
    for (const [key, amount] of Object.entries(mapping)) {
      responseOpaqueId(key, `${name}.${field} key`);
      integer(amount, `${name}.${field}.${key}`, 0, Number.MAX_SAFE_INTEGER, { response: true });
    }
  }
  return vector;
}

function validateFinishAnalysis(value, expectedPlan) {
  const analysis = exactFields(value, [
    "schema_version", "plan", "plan_sha256", "inputs", "capability_matrix",
    "estimated_resources", "temporary_space", "availability", "execution_ready",
    "loads_weights", "starts_process"
  ], "media.finish analysis");
  if (analysis.schema_version !== 1 || typeof analysis.plan_sha256 !== "string" || !SHA256.test(analysis.plan_sha256)) invalid("media.finish analysis identity is invalid");
  let normalized;
  try {
    normalized = normalizeFinishedMediaPlan(analysis.plan);
  } catch (cause) {
    throw new MediaProcessClientError("media.finish response plan is invalid", { cause });
  }
  if (!sameJson(normalized, expectedPlan)) invalid("media.finish analysis plan differs from the request");
  const parents = expectedPlan.composition ? [...new Set(expectedPlan.composition.segments.map(segment => segment.artifact_id))] : [expectedPlan.input_artifact_id, ...(expectedPlan.secondary_audio_artifact_id === null ? [] : [expectedPlan.secondary_audio_artifact_id])];
  if (!Array.isArray(analysis.inputs) || analysis.inputs.length !== parents.length) invalid("media.finish analysis inputs differ from the plan");
  analysis.inputs.forEach((raw, index) => {
    const input = exactFields(raw, ["artifact_id", "media_type", "size_bytes", "sha256"], `media.finish input[${index}]`);
    if (input.artifact_id !== parents[index] || input.sha256 !== parents[index].slice(7) || responseMediaType(input.media_type) === null) invalid(`media.finish input[${index}] identity is invalid`);
    integer(input.size_bytes, `media.finish input[${index}].size_bytes`, 1, Number.MAX_SAFE_INTEGER, { response: true });
  });
  validateCapabilityMatrix(analysis.capability_matrix);
  validateResourceVector(analysis.estimated_resources, "media.finish estimated resources");
  const temporary = exactFields(analysis.temporary_space, ["estimated_bytes", "available_bytes", "reserved_headroom_bytes"], "media.finish temporary space");
  Object.entries(temporary).forEach(([field, amount]) => integer(amount, `media.finish temporary_space.${field}`, 0, Number.MAX_SAFE_INTEGER, { response: true }));
  validateFinishAvailability(analysis.availability);
  if (typeof analysis.execution_ready !== "boolean" || analysis.execution_ready !== analysis.availability.available || analysis.loads_weights !== false || analysis.starts_process !== false) invalid("media.finish analysis effect truth is invalid");
  return analysis;
}

function validateFinishCapabilities(value) {
  const result = exactFields(value, ["capability_matrix", "availability"], "media.finish capabilities");
  validateCapabilityMatrix(result.capability_matrix);
  validateFinishAvailability(result.availability);
  return result;
}

function validateFinishOperation(value, expectedOperation, expectedIdempotency = null) {
  validateProductOperationSnapshot(value, { operationId: expectedOperation });
  if (value.source_authority !== "media.finish" || value.mode !== "job" || value.jobs.length !== 1) invalid("media.finish operation authority or mode differs");
  const job = value.jobs[0];
  if (job.source_authority !== "media.finish" || job.job_id !== `media:${expectedOperation}` || job.attempt < 1) invalid("media.finish job identity differs");
  if (expectedIdempotency !== null && value.idempotency_key !== expectedIdempotency) invalid("media.finish operation idempotency identity differs");
  if (job.output_artifact_ids.length > 16 || job.output_artifact_ids.some((item) => !ARTIFACT_ID.test(item))) invalid("media.finish output artifact identities are invalid");
  if (value.final_receipt !== null) {
    const receipt = record(value.final_receipt, "media.finish final receipt");
    if (value.state !== "completed" || job.output_artifact_ids.length < 2 ||
        receipt.output_artifact_id !== job.output_artifact_ids[0] ||
        receipt.processing_manifest_artifact_id !== job.output_artifact_ids[1]) invalid("media.finish final receipt differs from its output artifacts");
    responseArtifactId(receipt.output_artifact_id, "media.finish final receipt.output_artifact_id");
    responseArtifactId(receipt.processing_manifest_artifact_id, "media.finish final receipt.processing_manifest_artifact_id");
  }
  return value;
}

function validateFinishOperationResult(value, expectedOperation, expectedIdempotency = null) {
  const result = exactFields(value, ["operation"], "media.finish operation result");
  validateFinishOperation(result.operation, expectedOperation, expectedIdempotency);
  return result;
}

function finishEventRequest(operationId, { afterCursor = 0, limit = 1000, generation = null } = {}) {
  const selectedLimit = integer(limit, "limit", 1, MAX_FINISH_EVENTS);
  const selectedAfter = integer(afterCursor, "afterCursor", 0, Number.MAX_SAFE_INTEGER - selectedLimit);
  if (generation !== null && (typeof generation !== "string" || !OPAQUE_ID.test(generation))) throw new TypeError("generation is invalid");
  return { operationId: inputOperationId(operationId), afterCursor: selectedAfter, limit: selectedLimit, generation };
}

function validateFinishEvent(value, expected, index) {
  const event = exactFields(value, [
    "schema_version", "generation", "event_id", "operation_id", "job_id", "cursor",
    "event_type", "phase", "occurred_at_ns", "causation_id", "correlation_id",
    "payload", "source_authority", "source_event_hash"
  ], `media.finish event[${index}]`);
  if (event.schema_version !== 1 || event.generation !== expected.generation ||
      event.operation_id !== expected.operationId || event.job_id !== `media:${expected.operationId}` ||
      event.cursor !== expected.afterCursor + index + 1 || event.source_authority !== "media.finish") invalid(`media.finish event[${index}] crossed identity or cursor`);
  responseOpaqueId(event.event_id, `media.finish event[${index}].event_id`);
  if (typeof event.event_type !== "string" || !SAFE_CODE.test(event.event_type) || !event.event_type.startsWith("media.finish.")) invalid(`media.finish event[${index}].event_type is invalid`);
  if (!PHASES.has(event.phase)) invalid(`media.finish event[${index}].phase is invalid`);
  positiveJsonInteger(event.occurred_at_ns, `media.finish event[${index}].occurred_at_ns`);
  if (event.causation_id !== null) responseOpaqueId(event.causation_id, `media.finish event[${index}].causation_id`);
  if (event.correlation_id !== expected.operationId) invalid(`media.finish event[${index}].correlation_id differs`);
  record(event.payload, `media.finish event[${index}].payload`);
  if (typeof event.source_event_hash !== "string" || !SHA256.test(event.source_event_hash)) invalid(`media.finish event[${index}].source_event_hash is invalid`);
  return event;
}

function validateFinishEventPage(value, request) {
  const page = exactFields(value, [
    "generation", "operation_id", "after_cursor", "next_cursor", "has_more", "events", "replacement_snapshot"
  ], "media.finish event page");
  responseOpaqueId(page.generation, "media.finish event page.generation");
  if (page.operation_id !== request.operationId || page.after_cursor !== request.afterCursor || typeof page.has_more !== "boolean") invalid("media.finish event page crossed request identity");
  integer(page.next_cursor, "media.finish event page.next_cursor", request.afterCursor, Number.MAX_SAFE_INTEGER, { response: true });
  if (!Array.isArray(page.events) || page.events.length > request.limit) invalid("media.finish event page exceeds its requested bound");
  if (page.replacement_snapshot !== null) {
    if (request.generation === null || request.generation === page.generation || page.events.length !== 0 ||
        page.next_cursor !== request.afterCursor || page.has_more !== false) invalid("media.finish replacement snapshot semantics are invalid");
    validateFinishOperation(page.replacement_snapshot, request.operationId);
    if (page.replacement_snapshot.generation !== page.generation) invalid("media.finish replacement snapshot crossed generation");
  } else {
    if (request.generation !== null && page.generation !== request.generation) invalid("media.finish event page changed generation without replacement truth");
    page.events.forEach((event, index) => validateFinishEvent(event, {
      operationId: request.operationId,
      generation: page.generation,
      afterCursor: request.afterCursor
    }, index));
    const expectedNext = page.events.at(-1)?.cursor ?? request.afterCursor;
    if (page.next_cursor !== expectedNext) invalid("media.finish event page next_cursor differs from its tail");
  }
  return page;
}

function validateStreamEvent(value, request, state) {
  const event = exactFields(value, ["sequence", "eventType", "data"], "media.finish stream event");
  if (event.sequence !== state.sequence + 1) invalid("media.finish stream sequence is discontinuous");
  state.sequence = event.sequence;
  if (event.eventType === "media.finish.event") {
    if (state.replacement) invalid("media.finish stream delivered an event after replacement");
    const expectedGeneration = state.generation ?? request.generation ?? responseOpaqueId(
      event.data?.generation,
      "media.finish stream event.generation"
    );
    const data = validateFinishEvent(event.data, {
      operationId: request.operationId,
      generation: expectedGeneration,
      afterCursor: request.afterCursor
    }, state.normalEvents);
    if (state.generation === null) state.generation = data.generation;
    if (request.generation !== null && data.generation !== request.generation) invalid("media.finish stream changed generation without replacement truth");
    state.normalEvents += 1;
    state.nextCursor = data.cursor;
    return event;
  }
  if (event.eventType === "media.finish.snapshot_replaced") {
    if (state.sequence !== 1 || state.normalEvents !== 0 || request.generation === null) invalid("media.finish replacement stream event is misplaced");
    const data = exactFields(event.data, ["operation"], "media.finish replacement stream data");
    validateFinishOperation(data.operation, request.operationId);
    if (data.operation.generation === request.generation) invalid("media.finish replacement stream did not change generation");
    state.generation = data.operation.generation;
    state.replacement = true;
    return event;
  }
  invalid("media.finish stream event type is unsupported");
}

function validateStreamTerminal(value, request, state) {
  const stream = exactFields(value, ["result", "eventCount"], "media.finish stream response");
  const result = exactFields(stream.result, ["generation", "next_cursor", "has_more", "delivered_events"], "media.finish stream terminal");
  responseOpaqueId(result.generation, "media.finish stream terminal.generation");
  if (typeof result.has_more !== "boolean" || result.delivered_events !== state.sequence || stream.eventCount !== state.sequence ||
      (state.sequence > 0 && state.generation === null) ||
      result.generation !== (state.generation ?? request.generation ?? result.generation)) invalid("media.finish stream terminal disagrees with delivered events");
  integer(result.next_cursor, "media.finish stream terminal.next_cursor", request.afterCursor, Number.MAX_SAFE_INTEGER, { response: true });
  if (result.next_cursor !== state.nextCursor || (state.replacement && result.has_more !== false)) invalid("media.finish stream terminal cursor or replacement truth differs");
  return stream;
}

export class MediaProcessClient {
  constructor(applicationClient, {
    requestTimeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
    effectTimeoutMs = DEFAULT_EFFECT_TIMEOUT_MS,
    streamTimeoutMs = DEFAULT_STREAM_TIMEOUT_MS
  } = {}) {
    if (!applicationClient || typeof applicationClient.invoke !== "function" || typeof applicationClient.stream !== "function") throw new TypeError("applicationClient must provide invoke() and stream()");
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = integer(requestTimeoutMs, "requestTimeoutMs", 1, MAX_TIMEOUT_MS);
    this._effectTimeoutMs = integer(effectTimeoutMs, "effectTimeoutMs", 1, MAX_TIMEOUT_MS);
    this._streamTimeoutMs = integer(streamTimeoutMs, "streamTimeoutMs", 1, MAX_TIMEOUT_MS);
  }

  async audioCapabilities({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions({ action: "capabilities" }, this._requestTimeoutMs, signal));
    return checked(result, validateAudioCapabilities, "media.audio capability response is invalid");
  }

  async readAudioPeaks(sourceArtifactId, { buckets = 1024, signal = null } = {}) {
    const source = inputArtifactId(sourceArtifactId, "sourceArtifactId");
    const selectedBuckets = integer(buckets, "buckets", MIN_AUDIO_PEAK_BUCKETS, MAX_AUDIO_PEAK_BUCKETS);
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions({ action: "peaks", source_artifact_id: source, buckets: selectedBuckets }, this._requestTimeoutMs, signal));
    return checked(result, (value) => validateWaveform(value, source, selectedBuckets), "media.audio peaks response is invalid");
  }

  async dryRunAudio({ sourceArtifactId, edits = [], outputFormat = "wav", signal = null } = {}) {
    const selected = audioRequest(sourceArtifactId, edits, outputFormat);
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions({ action: "dry_run", ...selected }, this._requestTimeoutMs, signal));
    return checked(result, (value) => {
      const outcome = exactFields(value, ["plan", "executes"], "media.audio dry-run result");
      if (outcome.executes !== false) invalid("media.audio dry run claims execution");
      validateAudioPlan(outcome.plan, selected);
      return outcome;
    }, "media.audio dry-run response is invalid");
  }

  async renderAudio({ sourceArtifactId, edits = [], outputFormat = "wav", operationId, idempotencyKey: key, signal = null } = {}) {
    const selected = audioRequest(sourceArtifactId, edits, outputFormat);
    const operation = inputOperationId(operationId);
    const body = { action: "render", operation_id: operation, idempotency_key: idempotencyKey(key), ...selected };
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions(body, this._effectTimeoutMs, signal));
    return checked(result, (value) => validateAudioRender(value, operation, selected), "media.audio render response is invalid");
  }

  async readAudioOperation(operationId, { signal = null } = {}) {
    const operation = inputOperationId(operationId);
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions({ action: "operation", operation_id: operation }, this._requestTimeoutMs, signal));
    return checked(result, (value) => validateAudioOperation(value, operation), "media.audio operation response is invalid");
  }

  async recoverAudio(operationId, { signal = null } = {}) {
    const operation = inputOperationId(operationId);
    const result = await this._applicationClient.invoke(AUDIO_PATH, requestOptions({ action: "recover", operation_id: operation }, this._effectTimeoutMs, signal));
    return checked(result, (value) => validateAudioRender(value, operation), "media.audio recovery response is invalid");
  }

  async finishCapabilities({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(FINISH_PATH, requestOptions({ action: "capabilities" }, this._requestTimeoutMs, signal));
    return checked(result, validateFinishCapabilities, "media.finish capability response is invalid");
  }

  async analyzeFinish(plan, { signal = null } = {}) {
    const selected = normalizeFinishedMediaPlan(plan);
    const result = await this._applicationClient.invoke(FINISH_PATH, requestOptions({ action: "analyze", plan: selected }, this._requestTimeoutMs, signal));
    return checked(result, (value) => validateFinishAnalysis(value, selected), "media.finish analysis response is invalid");
  }

  async submitFinish({ plan, operationId, idempotencyKey: key, signal = null } = {}) {
    const selectedPlan = normalizeFinishedMediaPlan(plan);
    const operation = inputOperationId(operationId);
    const selectedKey = idempotencyKey(key);
    const result = await this._applicationClient.invoke(FINISH_PATH, requestOptions({ action: "submit", plan: selectedPlan, operation_id: operation, idempotency_key: selectedKey }, this._effectTimeoutMs, signal));
    return checked(result, (value) => validateFinishOperationResult(value, operation, selectedKey), "media.finish submission response is invalid");
  }

  async readFinishStatus(operationId, { signal = null } = {}) {
    return this._finishOperationAction("status", operationId, this._requestTimeoutMs, signal, "status");
  }

  async recoverFinish(operationId, { signal = null } = {}) {
    return this._finishOperationAction("recover", operationId, this._effectTimeoutMs, signal, "recovery");
  }

  async cancelFinish(operationId, { signal = null } = {}) {
    return this._finishOperationAction("cancel", operationId, this._requestTimeoutMs, signal, "cancellation");
  }

  async readFinishEvents(operationId, options = {}) {
    const { signal = null, ...eventOptions } = options;
    const request = finishEventRequest(operationId, eventOptions);
    const body = { action: "events", operation_id: request.operationId, after_cursor: request.afterCursor, limit: request.limit };
    if (request.generation !== null) body.generation = request.generation;
    const result = await this._applicationClient.invoke(FINISH_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checked(result, (value) => {
      const outcome = exactFields(value, ["event_page"], "media.finish events result");
      validateFinishEventPage(outcome.event_page, request);
      return outcome;
    }, "media.finish events response is invalid");
  }

  async streamFinishEvents(operationId, {
    afterCursor = 0,
    limit = 1000,
    generation = null,
    signal = null,
    onEvent = () => {}
  } = {}) {
    const request = finishEventRequest(operationId, { afterCursor, limit, generation });
    optionalSignal(signal);
    if (typeof onEvent !== "function") throw new TypeError("onEvent must be a function");
    const body = { operation_id: request.operationId, after_cursor: request.afterCursor, limit: request.limit };
    if (request.generation !== null) body.generation = request.generation;
    const state = { sequence: 0, normalEvents: 0, generation: null, nextCursor: request.afterCursor, replacement: false };
    const result = await this._applicationClient.stream(FINISH_PATH, {
      method: "POST",
      body,
      timeoutMs: this._streamTimeoutMs,
      signal,
      maxResponseBytes: MAX_BROWSER_RESPONSE_BYTES,
      maxEventBytes: 2 * 1024 * 1024,
      maxEvents: request.limit,
      onEvent: (event) => onEvent(checked(event, (value) => validateStreamEvent(value, request, state), "media.finish stream event is invalid"))
    });
    return checked(result, (value) => validateStreamTerminal(value, request, state), "media.finish stream terminal is invalid");
  }

  async _finishOperationAction(action, operationId, timeoutMs, signal, label) {
    const operation = inputOperationId(operationId);
    const result = await this._applicationClient.invoke(FINISH_PATH, requestOptions({ action, operation_id: operation }, timeoutMs, signal));
    return checked(result, (value) => validateFinishOperationResult(value, operation), `media.finish ${label} response is invalid`);
  }
}

export const MEDIA_PROCESS_CLIENT_LIMITS = Object.freeze({
  maximumRequestBytes: MAX_REQUEST_BYTES,
  maximumFinishPlanBytes: MAX_FINISH_PLAN_BYTES,
  maximumAudioSourceBytes: MAX_AUDIO_SOURCE_BYTES,
  maximumAudioWorkingBytes: MAX_AUDIO_WORKING_BYTES,
  maximumAudioDurationSeconds: MAX_AUDIO_DURATION_SECONDS,
  maximumAudioEdits: MAX_AUDIO_EDITS,
  minimumAudioPeakBuckets: MIN_AUDIO_PEAK_BUCKETS,
  maximumAudioPeakBuckets: MAX_AUDIO_PEAK_BUCKETS,
  maximumFinishEvents: MAX_FINISH_EVENTS,
  maximumTimeoutMs: MAX_TIMEOUT_MS
});

export const MEDIA_AUDIO_EFFECTS = Object.freeze(Object.fromEntries(
  Object.entries(AUDIO_EFFECTS).map(([name, contract]) => [
    name,
    Object.freeze({
      params: Object.freeze(Object.fromEntries(
        Object.entries(contract.params).map(([field, bounds]) => [
          field,
          Object.freeze([...bounds])
        ])
      )),
      defaults: Object.freeze({ ...(contract.defaults ?? {}) }),
      range: contract.range === true
    })
  ])
));
