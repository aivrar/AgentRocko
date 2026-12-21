"use strict";
import { validateASRRequest } from "./asr-validation.js";

import { ASR_SIZES, isASRChoice, isASRReceiptChoice } from "./asr-choices.js";

const MANAGE_PATH = "/tts/actions";
const SYNTHESIS_PATH = "/tts/synthesis";
const TRANSCRIPTION_PATH = "/tts/transcription";

const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;
const DEFAULT_EFFECT_TIMEOUT_MS = 15 * 60 * 1000;
const DEFAULT_STREAM_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_BROWSER_JSON_BYTES = 8 * 1024 * 1024;
const MAX_STREAM_EVENT_BYTES = 1024 * 1024;
const MAX_SYNTHESIS_TEXT_CHARS = 100_000;
const MAX_CHUNK_TEXT_CHARS = 50_000;
const MAX_SYNTHESIS_CHUNKS = 500;
const MAX_REFERENCE_TEXT_CHARS = 4_000;
const MAX_REFERENCE_ARTIFACTS = 4;
const MAX_REFERENCE_ARTIFACT_BYTES = 50 * 1024 * 1024;
const MAX_REFERENCE_ARTIFACT_TOTAL_BYTES = 200 * 1024 * 1024;
const MAX_PROJECT_COMPONENT_CHARS = 64;
const MAX_PROJECT_COMPONENT_BYTES = 192;
const MAX_JOB_PAGE_ITEMS = 500;
const MAX_JOB_OFFSET = 1_000_000;
const MAX_CHUNK_INDEX = 100_000;
const MAX_STREAM_EVENTS = 10_000;
const MAX_JSON_DEPTH = 16;
const MAX_JSON_NODES = 100_000;
const MAX_JSON_ARRAY_ITEMS = 10_000;
const MAX_JSON_OBJECT_FIELDS = 512;
const MAX_JSON_STRING_BYTES = 1024 * 1024;

const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const ROUTE_SEGMENT = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const MEDIA_TYPE = /^[^\s\0/]+\/[^\s\0/]+$/u;
const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const WHISPER_SIZES = new Set(ASR_SIZES);
const TRANSCRIPTION_TASKS = new Set(["transcribe", "translate"]);
const JOB_STATUSES = new Set(["running", "completed", "failed", "cancelled"]);
const MODEL_LIFECYCLE_ACTIONS = new Set(["load", "scale", "unload"]);
const WINDOWS_RESERVED_COMPONENTS = new Set([
  "aux", "clock$", "con", "conin$", "conout$", "nul", "prn",
  ...Array.from({ length: 9 }, (_, index) => `com${index + 1}`),
  ...Array.from({ length: 9 }, (_, index) => `lpt${index + 1}`)
]);
const CONSENT_BASES = new Set([
  "authorized", "licensed", "public_domain", "self", "synthetic"
]);
const SYNTHESIS_ARTIFACT_ACTIONS = Object.freeze({
  output: ["output_import", "audio"],
  captions: ["srt_import", "captions"],
  timing: ["timing_import", "timing"]
});
const PRIVATE_RESPONSE_KEYS = new Set([
  "auth", "directory", "endpoint", "path", "poll_url", "port",
  "process_start_token", "_reference_job_dir", "_reference_job_id",
  "reference_artifacts", "reference_audio", "reference_audios", "save_path",
  "storage_name", "token", "url", "worker_url", "workers_url",
  "resource_worker_bindings"
]);

export class TTSClientError extends Error {
  constructor(message, { code = "tts.client_invalid_response", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "TTSClientError";
    this.code = code;
  }
}

function invalid(message) {
  throw new TTSClientError(message);
}

function object(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    invalid(`${name} must be an object`);
  }
  return value;
}

function exactFields(value, fields, name) {
  const selected = object(value, name);
  const actual = Object.keys(selected).sort();
  const expected = [...fields].sort();
  if (actual.length !== expected.length || actual.some((field, index) => field !== expected[index])) {
    invalid(`${name} fields differ from the contract`);
  }
  return selected;
}

function allowedFields(value, required, optional, name) {
  const selected = object(value, name);
  const allowed = new Set([...required, ...optional]);
  if (Object.keys(selected).some((field) => !allowed.has(field))) {
    invalid(`${name} fields differ from the contract`);
  }
  if (required.some((field) => !Object.hasOwn(selected, field))) {
    invalid(`${name} is missing a required field`);
  }
  return selected;
}

function utf8Bytes(value) {
  return new TextEncoder().encode(value).byteLength;
}

function codePointLength(value) {
  return Array.from(value).length;
}

function boundedInteger(value, name, minimum, maximum) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function boundedText(value, name, maximumBytes, { allowNull = false } = {}) {
  if (allowNull && value === null) return null;
  if (typeof value !== "string" || value.length === 0 || utf8Bytes(value) > maximumBytes) {
    throw new TypeError(`${name} must be bounded nonempty text`);
  }
  return value;
}

function routeSegment(value, name) {
  if (typeof value !== "string" || !ROUTE_SEGMENT.test(value) || utf8Bytes(value) > 128) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

export function isSpeechWorkerId(value) {
  return typeof value === "string" && /^[a-z][a-z0-9_]{0,31}-[0-9a-f]{32}$/.test(value);
}

function speechWorkerId(value) {
  if (!isSpeechWorkerId(value)) {
    throw new TypeError("workerId must be an exact current Speech worker handle");
  }
  return value;
}

function workerAction(value) {
  if (!["worker_unload", "worker_stop", "worker_restart"].includes(value)) throw new TypeError("Unsupported worker action");
  return value;
}

function responseRouteSegment(value, name) {
  if (typeof value !== "string" || !ROUTE_SEGMENT.test(value) || utf8Bytes(value) > 128) {
    invalid(`${name} is invalid`);
  }
  return value;
}

function operationId(value, name = "operationId") {
  return boundedText(value, name, 160);
}

function idempotencyKey(value) {
  const selected = boundedText(value, "idempotencyKey", 256);
  if (!Array.from(selected).every((character) => !/\p{C}/u.test(character))) {
    throw new TypeError("idempotencyKey must be control-free text");
  }
  return selected;
}

function artifactId(value, name = "artifactId") {
  if (typeof value !== "string" || !ARTIFACT_ID.test(value)) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function optionalSignal(value) {
  if (value === null) return null;
  if (
    !value || typeof value !== "object" || typeof value.aborted !== "boolean" ||
    typeof value.addEventListener !== "function" || typeof value.removeEventListener !== "function"
  ) throw new TypeError("signal must be an AbortSignal or null");
  return value;
}

function normalizeConsent(value) {
  if (
    value === null || typeof value !== "object" || Array.isArray(value) ||
    Object.keys(value).length !== 2 || value.confirmed !== true ||
    !CONSENT_BASES.has(value.basis)
  ) throw new TypeError("consent must exactly confirm a supported basis");
  return { confirmed: true, basis: value.basis };
}

function normalizeTranscriptionOptions(options = {}) {
  if (!options || typeof options !== "object" || Array.isArray(options) ||
      Object.keys(options).some((field) => ![
        "whisperSize", "wordTimestamps", "language", "task"
      ].includes(field))) {
    throw new TypeError("transcription options are invalid");
  }
  const {
    whisperSize = "base",
    wordTimestamps = false,
    language = null,
    task = "transcribe"
  } = options;
  if (!WHISPER_SIZES.has(whisperSize)) throw new TypeError("whisperSize is unsupported");
  if (typeof wordTimestamps !== "boolean") throw new TypeError("wordTimestamps must be boolean");
  if (!TRANSCRIPTION_TASKS.has(task)) throw new TypeError("task is unsupported");
  validateASRRequest(whisperSize, task, language);
  if (language !== null) boundedText(language, "language", 32);
  return {
    whisper_size: whisperSize,
    word_timestamps: wordTimestamps,
    ...(language === null ? {} : { language }),
    task
  };
}

function unsafeResponseKey(value) {
  const lowered = value.toLocaleLowerCase();
  return PRIVATE_RESPONSE_KEYS.has(lowered) || lowered.endsWith("_path") ||
    lowered.endsWith("_dir") || lowered.endsWith("_token");
}

function validateBoundedJson(value, name) {
  let nodes = 0;
  function visit(current, path, depth) {
    nodes += 1;
    if (nodes > MAX_JSON_NODES || depth > MAX_JSON_DEPTH) invalid(`${name} exceeds its JSON bound`);
    if (current === null || typeof current === "boolean") return;
    if (typeof current === "number") {
      if (!Number.isFinite(current)) invalid(`${path} must be finite JSON`);
      return;
    }
    if (typeof current === "string") {
      if (utf8Bytes(current) > MAX_JSON_STRING_BYTES) invalid(`${path} text exceeds its bound`);
      return;
    }
    if (Array.isArray(current)) {
      if (current.length > MAX_JSON_ARRAY_ITEMS) invalid(`${path} array exceeds its bound`);
      current.forEach((item, index) => visit(item, `${path}[${index}]`, depth + 1));
      return;
    }
    if (typeof current !== "object") invalid(`${path} is not finite JSON`);
    const fields = Object.keys(current);
    if (fields.length > MAX_JSON_OBJECT_FIELDS) invalid(`${path} object exceeds its bound`);
    for (const field of fields) {
      if (utf8Bytes(field) > 256 || unsafeResponseKey(field)) {
        invalid(`${path} contains a private or unbounded field`);
      }
      visit(current[field], `${path}.${field}`, depth + 1);
    }
  }
  visit(value, name, 0);
  return value;
}

function safeEnvelope(value, name, optionalFields = []) {
  const result = allowedFields(
    value,
    ["upstream", "private_fields_redacted"],
    optionalFields,
    name
  );
  object(result.upstream, `${name}.upstream`);
  if (!Number.isSafeInteger(result.private_fields_redacted) || result.private_fields_redacted < 0) {
    invalid(`${name}.private_fields_redacted is invalid`);
  }
  validateBoundedJson(result, name);
  return result;
}

function validateConsentReceipt(value, name) {
  const receipt = exactFields(value, ["confirmed", "basis", "policy", "sha256"], name);
  if (
    receipt.confirmed !== true || !CONSENT_BASES.has(receipt.basis) ||
    receipt.policy !== "agent-rocko.voice-consent/1" ||
    typeof receipt.sha256 !== "string" || !SHA256.test(receipt.sha256)
  ) invalid(`${name} is invalid`);
  return receipt;
}

function validateCatalogField(value, name) {
  const contract = object(value, name);
  if (!["array", "boolean", "integer", "number", "string"].includes(contract.type)) {
    invalid(`${name}.type is invalid`);
  }
  for (const field of ["minimum", "maximum", "exclusive_minimum"]) {
    if (Object.hasOwn(contract, field) && !Number.isFinite(contract[field])) {
      invalid(`${name}.${field} is invalid`);
    }
  }
  if (
    Object.hasOwn(contract, "minimum") && Object.hasOwn(contract, "maximum") &&
    contract.minimum > contract.maximum
  ) invalid(`${name} range is invalid`);
  for (const field of ["max_chars", "max_utf8_bytes", "min_items", "max_items"]) {
    if (Object.hasOwn(contract, field) && (!Number.isSafeInteger(contract[field]) || contract[field] < 0)) {
      invalid(`${name}.${field} is invalid`);
    }
  }
  for (const field of ["formats", "values"]) {
    if (Object.hasOwn(contract, field)) {
      if (!Array.isArray(contract[field]) || contract[field].length > 32 ||
          contract[field].some((item) => typeof item !== "string" || !item)) {
        invalid(`${name}.${field} is invalid`);
      }
    }
  }
  for (const field of ["label", "placeholder"]) {
    if (Object.hasOwn(contract, field) && (typeof contract[field] !== "string" || contract[field].length > 256)) {
      invalid(`${name}.${field} is invalid`);
    }
  }
  if (contract.value_labels !== undefined) {
    const labels = object(contract.value_labels, `${name}.value_labels`);
    if (Object.entries(labels).length > 32 || Object.entries(labels).some(([key, label]) =>
      !contract.values?.includes(key) || typeof label !== "string" || !label || label.length > 80)) {
      invalid(`${name}.value_labels is invalid`);
    }
  }
  return contract;
}

export function ttsFieldContract(catalog, model, field) {
  return { ...catalog.field_contracts[field], ...catalog.models[model]?.field_overrides?.[field] };
}

export function validateTTSCatalog(value) {
  const catalog = exactFields(value, [
    "catalog_id", "catalog_version", "schema_version", "authority",
    "field_contracts", "global_limits", "models", "auxiliaries",
    "dynamic_voices_included", "installation_state_included", "load_state_included",
    "readiness_included", "network_reachability_included", "starts_process",
    "loads_weights", "mutates_state", "requires_private_runtime", "catalog_sha256"
  ], "TTS catalog");
  validateBoundedJson(catalog, "TTS catalog");
  if (
    catalog.catalog_id !== "agent-rocko.tts-synthesis-contract-catalog" ||
    catalog.schema_version !== 1 || catalog.authority !== "agent_rocko.tts_static_planning" ||
    typeof catalog.catalog_version !== "string" || !catalog.catalog_version ||
    typeof catalog.catalog_sha256 !== "string" || !SHA256.test(catalog.catalog_sha256)
  ) invalid("TTS catalog identity is invalid");
  for (const field of [
    "dynamic_voices_included", "installation_state_included", "load_state_included",
    "readiness_included", "network_reachability_included", "starts_process",
    "loads_weights", "mutates_state", "requires_private_runtime"
  ]) {
    if (catalog[field] !== false) invalid(`TTS catalog ${field} must be false`);
  }
  const limits = exactFields(catalog.global_limits, [
    "max_f5_reference_text_chars", "max_reference_artifact_bytes",
    "max_reference_artifact_total_bytes", "max_vibevoice_reference_artifacts",
    "max_project_name_chars", "max_output_stem_chars",
    "max_project_component_utf8_bytes", "max_synthesis_chunks",
    "max_synthesis_text_chars"
  ], "TTS catalog global_limits");
  const expectedLimits = {
    max_f5_reference_text_chars: MAX_REFERENCE_TEXT_CHARS,
    max_reference_artifact_bytes: MAX_REFERENCE_ARTIFACT_BYTES,
    max_reference_artifact_total_bytes: MAX_REFERENCE_ARTIFACT_TOTAL_BYTES,
    max_vibevoice_reference_artifacts: MAX_REFERENCE_ARTIFACTS,
    max_project_name_chars: MAX_PROJECT_COMPONENT_CHARS,
    max_output_stem_chars: MAX_PROJECT_COMPONENT_CHARS,
    max_project_component_utf8_bytes: MAX_PROJECT_COMPONENT_BYTES,
    max_synthesis_chunks: MAX_SYNTHESIS_CHUNKS,
    max_synthesis_text_chars: MAX_SYNTHESIS_TEXT_CHARS
  };
  if (Object.entries(expectedLimits).some(([field, expected]) => limits[field] !== expected)) {
    invalid("TTS catalog global limits differ from the browser contract");
  }

  const fields = object(catalog.field_contracts, "TTS catalog field_contracts");
  const fieldNames = Object.keys(fields);
  if (fieldNames.length < 1 || fieldNames.length > 64 || !fieldNames.includes("text")) {
    invalid("TTS catalog field contracts are invalid");
  }
  fieldNames.forEach((field) => validateCatalogField(fields[field], `field_contracts.${field}`));

  const models = object(catalog.models, "TTS catalog models");
  const modelNames = Object.keys(models);
  if (modelNames.length < 1 || modelNames.length > 32) invalid("TTS catalog models are invalid");
  for (const modelName of modelNames) {
    responseRouteSegment(modelName, "catalog model");
    const model = object(models[modelName], `models.${modelName}`);
    if (model.display_name !== undefined && (typeof model.display_name !== "string" ||
        !model.display_name.trim() || model.display_name.length > 160)) {
      invalid(`models.${modelName}.display_name is invalid`);
    }
    if (model.supports_reference_voice !== undefined && typeof model.supports_reference_voice !== "boolean") {
      invalid(`models.${modelName}.supports_reference_voice is invalid`);
    }
    if (model.component_id !== `tts.${modelName}` || model.kind !== "synthesis_engine") {
      invalid(`models.${modelName} identity is invalid`);
    }
    if (!Array.isArray(model.accepted_fields) || model.accepted_fields.length < 1 ||
        model.accepted_fields.length > 64 || new Set(model.accepted_fields).size !== model.accepted_fields.length ||
        model.accepted_fields.some((field) => !Object.hasOwn(fields, field))) {
      invalid(`models.${modelName}.accepted_fields is invalid`);
    }
    if (!Array.isArray(model.required_fields) || !model.required_fields.includes("text") ||
        model.required_fields.some((field) => !model.accepted_fields.includes(field))) {
      invalid(`models.${modelName}.required_fields is invalid`);
    }
    if (model.field_overrides !== undefined) {
      const overrides = object(model.field_overrides, `models.${modelName}.field_overrides`);
      for (const [field, override] of Object.entries(overrides)) {
        if (!model.accepted_fields.includes(field) || !override || typeof override !== "object" ||
            Array.isArray(override) || Object.keys(override).some(key =>
              !["values", "value_labels", "label", "placeholder", "minimum", "maximum", "exclusive_minimum"].includes(key))) {
          invalid(`models.${modelName}.field_overrides is invalid`);
        }
        validateCatalogField(ttsFieldContract(catalog, modelName, field), `models.${modelName}.${field}`);
      }
    }
    if (!Number.isSafeInteger(model.text_chunk_limit) || model.text_chunk_limit < 1 ||
        model.text_chunk_limit > 10_000) invalid(`models.${modelName}.text_chunk_limit is invalid`);
    if (!Array.isArray(model.output_formats) || !model.output_formats.length ||
        model.output_formats.some((format) => !["wav", "mp3", "ogg", "flac", "m4a"].includes(format))) {
      invalid(`models.${modelName}.output_formats is invalid`);
    }
  }

  const auxiliaries = exactFields(catalog.auxiliaries, ["whisper"], "TTS catalog auxiliaries");
  const whisper = object(auxiliaries.whisper, "TTS catalog whisper");
  if (
    whisper.component_id !== "tts.whisper" || whisper.kind !== "transcription_auxiliary" ||
    whisper.default_size !== "base" || !Array.isArray(whisper.sizes) ||
    !whisper.sizes.length || whisper.sizes.length > 32 || new Set(whisper.sizes).size !== whisper.sizes.length ||
    whisper.sizes.some((size) => !WHISPER_SIZES.has(size))
  ) invalid("TTS catalog Whisper contract is invalid");
  return catalog;
}

function catalogValue(value) {
  const selected = value?.upstream ?? value;
  return validateTTSCatalog(selected);
}

function normalizePortableComponent(value, name, contract) {
  if (typeof value !== "string" || value.length === 0 || value !== value.trim()) {
    throw new TypeError(`${name} must be one nonempty portable component`);
  }
  const maximumChars = contract.max_chars ?? MAX_PROJECT_COMPONENT_CHARS;
  const maximumBytes = contract.max_utf8_bytes ?? MAX_PROJECT_COMPONENT_BYTES;
  if (
    codePointLength(value) > maximumChars || utf8Bytes(value) > maximumBytes ||
    value === "." || value === ".." || value.startsWith(".") ||
    value.startsWith("/") || value.startsWith("\\") || value.startsWith("~") ||
    /^[A-Za-z]:/.test(value) || /[\\/:<>"|?*]/u.test(value) ||
    /\$(?:[A-Za-z_]|\{)|%[^%\r\n]+%/u.test(value) ||
    Array.from(value).some((character) => /\p{C}/u.test(character)) ||
    value.endsWith(".") || value.endsWith(" ")
  ) throw new TypeError(`${name} must be one safe portable component`);
  if (WINDOWS_RESERVED_COMPONENTS.has(value.split(".", 1)[0].trimEnd().toLocaleLowerCase())) {
    throw new TypeError(`${name} is a reserved Windows component`);
  }
  return value;
}

function normalizeVoice(value, model) {
  if (value === null) return null;
  if (typeof value !== "string") throw new TypeError("request.voice must be a string");
  const voice = value.trim();
  if (!voice) return "";
  if (model === "bark" && /^v2\/(?:de|en|es|fr|hi|it|ja|ko|pl|pt|ru|tr|zh)_speaker_[0-9]$/.test(voice)) {
    return voice;
  }
  if (
    voice.includes("\0") || voice === "." || voice === ".." ||
    voice.startsWith("/") || voice.startsWith("\\") || voice.startsWith("~") ||
    /^[A-Za-z]:/.test(voice) || voice.includes("/") || voice.includes("\\") ||
    voice.toLocaleLowerCase().startsWith("file:") || voice.startsWith("$") ||
    voice.startsWith("%") || /\$(?:[A-Za-z_]|\{)|%[^%\r\n]+%/u.test(voice)
  ) throw new TypeError("request.voice must be a public identifier or description");
  return voice;
}

function normalizeContractField(value, field, contract, model) {
  if (value === null) return null;
  if (contract.type === "boolean") {
    if (typeof value !== "boolean") throw new TypeError(`request.${field} must be boolean`);
    return value;
  }
  if (contract.type === "integer") {
    if (!Number.isSafeInteger(value)) throw new TypeError(`request.${field} must be an integer`);
  } else if (contract.type === "number") {
    if (typeof value !== "number" || !Number.isFinite(value)) {
      throw new TypeError(`request.${field} must be finite`);
    }
  } else if (contract.type === "string") {
    if (typeof value !== "string") throw new TypeError(`request.${field} must be a string`);
    if (contract.non_empty === true && !value.trim()) {
      throw new TypeError(`request.${field} must be nonempty`);
    }
    if (codePointLength(value) > (contract.max_chars ?? MAX_SYNTHESIS_TEXT_CHARS) ||
        utf8Bytes(value) > MAX_JSON_STRING_BYTES) {
      throw new RangeError(`request.${field} exceeds its text bound`);
    }
    if (field === "reference_text" && codePointLength(value) > MAX_REFERENCE_TEXT_CHARS) {
      throw new RangeError("request.reference_text exceeds its text bound");
    }
    if (contract.max_utf8_bytes !== undefined && utf8Bytes(value) > contract.max_utf8_bytes) {
      throw new RangeError(`request.${field} exceeds its UTF-8 bound`);
    }
    if (field === "voice") {
      const voice = normalizeVoice(value, model);
      if (voice && Array.isArray(contract.values) && !contract.values.some(item => item.toLocaleLowerCase() === voice.toLocaleLowerCase())) {
        throw new TypeError("request.voice must be a supported built-in voice name");
      }
      return voice;
    }
    if (field === "worker_id") {
      const id = speechWorkerId(value);
      if (!id.startsWith(model + "-")) throw new TypeError("workerId belongs to a different Speech model");
      return id;
    }
    if (["project_name", "output_stem"].includes(field)) {
      return normalizePortableComponent(value, `request.${field}`, contract);
    }
    if (Array.isArray(contract.formats) && !contract.formats.includes(value.trim().toLocaleLowerCase())) {
      throw new TypeError(`request.${field} is unsupported`);
    }
    if (Array.isArray(contract.values) && !contract.values.includes(value.trim().toLocaleLowerCase())) {
      throw new TypeError(`request.${field} is unsupported`);
    }
    return value;
  } else if (contract.type === "array") {
    if (!Array.isArray(value) || value.length < (contract.min_items ?? 0) ||
        value.length > (contract.max_items ?? MAX_REFERENCE_ARTIFACTS)) {
      throw new RangeError(`request.${field} exceeds its array bound`);
    }
    return value.map((item, index) => artifactId(item, `request.${field}[${index}]`));
  } else {
    throw new TypeError(`request.${field} has an unsupported catalog type`);
  }
  if (contract.minimum !== undefined && value < contract.minimum) {
    throw new RangeError(`request.${field} is below its minimum`);
  }
  if (contract.exclusive_minimum !== undefined && value <= contract.exclusive_minimum) {
    throw new RangeError(`request.${field} must exceed ${contract.exclusive_minimum}`);
  }
  if (contract.maximum !== undefined && value > contract.maximum) {
    throw new RangeError(`request.${field} exceeds its maximum`);
  }
  return value;
}

function normalizeSynthesisRequest(value, model, catalog) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new TypeError("request must be an object");
  }
  const selectedCatalog = catalogValue(catalog);
  const modelContract = selectedCatalog.models[model];
  if (!modelContract) throw new TypeError("model is absent from the supplied TTS catalog");
  const accepted = new Set(modelContract.accepted_fields);
  const result = {};
  for (const [field, item] of Object.entries(value)) {
    if (!accepted.has(field)) throw new TypeError(`request.${field} is unsupported`);
    result[field] = normalizeContractField(
      item,
      field,
      ttsFieldContract(selectedCatalog, model, field),
      model
    );
  }
  for (const field of modelContract.required_fields) {
    if (!Object.hasOwn(result, field) || result[field] === null || result[field] === "") {
      throw new TypeError(`request.${field} is required for ${model}`);
    }
  }
  if (typeof result.text !== "string" || !result.text.trim()) {
    throw new TypeError("request.text must be nonempty");
  }
  if (codePointLength(result.text) > MAX_SYNTHESIS_TEXT_CHARS) {
    throw new RangeError("request.text exceeds the synthesis limit");
  }
  if (result.output_stem !== undefined && result.output_stem !== null &&
      (result.project_name === undefined || result.project_name === null)) {
    throw new TypeError("request.output_stem requires request.project_name");
  }
  const references = result.reference_artifact_ids;
  if (model === "vibevoice" && Boolean(result.voice) === Boolean(references?.length)) {
    throw new TypeError("vibevoice requires exactly one voice source");
  }
  return result;
}

function validateReadResult(value, action, {
  expectedIdentity = null,
  limit = null,
  offset = null
} = {}) {
  const result = safeEnvelope(value, `TTS ${action} result`);
  const upstream = result.upstream;
  if (action === "voices") {
    if (!Array.isArray(upstream.voices) || upstream.voices.length > MAX_JSON_ARRAY_ITEMS) {
      invalid("TTS voices result is invalid");
    }
  } else if (action === "model_voices") {
    if (!Array.isArray(upstream.voices) || upstream.voices.length > MAX_JSON_ARRAY_ITEMS) {
      invalid("TTS model voices result is invalid");
    }
  } else if (action === "projects") {
    if (!Array.isArray(upstream.projects) || upstream.projects.length > MAX_JSON_ARRAY_ITEMS) {
      invalid("TTS projects result is invalid");
    }
    const names = upstream.projects.map((item, index) => {
      object(item, `TTS projects[${index}]`);
      return responseRouteSegment(item.name, `TTS projects[${index}].name`);
    });
    if (new Set(names).size !== names.length) invalid("TTS project names are duplicated");
  } else if (action === "project") {
    if (upstream.name !== expectedIdentity) invalid("TTS project result changed identity");
  } else if (action === "jobs") {
    if (!Array.isArray(upstream.jobs) || upstream.jobs.length > limit ||
        !Number.isSafeInteger(upstream.total) || upstream.total < upstream.jobs.length ||
        upstream.limit !== limit || upstream.offset !== offset) {
      invalid("TTS jobs result is invalid");
    }
  } else if (["job", "job_manifest", "job_verification", "job_output_info"].includes(action)) {
    if (upstream.job_id !== expectedIdentity) invalid("TTS job result changed identity");
  } else if (action === "voice_info") {
    if (upstream.filename !== expectedIdentity) invalid("TTS voice result changed identity");
  }
  return result;
}

function partPlacement(value, allowEmpty = false) {
  if (value === null || value === undefined) return null;
  const parts = object(value, "Model part placement");
  const entries = Object.entries(parts);
  if (entries.length > 32 || (!allowEmpty && !entries.length) || entries.some(([name, device]) =>
    !/^[a-z][a-z0-9_]{0,63}$/.test(name) || typeof device !== "string" || !/^(cpu|cuda:[0-9]+)$/.test(device))) {
    invalid("Choose a valid device for every model part");
  }
  return Object.fromEntries(entries.sort(([a], [b]) => a.localeCompare(b)));
}

function validateModelLifecyclePlan(value, expected) {
  const result = allowedFields(value, ["status", "plan", "starts_process"], ["capacity_preflight"], "TTS model lifecycle plan");
  const plan = allowedFields(result.plan, [
    "action", "model", "device", "loads_weights", "changes_worker_count", "stops_workers"
  ], ["precision", "placement"], "TTS model lifecycle plan.plan");
  if (
    result.status !== "planned" || result.starts_process !== false ||
    plan.action !== expected.action || plan.model !== expected.model ||
    plan.device !== expected.device || plan.loads_weights !== (expected.action === "load") ||
    (plan.precision ?? "auto") !== expected.precision ||
    JSON.stringify(partPlacement(plan.placement)) !== JSON.stringify(expected.placement) ||
    plan.changes_worker_count !== (expected.action === "scale") ||
    plan.stops_workers !== (expected.action === "unload")
  ) invalid("TTS model lifecycle plan identity or effect truth is invalid");
  if (Object.hasOwn(result, "capacity_preflight")) {
    if (expected.action !== "load") invalid("TTS capacity preflight is only valid for model loads");
    const capacity = allowedFields(result.capacity_preflight,
      ["status", "device", "free_mb", "required_mb", "estimate_mb", "reason"],
      ["placement"],
      "TTS capacity preflight");
    if (capacity.placement !== undefined) partPlacement(capacity.placement, capacity.status !== "ready");
    if (!["ready", "blocked", "unknown", "unavailable"].includes(capacity.status) ||
        (capacity.device !== null && (typeof capacity.device !== "string" || capacity.device.length > 128)) ||
        typeof capacity.reason !== "string" || capacity.reason.length > 1024 ||
        ["free_mb", "required_mb", "estimate_mb"].some((key) =>
          capacity[key] !== null && (!Number.isSafeInteger(capacity[key]) || capacity[key] < 0))) {
      invalid("TTS capacity preflight is invalid");
    }
  }
  return result;
}

function modelLifecycleBody({
  action,
  model,
  device = null,
  precision = null,
  placement = null,
  count = 1,
  wait = false,
  waitTimeoutSeconds = 55,
  confirmation = null
}, dryRun) {
  if (!MODEL_LIFECYCLE_ACTIONS.has(action)) throw new TypeError("model lifecycle action is unsupported");
  const selectedModel = routeSegment(model, "model");
  const selectedDevice = device === null || device === "" ? null : boundedText(device, "device", 128);
  if (typeof dryRun !== "boolean") throw new TypeError("dryRun must be boolean");
  const body = { action, model: selectedModel, dry_run: dryRun };
  const selectedPlacement = partPlacement(placement);
  if (selectedPlacement !== null && action !== "load") throw new TypeError("Part placement is only available for a model load");
  if (action === "load") {
    if (selectedPlacement !== null) body.placement = selectedPlacement;
    if (precision !== null) {
      if (!["auto", "fp16", "bf16", "fp32"].includes(precision)) throw new TypeError("Unsupported speech precision");
      body.precision = precision;
    }
    if (typeof wait !== "boolean") throw new TypeError("wait must be boolean");
    if (typeof waitTimeoutSeconds !== "number" || !Number.isFinite(waitTimeoutSeconds) || waitTimeoutSeconds < 1 || waitTimeoutSeconds > 900) {
      throw new RangeError("waitTimeoutSeconds must be within [1, 900]");
    }
    body.wait = wait;
    body.wait_timeout_seconds = waitTimeoutSeconds;
    if (selectedDevice !== null) body.device = selectedDevice;
  } else if (action === "scale") {
    body.count = boundedInteger(count, "count", 0, 16);
    if (selectedDevice !== null) body.device = selectedDevice;
  } else {
    if (confirmation !== `unload:${selectedModel}`) throw new TypeError("model unload confirmation is invalid");
    body.confirmation = confirmation;
  }
  return { body, expected: { action, model: selectedModel, device: body.device ?? null,
    precision: body.precision ?? "auto", placement: selectedPlacement } };
}

function validateDryRun(value, model, request, consent) {
  const optional = Object.hasOwn(value ?? {}, "consent_receipt") ? ["consent_receipt"] : [];
  const result = safeEnvelope(value, "TTS dry-run result", optional);
  const plan = result.upstream;
  if (
    plan.planning_authority !== "agent_rocko.tts_static_planning" || plan.model !== model ||
    !Number.isSafeInteger(plan.text_chars) || plan.text_chars !== codePointLength(request.text.trim()) ||
    !Number.isSafeInteger(plan.chunk_count) || !Array.isArray(plan.chunks) ||
    plan.chunk_count !== plan.chunks.length || plan.chunks.length > MAX_JSON_ARRAY_ITEMS ||
    plan.starts_process !== false || plan.loads_weights !== false ||
    plan.requires_private_runtime !== false
  ) invalid("TTS dry-run result is invalid");
  if (Object.hasOwn(result, "consent_receipt") !== (consent !== null)) {
    invalid("TTS dry-run consent receipt disagrees with the request");
  }
  if (consent !== null) {
    const receipt = validateConsentReceipt(result.consent_receipt, "TTS dry-run consent receipt");
    if (receipt.basis !== consent.basis) invalid("TTS dry-run consent basis changed");
  }
  return result;
}

function validateSubmit(value, model, request, consent) {
  const result = safeEnvelope(value, "TTS submit result", [
    "project_assignment", "resource", "reference_artifact_ids",
    "reference_artifact_count", "reference_artifact_order_sha256", "consent_receipt"
  ]);
  responseRouteSegment(result.upstream.job_id, "TTS submit job_id");
  if (result.upstream.model !== model || typeof result.upstream.status !== "string") {
    invalid("TTS submit result changed model or status identity");
  }
  const references = request.reference_artifact_ids ?? null;
  const hasReferences = Array.isArray(references) && references.length > 0;
  for (const field of [
    "reference_artifact_ids", "reference_artifact_count",
    "reference_artifact_order_sha256", "consent_receipt"
  ]) {
    if (Object.hasOwn(result, field) !== hasReferences) {
      invalid("TTS submit reference result disagrees with the request");
    }
  }
  if (hasReferences) {
    if (result.reference_artifact_count !== references.length ||
        result.reference_artifact_ids.length !== references.length ||
        result.reference_artifact_ids.some((item, index) => item !== references[index]) ||
        typeof result.reference_artifact_order_sha256 !== "string" ||
        !SHA256.test(result.reference_artifact_order_sha256)) {
      invalid("TTS submit reference identity changed");
    }
    const receipt = validateConsentReceipt(result.consent_receipt, "TTS submit consent receipt");
    if (receipt.basis !== consent?.basis) invalid("TTS submit consent basis changed");
  }
  const projectName = request.project_name ?? null;
  if (Object.hasOwn(result, "project_assignment") !== (projectName !== null)) {
    invalid("TTS submit project assignment disagrees with the request");
  }
  if (projectName !== null) {
    const assignment = exactFields(result.project_assignment, [
      "project_name", "output_stem", "storage_role"
    ], "TTS submit project assignment");
    if (assignment.project_name !== projectName ||
        assignment.output_stem !== (request.output_stem ?? model) ||
        assignment.storage_role !== "private_compatibility_grouping") {
      invalid("TTS submit project assignment changed");
    }
  }
  return result;
}

function validateOperationResult(value, operation, name, optional = []) {
  const result = safeEnvelope(value, name, ["operation_id", "resource", ...optional]);
  if (result.operation_id !== operation) invalid(`${name} changed operation identity`);
  return result;
}

function validateCommandResult(value, operation, command, name) {
  const result = validateOperationResult(value, operation, name, ["command_operation_id"]);
  if (result.command_operation_id !== command) invalid(`${name} changed command identity`);
  return result;
}

function validatePublicArtifact(value, operation, expectedParent = null) {
  const manifest = exactFields(value, [
    "schema_version", "artifact_id", "sha256", "size_bytes", "media_type",
    "created_at_ns", "producer", "operation_id", "job_id", "parent_artifact_ids",
    "provenance", "metadata"
  ], "TTS artifact");
  if (
    manifest.schema_version !== 1 || !ARTIFACT_ID.test(manifest.artifact_id) ||
    manifest.artifact_id !== `sha256:${manifest.sha256}` || !SHA256.test(manifest.sha256) ||
    !Number.isSafeInteger(manifest.size_bytes) || manifest.size_bytes < 1 ||
    typeof manifest.media_type !== "string" || !MEDIA_TYPE.test(manifest.media_type) ||
    !Number.isFinite(manifest.created_at_ns) || !Number.isInteger(manifest.created_at_ns) ||
    manifest.created_at_ns < 1 || typeof manifest.producer !== "string" ||
    !OPAQUE_ID.test(manifest.producer) ||
    (manifest.operation_id !== null && (typeof manifest.operation_id !== "string" || !OPAQUE_ID.test(manifest.operation_id))) ||
    (manifest.job_id !== null && (typeof manifest.job_id !== "string" || !OPAQUE_ID.test(manifest.job_id))) ||
    !Array.isArray(manifest.parent_artifact_ids) || manifest.parent_artifact_ids.length > 256 ||
    manifest.parent_artifact_ids.some((parent) => !ARTIFACT_ID.test(parent) || parent === manifest.artifact_id) ||
    new Set(manifest.parent_artifact_ids).size !== manifest.parent_artifact_ids.length ||
    (expectedParent !== null && !manifest.parent_artifact_ids.includes(expectedParent))
  ) invalid("TTS artifact manifest is invalid");
  validateBoundedJson(manifest.provenance, "TTS artifact provenance");
  validateBoundedJson(manifest.metadata, "TTS artifact metadata");
  return manifest;
}

function validateArtifactImport(value, operation, kind) {
  const result = allowedFields(value, [
    "operation_id", "artifact_kind", "artifact", "technical_validation", "perceptual_review"
  ], ["source_resource_released", "reference_pins_released", "private_retention"], "TTS artifact import");
  validateBoundedJson(result, "TTS artifact import");
  if (result.operation_id !== operation || result.artifact_kind !== kind) {
    invalid("TTS artifact import changed its identity");
  }
  validatePublicArtifact(result.artifact, operation);
  if (Object.hasOwn(result, "private_retention")) {
    const retention = object(result.private_retention, "TTS private retention");
    if (Object.hasOwn(retention, "upstream")) {
      const observed = safeEnvelope(retention, "TTS private retention").upstream;
      exactFields(observed, ["acknowledged", "retention_hours"], "TTS retention acknowledgment");
      if (observed.acknowledged !== true || !Number.isFinite(observed.retention_hours) || observed.retention_hours < 0) {
        invalid("TTS retention acknowledgment is invalid");
      }
    } else {
      exactFields(retention, ["acknowledged", "message"], "TTS pending retention");
      if (retention.acknowledged !== false || typeof retention.message !== "string" || !retention.message || utf8Bytes(retention.message) > 1024) {
        invalid("TTS pending retention is invalid");
      }
    }
  }
  const technical = exactFields(result.technical_validation, [
    "valid", "media_signature", "size_bytes", "sha256", "deduplicated"
  ], "TTS artifact technical validation");
  if (
    technical.valid !== true || technical.media_signature !== "passed" ||
    technical.size_bytes !== result.artifact.size_bytes ||
    technical.sha256 !== result.artifact.sha256 || typeof technical.deduplicated !== "boolean"
  ) invalid("TTS artifact technical validation is invalid");
  if (result.perceptual_review?.status !== "not_run") {
    invalid("TTS artifact perceptual-review state is invalid");
  }
  return result;
}

function validateTranscriptionResult(value, operation, sourceArtifactId) {
  const result = allowedFields(value, [
    "transcript_artifact", "transcription", "private_fields_redacted", "technical_validation"
  ], ["retained_result", "recovery_operation_id"], "TTS transcription result");
  if (result.recovery_operation_id !== undefined) operationId(result.recovery_operation_id);
  validateBoundedJson(result, "TTS transcription result");
  if (Object.hasOwn(result, "retained_result")) {
    const retained = exactFields(result.retained_result, [
      "protocol_version", "sha256", "size_bytes", "recovered_after_response_loss"
    ], "TTS retained transcription");
    if (retained.protocol_version !== 1 || typeof retained.sha256 !== "string" ||
        !SHA256.test(retained.sha256) || !Number.isSafeInteger(retained.size_bytes) ||
        retained.size_bytes < 1 || retained.size_bytes > 2 * 1024 * 1024 ||
        typeof retained.recovered_after_response_loss !== "boolean") {
      invalid("TTS retained transcription is invalid");
    }
  }
  validatePublicArtifact(result.transcript_artifact, operation, sourceArtifactId);
  object(result.transcription, "TTS transcription");
  if (!Number.isSafeInteger(result.private_fields_redacted) || result.private_fields_redacted < 0 ||
      result.technical_validation?.valid !== true ||
      result.technical_validation?.json_persisted !== true) {
    invalid("TTS transcription result is invalid");
  }
  return result;
}

function validateStreamEvent(value, operation, afterCursor) {
  const event = exactFields(value, ["sequence", "eventType", "data"], "TTS stream event");
  if (!Number.isSafeInteger(event.sequence) || event.sequence < 1 ||
      event.eventType !== "tts.synthesis.snapshot") invalid("TTS stream event identity is invalid");
  const data = exactFields(event.data, [
    "operation_id", "cursor", "job", "private_fields_redacted", "resource"
  ], "TTS stream event data");
  if (
    data.operation_id !== operation || !Number.isSafeInteger(data.cursor) ||
    data.cursor <= afterCursor || !Number.isSafeInteger(data.private_fields_redacted) ||
    data.private_fields_redacted < 0
  ) invalid("TTS stream event data is invalid");
  object(data.job, "TTS stream job");
  validateBoundedJson(data, "TTS stream event data");
  return event;
}

function validateStreamTerminal(value, operation, afterCursor, maximumEvents) {
  const stream = exactFields(value, ["result", "eventCount"], "TTS stream response");
  if (!Number.isSafeInteger(stream.eventCount) || stream.eventCount < 0 ||
      stream.eventCount > maximumEvents) invalid("TTS stream event count is invalid");
  const result = exactFields(stream.result, [
    "operation_id", "next_cursor", "delivered_events", "terminal", "resource"
  ], "TTS stream terminal");
  if (
    result.operation_id !== operation || !Number.isSafeInteger(result.next_cursor) ||
    result.next_cursor < afterCursor || !Number.isSafeInteger(result.delivered_events) ||
    result.delivered_events < 0 || result.delivered_events > maximumEvents ||
    result.delivered_events !== stream.eventCount || typeof result.terminal !== "boolean"
  ) invalid("TTS stream terminal is invalid");
  validateBoundedJson(result, "TTS stream terminal");
  return stream;
}

export class TTSClient {
  constructor(applicationClient, {
    requestTimeoutMs = DEFAULT_REQUEST_TIMEOUT_MS,
    effectTimeoutMs = DEFAULT_EFFECT_TIMEOUT_MS,
    streamTimeoutMs = DEFAULT_STREAM_TIMEOUT_MS
  } = {}) {
    if (!applicationClient || typeof applicationClient.invoke !== "function" ||
        typeof applicationClient.stream !== "function") {
      throw new TypeError("applicationClient must provide invoke() and stream()");
    }
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = boundedInteger(requestTimeoutMs, "requestTimeoutMs", 1, MAX_TIMEOUT_MS);
    this._effectTimeoutMs = boundedInteger(effectTimeoutMs, "effectTimeoutMs", 1, MAX_TIMEOUT_MS);
    this._streamTimeoutMs = boundedInteger(streamTimeoutMs, "streamTimeoutMs", 1, MAX_TIMEOUT_MS);
  }

  readCatalog({ signal = null } = {}) {
    return this._post(MANAGE_PATH, { action: "catalog" }, signal).then((value) => {
      const result = safeEnvelope(value, "TTS catalog result", ["runtime_control", "precision_options", "placement_options"]);
      validateTTSCatalog(result.upstream);
      if (result.placement_options !== undefined) {
        const options = object(result.placement_options, "Model part options");
        if (Object.keys(options).length > Object.keys(result.upstream.models).length + 1) invalid("Too many model part options");
        for (const [model, raw] of Object.entries(options)) {
          if (!Object.hasOwn(result.upstream.models, model) && model !== "whisper") invalid("Unknown model part options");
          const entry = exactFields(raw, ["requires_gpu", "primary_part", "parts"], "Model part options");
          const parts = object(entry.parts, "Model parts");
          if (typeof entry.requires_gpu !== "boolean" || !Object.hasOwn(parts, entry.primary_part) ||
              !Object.keys(parts).length || Object.keys(parts).length > 32) invalid("Invalid model parts");
          for (const [name, spec] of Object.entries(parts)) {
            exactFields(spec, ["vram_gb", "cpu_ok"], "Model part");
            if (!/^[a-z][a-z0-9_]{0,63}$/.test(name) || typeof spec.cpu_ok !== "boolean" ||
                typeof spec.vram_gb !== "number" || !Number.isFinite(spec.vram_gb) || spec.vram_gb < 0) invalid("Invalid model part estimate");
          }
        }
      }
      if (result.precision_options !== undefined) {
        const choices = object(result.precision_options, 'Speech precision options');
        if (Object.keys(choices).length > Object.keys(result.upstream.models).length + 1 || Object.entries(choices).some(([model, options]) =>
          (!Object.hasOwn(result.upstream.models, model) && model !== 'whisper') || !Array.isArray(options) ||
          !options.includes('auto') || options.length > 4 || new Set(options).size !== options.length ||
          options.some(value => !['auto','fp16','bf16','fp32'].includes(value)))) invalid('Speech precision options are invalid');
      }
      if (result.runtime_control !== undefined) {
        const control = exactFields(result.runtime_control,
          ["managed_start_on_load", "state"], "TTS catalog runtime_control");
        if (typeof control.managed_start_on_load !== "boolean" ||
            !["stopped", "running", "unknown"].includes(control.state)) {
          invalid("TTS catalog runtime_control is invalid");
        }
      }
      return result;
    });
  }

  connectGateway({ operationId: operation, idempotencyKey: key, signal = null } = {}) {
    return this._manageEffect({
      action: "connect",
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key)
    }, "TTS gateway connection", signal).then((value) => {
      const result = exactFields(value.upstream, ["status", "loads_weights"], "TTS gateway connection.upstream");
      if (result.status !== "ready" || result.loads_weights !== false) invalid("TTS gateway connection is invalid");
      return value;
    });
  }

  stopGateway({ operationId: operation, idempotencyKey: key, force = false, confirmation = null, signal = null } = {}) {
    const body = { action: "stop", operation_id: operationId(operation), idempotency_key: idempotencyKey(key) };
    if (force === true) Object.assign(body, { force: true, confirmation });
    return this._manageEffect(body, "TTS gateway stop", signal).then((value) => {
      const fields = force === true
        ? ["status", "was_running", "forced", "workers_ended", "jobs_cut", "note"] : ["status", "was_running"];
      const result = exactFields(value.upstream, fields, "TTS gateway stop.upstream");
      if (result.status !== "stopped" || typeof result.was_running !== "boolean") invalid("TTS gateway stop is invalid");
      if (force === true && (result.forced !== true || typeof result.note !== "string")) invalid("TTS gateway forced stop is invalid");
      return value;
    });
  }

  readVoices({ signal = null } = {}) {
    return this._post(MANAGE_PATH, { action: "voices" }, signal)
      .then((value) => validateReadResult(value, "voices"));
  }

  readVoice(filename, { signal = null } = {}) {
    const selected = routeSegment(filename, "filename");
    return this._post(MANAGE_PATH, { action: "voice_info", filename: selected }, signal)
      .then((value) => validateReadResult(value, "voice_info", { expectedIdentity: selected }));
  }

  readModelVoices(model, { signal = null } = {}) {
    const selected = routeSegment(model, "model");
    return this._post(MANAGE_PATH, { action: "model_voices", model: selected }, signal)
      .then((value) => validateReadResult(value, "model_voices"));
  }

  readModelCapabilities(model, { signal = null } = {}) {
    const selected = routeSegment(model, "model");
    return this._post(MANAGE_PATH, { action: "model_capabilities", model: selected }, signal)
      .then((value) => validateReadResult(value, "model_capabilities"));
  }

  readDevices({ signal = null } = {}) {
    return this._post(MANAGE_PATH, { action: "devices" }, signal)
      .then((value) => validateReadResult(value, "devices"));
  }

  readModelStatus({ signal = null } = {}) {
    return this._post(MANAGE_PATH, { action: "status" }, signal)
      .then((value) => validateReadResult(value, "status"));
  }

  readWorkers({ signal = null } = {}) {
    return this._post(MANAGE_PATH, { action: "workers" }, signal)
      .then((value) => validateReadResult(value, "workers"));
  }

  readSpeechLogs({ workerId = null, lines = 200, signal = null } = {}) {
    const body = { action: workerId === null ? "gateway_logs" : "worker_logs",
      lines: boundedInteger(lines, "lines", 1, 500),
      ...(workerId === null ? {} : { worker_id: speechWorkerId(workerId) }) };
    return this._post(MANAGE_PATH, body, signal).then(value => {
      const result = safeEnvelope(value, "Speech diagnostic tail");
      if (!Array.isArray(result.upstream.lines) || result.upstream.lines.length > lines ||
          result.upstream.lines.some(line => typeof line !== "string") ||
          (workerId !== null && result.upstream.worker_id !== workerId)) invalid("Speech log identity or lines are invalid");
      return result;
    });
  }

  planWorkerLifecycle({ action, workerId, signal = null } = {}) {
    const body = { action: workerAction(action), worker_id: speechWorkerId(workerId), dry_run: true };
    return this._post(MANAGE_PATH, body, signal).then(value => {
      if (value?.status !== "planned" || value.starts_process !== false ||
          value.plan?.worker_id !== workerId || value.plan.action !== action ||
          typeof value.plan.allowed !== "boolean") invalid("Worker review does not match the requested action");
      validateBoundedJson(value, "Speech worker review");
      return value;
    });
  }

  planWorkersLifecycle({ action, workerIds, signal = null } = {}) {
    workerAction(action);
    if (!Array.isArray(workerIds) || !workerIds.length || workerIds.length > 64 ||
        new Set(workerIds).size !== workerIds.length) throw new TypeError("Select 1 to 64 unique workers");
    const ids = workerIds.map(speechWorkerId);
    return this._post(MANAGE_PATH, { action: "worker_review", worker_action: action, worker_ids: ids }, signal)
      .then(value => {
        if (value?.status !== "planned" || value.starts_process !== false || value.action !== action ||
            !Array.isArray(value.plans) || value.plans.length !== ids.length ||
            value.plans.some((row, index) => row.worker_id !== ids[index] || typeof row.allowed !== "boolean") ||
            value.allowed !== value.plans.every(row => row.allowed)) invalid("Worker batch review differs from the selected workers");
        validateBoundedJson(value, "Speech worker batch review");
        return value;
      });
  }

  applyWorkerLifecycle({ action, workerId, operationId: operation, idempotencyKey: key,
    confirmation, signal = null } = {}) {
    const body = { action: workerAction(action), worker_id: speechWorkerId(workerId), dry_run: false,
      confirmation, operation_id: operationId(operation), idempotency_key: idempotencyKey(key) };
    if (confirmation !== `${action}:${workerId}`) throw new TypeError("Exact worker confirmation is required");
    return this._manageEffect(body, "Speech worker action", signal).then(value => {
      const result = value.upstream;
      if (action === "worker_restart" ? result.old_worker_id !== workerId : result.worker_id !== workerId) {
        invalid("Worker action result identity differs");
      }
      return value;
    });
  }

  readProjects({ signal = null } = {}) {
    return this._post(MANAGE_PATH, { action: "projects" }, signal)
      .then((value) => validateReadResult(value, "projects"));
  }

  readWhisperStatus({ signal = null } = {}) {
    return this._post(MANAGE_PATH, { action: "whisper_status" }, signal).then(value => {
      const result = safeEnvelope(value, "Whisper status");
      const data = result.upstream;
      const sizes = ASR_SIZES;
      if (!Array.isArray(data.installed_sizes) || data.installed_sizes.some(size => !sizes.includes(size)) ||
          !Array.isArray(data.workers) || data.workers.some(row => !/^whisper-[a-f0-9]{32}$/.test(row.worker_id) ||
            !["observed", "unknown", "unavailable"].includes(row.observation) ||
            (row.observation === "observed" ? !Array.isArray(row.loaded_sizes) || row.loaded_sizes.some(size => !sizes.includes(size)) : row.loaded_sizes !== null))) {
        invalid("Whisper status has invalid size or worker observations");
      }
      return result;
    });
  }

  whisperLifecycle({ action, workerId, size, operationId: operation = null,
    idempotencyKey: key = null, confirmation = null, signal = null } = {}) {
    if (!["whisper_load", "whisper_unload"].includes(action) ||
        !ASR_SIZES.includes(size) ||
        !/^whisper-[a-f0-9]{32}$/.test(workerId)) throw new TypeError("Choose a Whisper worker, model size and action.");
    const dryRun = operation === null;
    const body = { action, worker_id: workerId, size, dry_run: dryRun };
    if (!dryRun) {
      if (confirmation !== `${action}:${workerId}:${size}`) throw new TypeError("Exact Whisper confirmation is required");
      Object.assign(body, { operation_id: operationId(operation), idempotency_key: idempotencyKey(key), confirmation });
    }
    return (dryRun ? this._post(MANAGE_PATH, body, signal) : this._manageEffect(body, "Whisper size action", signal)).then(value => {
      const result = dryRun ? value?.plan : value.upstream;
      if (result?.worker_id !== workerId || result?.size !== size ||
          (dryRun ? value.status !== "planned" || value.starts_process !== false || result.action !== action ||
            typeof result.allowed !== "boolean" || result.downloads !== false : result.status !== action.replace("whisper_", "") + "ed")) {
        invalid("Whisper size action result differs from the request");
      }
      validateBoundedJson(value, "Whisper size action");
      return value;
    });
  }

  readProject(projectName, { signal = null } = {}) {
    const selected = routeSegment(projectName, "projectName");
    return this._post(MANAGE_PATH, { action: "project", project_name: selected }, signal)
      .then((value) => validateReadResult(value, "project", { expectedIdentity: selected }));
  }

  planModelLifecycle(options = {}) {
    const { signal = null, ...request } = options;
    const selected = modelLifecycleBody(request, true);
    return this._post(MANAGE_PATH, selected.body, signal)
      .then((value) => validateModelLifecyclePlan(value, selected.expected));
  }

  applyModelLifecycle(options = {}) {
    const { operationId: operation, idempotencyKey: key, signal = null, ...request } = options;
    const selected = modelLifecycleBody(request, false);
    selected.body.operation_id = operationId(operation);
    selected.body.idempotency_key = idempotencyKey(key);
    return this._manageEffect(selected.body, `TTS model ${selected.expected.action} result`, signal);
  }

  readJobs({
    model = null,
    status = null,
    since = null,
    until = null,
    limit = 50,
    offset = 0,
    signal = null
  } = {}) {
    const selectedLimit = boundedInteger(limit, "limit", 1, MAX_JOB_PAGE_ITEMS);
    const body = {
      action: "jobs",
      limit: selectedLimit,
      offset: boundedInteger(offset, "offset", 0, MAX_JOB_OFFSET)
    };
    if (model !== null) body.model = routeSegment(model, "model");
    if (status !== null) {
      if (!JOB_STATUSES.has(status)) throw new TypeError("status is unsupported");
      body.status = status;
    }
    if (since !== null) body.since = boundedText(since, "since", 64);
    if (until !== null) body.until = boundedText(until, "until", 64);
    return this._post(MANAGE_PATH, body, signal)
      .then((value) => validateReadResult(value, "jobs", {
        limit: selectedLimit,
        offset: body.offset
      }));
  }

  readJob(jobId, { signal = null } = {}) {
    return this._readJobAction("job", jobId, signal);
  }

  readJobManifest(jobId, { signal = null } = {}) {
    return this._readJobAction("job_manifest", jobId, signal);
  }

  readJobVerification(jobId, { signal = null } = {}) {
    return this._readJobAction("job_verification", jobId, signal);
  }

  readJobOutputInfo(jobId, { signal = null } = {}) {
    return this._readJobAction("job_output_info", jobId, signal);
  }

  importVoice({ artifactId: source, consent, operationId: operation, idempotencyKey: key, signal = null } = {}) {
    const sourceId = artifactId(source);
    return this._post(MANAGE_PATH, {
      action: "voice_import",
      artifact_id: sourceId,
      consent: normalizeConsent(consent),
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key)
    }, signal).then((value) => {
      const result = safeEnvelope(value, "TTS voice import result", [
        "source_artifact_id", "voice_name", "consent_receipt"
      ]);
      if (result.source_artifact_id !== sourceId) invalid("TTS voice import changed source identity");
      routeSegment(result.voice_name, "TTS voice import voice_name");
      validateConsentReceipt(result.consent_receipt, "TTS voice import consent receipt");
      return result;
    });
  }

  renameVoice({ filename, newName, operationId: operation, idempotencyKey: key, signal = null } = {}) {
    return this._manageEffect({
      action: "voice_rename",
      filename: routeSegment(filename, "filename"),
      new_name: routeSegment(newName, "newName"),
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key)
    }, "TTS voice rename result", signal);
  }

  deleteVoice({ filename, confirmation, operationId: operation, idempotencyKey: key, signal = null } = {}) {
    const selected = routeSegment(filename, "filename");
    if (confirmation !== `delete-voice:${selected}`) throw new TypeError("voice deletion confirmation is invalid");
    return this._manageEffect({
      action: "voice_delete",
      filename: selected,
      confirmation,
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key)
    }, "TTS voice deletion result", signal);
  }

  transcribeVoice({
    filename,
    operationId: operation,
    idempotencyKey: key,
    signal = null,
    ...options
  } = {}) {
    return this._manageEffect({
      action: "voice_transcribe",
      filename: routeSegment(filename, "filename"),
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key),
      ...normalizeTranscriptionOptions(options)
    }, "TTS saved-voice transcription result", signal);
  }

  recoverJob({ jobId, operationId: operation, idempotencyKey: key, signal = null } = {}) {
    return this._manageEffect({
      action: "job_recover",
      job_id: routeSegment(jobId, "jobId"),
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key)
    }, "TTS job recovery result", signal);
  }

  deleteJob({ jobId, confirmation, operationId: operation, idempotencyKey: key, signal = null } = {}) {
    const selected = routeSegment(jobId, "jobId");
    if (confirmation !== `delete-job:${selected}`) throw new TypeError("job deletion confirmation is invalid");
    return this._manageEffect({
      action: "job_delete",
      job_id: selected,
      confirmation,
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key)
    }, "TTS job deletion result", signal);
  }

  deleteProject({ projectName, confirmation, operationId: operation, idempotencyKey: key, signal = null } = {}) {
    const selected = routeSegment(projectName, "projectName");
    if (confirmation !== `delete-project:${selected}`) throw new TypeError("project deletion confirmation is invalid");
    return this._manageEffect({
      action: "project_delete",
      project_name: selected,
      confirmation,
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key)
    }, "TTS project deletion result", signal);
  }

  importVoiceAudio({ filename, operationId: operation, signal = null } = {}) {
    return this._manageArtifactImport({
      action: "voice_audio_import",
      filename: routeSegment(filename, "filename"),
      operation_id: operationId(operation)
    }, operation, "voice_audio", signal);
  }

  importChunkAudio({ jobId, chunkIndex, operationId: operation, signal = null } = {}) {
    return this._manageArtifactImport({
      action: "chunk_audio_import",
      job_id: routeSegment(jobId, "jobId"),
      chunk_index: boundedInteger(chunkIndex, "chunkIndex", 0, MAX_CHUNK_INDEX),
      operation_id: operationId(operation)
    }, operation, "audio_chunk", signal);
  }

  importJobArchive({ jobId, operationId: operation, signal = null } = {}) {
    return this._manageArtifactImport({
      action: "job_zip_import",
      job_id: routeSegment(jobId, "jobId"),
      operation_id: operationId(operation)
    }, operation, "job_archive", signal);
  }

  importProjectArchive({ projectName, operationId: operation, signal = null } = {}) {
    return this._manageArtifactImport({
      action: "project_zip_import",
      project_name: routeSegment(projectName, "projectName"),
      operation_id: operationId(operation)
    }, operation, "project_archive", signal);
  }

  dryRun({ model, request, catalog, consent = null, signal = null } = {}) {
    const selectedModel = routeSegment(model, "model");
    const selectedRequest = normalizeSynthesisRequest(request, selectedModel, catalog);
    const references = selectedRequest.reference_artifact_ids;
    if (Boolean(references?.length) !== (consent !== null)) {
      throw new TypeError("consent is required exactly when reference artifacts are used");
    }
    const selectedConsent = consent === null ? null : normalizeConsent(consent);
    const body = {
      action: "dry_run",
      model: selectedModel,
      request: selectedRequest,
      ...(selectedConsent === null ? {} : { consent: selectedConsent })
    };
    return this._post(SYNTHESIS_PATH, body, signal)
      .then((value) => validateDryRun(value, selectedModel, selectedRequest, selectedConsent));
  }

  submit({
    model,
    request,
    catalog,
    operationId: operation,
    idempotencyKey: key,
    consent = null,
    signal = null
  } = {}) {
    const selectedModel = routeSegment(model, "model");
    const selectedRequest = normalizeSynthesisRequest(request, selectedModel, catalog);
    const references = selectedRequest.reference_artifact_ids;
    if (Boolean(references?.length) !== (consent !== null)) {
      throw new TypeError("consent is required exactly when reference artifacts are used");
    }
    const selectedConsent = consent === null ? null : normalizeConsent(consent);
    return this._post(SYNTHESIS_PATH, {
      action: "submit",
      model: selectedModel,
      request: selectedRequest,
      operation_id: operationId(operation),
      idempotency_key: idempotencyKey(key),
      ...(selectedConsent === null ? {} : { consent: selectedConsent })
    }, signal).then((value) => validateSubmit(
      value, selectedModel, selectedRequest, selectedConsent
    ));
  }

  readSynthesisStatus(operation, { signal = null } = {}) {
    return this._synthesisOperation("status", operation, signal, "TTS synthesis status");
  }

  readSynthesisVerification(operation, { signal = null } = {}) {
    return this._synthesisOperation("verification", operation, signal, "TTS synthesis verification");
  }

  cancelSynthesis(operation, { signal = null } = {}) {
    return this._synthesisOperation("cancel", operation, signal, "TTS synthesis cancellation");
  }

  editChunk({
    operationId: operation,
    commandId,
    idempotencyKey: key,
    chunkIndex,
    text,
    signal = null
  } = {}) {
    const source = operationId(operation);
    const command = operationId(commandId, "commandId");
    if (
      typeof text !== "string" ||
      text.length === 0 ||
      codePointLength(text) > MAX_CHUNK_TEXT_CHARS ||
      utf8Bytes(text) > MAX_JSON_STRING_BYTES
    ) {
      throw new TypeError("text must be bounded nonempty text");
    }
    return this._post(SYNTHESIS_PATH, {
      action: "edit_chunk",
      operation_id: source,
      command_id: command,
      idempotency_key: idempotencyKey(key),
      chunk_index: boundedInteger(chunkIndex, "chunkIndex", 0, MAX_CHUNK_INDEX),
      text
    }, signal).then((value) => validateCommandResult(
      value, source, command, "TTS chunk edit result"
    ));
  }

  rerunChunk({ operationId: operation, commandId, idempotencyKey: key, chunkIndex, signal = null } = {}) {
    const source = operationId(operation);
    const command = operationId(commandId, "commandId");
    return this._post(SYNTHESIS_PATH, {
      action: "rerun_chunk",
      operation_id: source,
      command_id: command,
      idempotency_key: idempotencyKey(key),
      chunk_index: boundedInteger(chunkIndex, "chunkIndex", 0, MAX_CHUNK_INDEX)
    }, signal).then((value) => validateCommandResult(
      value, source, command, "TTS chunk rerun result"
    ));
  }

  generateSrt({
    operationId: operation,
    commandId,
    idempotencyKey: key,
    wordsPerLine = 3,
    whisperSize = "base",
    sourceGuided = true,
    signal = null
  } = {}) {
    const source = operationId(operation);
    const command = operationId(commandId, "commandId");
    if (!WHISPER_SIZES.has(whisperSize)) throw new TypeError("whisperSize is unsupported");
    if (typeof sourceGuided !== "boolean") throw new TypeError("sourceGuided must be boolean");
    return this._postWithTimeout(SYNTHESIS_PATH, {
      action: "generate_srt",
      operation_id: source,
      command_id: command,
      idempotency_key: idempotencyKey(key),
      words_per_line: boundedInteger(wordsPerLine, "wordsPerLine", 1, 20),
      whisper_size: whisperSize,
      source_guided: sourceGuided
    }, this._effectTimeoutMs, signal).then((value) => validateCommandResult(
      value, source, command, "TTS SRT generation result"
    ));
  }

  importSynthesisArtifact(operation, kind, { signal = null } = {}) {
    const source = operationId(operation);
    const mapping = SYNTHESIS_ARTIFACT_ACTIONS[kind];
    if (!mapping) throw new TypeError("kind is unsupported");
    return this._post(SYNTHESIS_PATH, { action: mapping[0], operation_id: source }, signal)
      .then((value) => validateArtifactImport(value, source, mapping[1]));
  }

  transcribeArtifact({
    inputArtifactId,
    operationId: operation,
    idempotencyKey: key,
    signal = null,
    ...options
  } = {}) {
    const source = artifactId(inputArtifactId, "inputArtifactId");
    const selectedOperation = operationId(operation);
    return this._postWithTimeout(TRANSCRIPTION_PATH, {
      action: "transcribe",
      input_artifact_id: source,
      operation_id: selectedOperation,
      idempotency_key: idempotencyKey(key),
      ...normalizeTranscriptionOptions(options)
    }, this._effectTimeoutMs, signal).then((value) => validateTranscriptionResult(value, selectedOperation, source));
  }

  readTranscriptionStatus(operation, { signal = null } = {}) {
    const selected = operationId(operation);
    return this._post(MANAGE_PATH, { action: "transcription_status", operation_id: selected }, signal).then(value => {
      const result = exactFields(value, ["operation_id", "state", "private_state", "original_attempt_correlated",
        "canonical_recovery_supported", "result_retained", "new_inference"], "Transcription status");
      if (result.operation_id !== selected || result.new_inference !== false ||
          !["reserved", "indeterminate", "completed", "rejected"].includes(result.state) ||
          !["accepted", "dispatched", "unknown", "completed", "failed", "unavailable"].includes(result.private_state) ||
          ["original_attempt_correlated", "canonical_recovery_supported", "result_retained"].some(key => typeof result[key] !== "boolean")) {
        invalid("Transcription status identity is invalid");
      }
      return result;
    });
  }

  recoverTranscription({ targetOperationId, inputArtifactId, operationId: operation, idempotencyKey: key, signal = null } = {}) {
    const target = operationId(targetOperationId), source = artifactId(inputArtifactId, "inputArtifactId");
    return this._postWithTimeout(TRANSCRIPTION_PATH, { action: "recover_result", target_operation_id: target,
      operation_id: operationId(operation), idempotency_key: idempotencyKey(key) }, this._effectTimeoutMs, signal).then(value => {
      if (value.transcript_artifact) return validateTranscriptionResult(value, target, source);
      const result = exactFields(value, ["target_operation_id", "recovery"], "Transcription recovery");
      const recovery = exactFields(result.recovery, ["status", "private_state", "new_inference"], "Transcription recovery state");
      if (result.target_operation_id !== target || recovery.new_inference !== false ||
          !["known_rejected", "unresolved"].includes(recovery.status) ||
          !["accepted", "dispatched", "unknown", "completed", "failed", "unavailable"].includes(recovery.private_state)) {
        invalid("Transcription recovery identity is invalid");
      }
      return result;
    });
  }

  streamSynthesis(operation, {
    afterCursor = 0,
    intervalMs = 500,
    maxEvents = 1000,
    onEvent = () => {},
    signal = null
  } = {}) {
    const source = operationId(operation);
    const cursor = boundedInteger(afterCursor, "afterCursor", 0, Number.MAX_SAFE_INTEGER);
    const maximum = boundedInteger(maxEvents, "maxEvents", 1, MAX_STREAM_EVENTS);
    if (cursor > Number.MAX_SAFE_INTEGER - maximum) {
      throw new RangeError("afterCursor leaves no safe integer space for the requested events");
    }
    if (typeof onEvent !== "function") throw new TypeError("onEvent must be a function");
    const selectedSignal = optionalSignal(signal);
    return this._applicationClient.stream(SYNTHESIS_PATH, {
      method: "POST",
      body: {
        operation_id: source,
        after_cursor: cursor,
        interval_ms: boundedInteger(intervalMs, "intervalMs", 100, 5000),
        max_events: maximum
      },
      timeoutMs: this._streamTimeoutMs,
      signal: selectedSignal,
      maxResponseBytes: MAX_BROWSER_JSON_BYTES,
      maxEventBytes: MAX_STREAM_EVENT_BYTES,
      maxEvents: maximum,
      onEvent: (event) => onEvent(validateStreamEvent(event, source, cursor))
    }).then((value) => validateStreamTerminal(value, source, cursor, maximum));
  }

  _post(path, body, signal) {
    return this._postWithTimeout(path, body, this._requestTimeoutMs, signal);
  }

  _postWithTimeout(path, body, timeoutMs, signal) {
    return this._applicationClient.invoke(path, {
      method: "POST",
      body,
      timeoutMs,
      signal: optionalSignal(signal)
    });
  }

  _readJobAction(action, job, signal) {
    const selected = routeSegment(job, "jobId");
    return this._post(MANAGE_PATH, { action, job_id: selected }, signal)
      .then((value) => validateReadResult(value, action, {
        expectedIdentity: selected
      }));
  }

  _manageEffect(body, name, signal) {
    return this._postWithTimeout(MANAGE_PATH, body, this._effectTimeoutMs, signal)
      .then((value) => safeEnvelope(value, name, ["resource"]));
  }

  _manageArtifactImport(body, operation, kind, signal) {
    const source = operationId(operation);
    return this._post(MANAGE_PATH, body, signal)
      .then((value) => validateArtifactImport(value, source, kind));
  }

  _synthesisOperation(action, operation, signal, name) {
    const source = operationId(operation);
    return this._post(SYNTHESIS_PATH, { action, operation_id: source }, signal)
      .then((value) => validateOperationResult(value, source, `${name} result`));
  }
}

export const TTS_CLIENT_LIMITS = Object.freeze({
  maximumBrowserJsonBytes: MAX_BROWSER_JSON_BYTES,
  maximumSynthesisTextCharacters: MAX_SYNTHESIS_TEXT_CHARS,
  maximumSynthesisChunks: MAX_SYNTHESIS_CHUNKS,
  maximumReferenceTextCharacters: MAX_REFERENCE_TEXT_CHARS,
  maximumReferenceArtifacts: MAX_REFERENCE_ARTIFACTS,
  maximumReferenceArtifactBytes: MAX_REFERENCE_ARTIFACT_BYTES,
  maximumReferenceArtifactTotalBytes: MAX_REFERENCE_ARTIFACT_TOTAL_BYTES,
  maximumProjectComponentCharacters: MAX_PROJECT_COMPONENT_CHARS,
  maximumProjectComponentBytes: MAX_PROJECT_COMPONENT_BYTES,
  maximumJobPageItems: MAX_JOB_PAGE_ITEMS,
  maximumJobOffset: MAX_JOB_OFFSET,
  maximumChunkIndex: MAX_CHUNK_INDEX,
  maximumStreamEvents: MAX_STREAM_EVENTS,
  whisperSizes: Object.freeze([...WHISPER_SIZES]),
  transcriptionTasks: Object.freeze([...TRANSCRIPTION_TASKS]),
  jobStatuses: Object.freeze([...JOB_STATUSES]),
  consentBases: Object.freeze([...CONSENT_BASES])
});
