"use strict";

const MANAGE_PATH = "/omni/actions";
const GENERATE_PATH = "/omni/generate";
const DEFAULT_TIMEOUT_MS = 5000;
const DEFAULT_EFFECT_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_REQUEST_BYTES = 32 * 1024 * 1024;
const MAX_ENGINES = 64;
const MAX_VARIANTS = 128;
const MAX_WORKERS = 256;
const MAX_ARTIFACTS = 16;
const ENGINE_ID = /^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/;
const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const OPERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$/;
const WORKER_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/;
const VARIANT_ID = /^(?:custom:[a-z0-9][a-z0-9._-]{0,63}|[A-Za-z0-9][A-Za-z0-9._-]{0,95})$/;
const INVOCATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/;
const ACE_LORA_NAME = /^(?:custom:)?[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const ACE_LORA_ADAPTER = /^[A-Za-z0-9][A-Za-z0-9._-]{0,186}\.safetensors$/;
const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/u;

const TRANSFER_STATES = new Set(["verified", "source_transferred", "contract_mapped", "deferred"]);
const CONFIDENCE_STATES = new Set(["verified", "qualified_with_limits", "blocked", "deferred"]);
const PLACEMENT_FAMILIES = new Set(["dedicated_single_device", "standalone_sharding", "component_split"]);
const PLACEMENT_MODES = new Set(["single", "auto", "manual"]);
const DEPENDENCY_POLICIES = new Set(["shared_python", "shared_native", "compatibility_exception_review_required"]);
const OPERATION_STATES = new Set(["reserved", "completed", "rejected", "cancelled", "indeterminate"]);
const WORKER_STATES = new Set([
  "reserved", "process_live", "ready", "loading", "loaded", "busy", "draining",
  "unloading", "stopping", "degraded", "failed", "quarantined", "stopped"
]);
const PRECISIONS = new Set(["auto", "fp16", "bf16", "fp32"]);

class OmniProjectionError extends Error {
  constructor(message) {
    super(message);
    this.name = "OmniProjectionError";
  }
}

export class OmniClientError extends Error {
  constructor(message, { code = "omni.client_invalid_response", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "OmniClientError";
    this.code = code;
  }
}

function invalid(message) {
  throw new OmniProjectionError(message);
}

function record(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) invalid(`${name} must be an object`);
  return value;
}

function exactRecord(value, name, keys) {
  const selected = record(value, name);
  const actual = Object.keys(selected).sort();
  const expected = [...keys].sort();
  if (actual.length !== expected.length || actual.some((key, index) => key !== expected[index])) {
    invalid(`${name} fields are invalid`);
  }
  return selected;
}

function boundedText(value, name, maximum = 2048) {
  if (typeof value !== "string" || value.length < 1 || value.length > maximum || CONTROL.test(value)) {
    invalid(`${name} must be bounded control-free text`);
  }
  return value;
}

function inputText(value, name, maximum = 2048) {
  if (typeof value !== "string" || value.length < 1 || value.length > maximum || CONTROL.test(value)) {
    throw new TypeError(`${name} must be bounded control-free text`);
  }
  return value;
}

function enumValue(value, name, allowed) {
  if (!allowed.has(value)) invalid(`${name} is invalid`);
  return value;
}

function booleanValue(value, name) {
  if (typeof value !== "boolean") invalid(`${name} must be boolean`);
  return value;
}

function safeInteger(value, name, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) invalid(`${name} is invalid`);
  return value;
}

function integer(value, name, minimum = 0) {
  if (!Number.isInteger(value) || value < minimum) invalid(`${name} is invalid`);
  return value;
}

function finiteNumber(value, name, minimum = -Number.MAX_VALUE, maximum = Number.MAX_VALUE) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < minimum || value > maximum) {
    invalid(`${name} must be a finite number in range`);
  }
  return value;
}

function nullableText(value, name, maximum = 2048) {
  if (value === null) return null;
  return boundedText(value, name, maximum);
}

function identifier(value, name, expression = ENGINE_ID) {
  if (typeof value !== "string" || !expression.test(value)) invalid(`${name} is invalid`);
  return value;
}

function inputIdentifier(value, name, expression = ENGINE_ID) {
  if (typeof value !== "string" || !expression.test(value)) throw new TypeError(`${name} is invalid`);
  return value;
}

function uniqueTextArray(value, name, maximum, validate = boundedText) {
  if (!Array.isArray(value) || value.length > maximum) invalid(`${name} exceeds its item bound`);
  const selected = value.map((item, index) => validate(item, `${name}[${index}]`));
  if (new Set(selected).size !== selected.length) invalid(`${name} must be unique`);
  return selected;
}

function jsonBytes(value, name, maximum = MAX_REQUEST_BYTES) {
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

function requestObject(value, name = "request") {
  if (value === null || typeof value !== "object" || Array.isArray(value)) throw new TypeError(`${name} must be an object`);
  jsonBytes(value, name);
  return value;
}

function requestTimeout(value, name) {
  if (!Number.isSafeInteger(value) || value < 1 || value > MAX_TIMEOUT_MS) {
    throw new RangeError(`${name} must be within [1, ${MAX_TIMEOUT_MS}]`);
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

function validateVariant(value, name) {
  const variant = exactRecord(value, name, ["variant_id", "display_name", "estimated_vram_mb", "confidence", "default"]);
  identifier(variant.variant_id, `${name}.variant_id`, VARIANT_ID);
  boundedText(variant.display_name, `${name}.display_name`, 1024);
  if (variant.estimated_vram_mb !== null) safeInteger(variant.estimated_vram_mb, `${name}.estimated_vram_mb`);
  enumValue(variant.confidence, `${name}.confidence`, CONFIDENCE_STATES);
  booleanValue(variant.default, `${name}.default`);
  return variant;
}

export function validateOmniEngineDefinition(value, name = "engine") {
  const engine = exactRecord(value, name, [
    "schema_version", "engine_id", "display_name", "donor_family", "optional_component_id",
    "runtime_capability_id", "transfer_state", "confidence", "placement_family", "placement_modes",
    "modalities", "operation_modes", "dependency_policy", "supports_cancellation", "supports_streaming",
    "supports_replicas", "supports_cpu_offload", "variants"
  ]);
  if (engine.schema_version !== 1) invalid(`${name}.schema_version is invalid`);
  for (const field of ["engine_id", "donor_family", "optional_component_id", "runtime_capability_id"]) {
    identifier(engine[field], `${name}.${field}`);
  }
  boundedText(engine.display_name, `${name}.display_name`, 1024);
  enumValue(engine.transfer_state, `${name}.transfer_state`, TRANSFER_STATES);
  enumValue(engine.confidence, `${name}.confidence`, CONFIDENCE_STATES);
  enumValue(engine.placement_family, `${name}.placement_family`, PLACEMENT_FAMILIES);
  uniqueTextArray(engine.placement_modes, `${name}.placement_modes`, 3, (item, field) => enumValue(item, field, PLACEMENT_MODES));
  uniqueTextArray(engine.modalities, `${name}.modalities`, 128, identifier);
  uniqueTextArray(engine.operation_modes, `${name}.operation_modes`, 128, identifier);
  enumValue(engine.dependency_policy, `${name}.dependency_policy`, DEPENDENCY_POLICIES);
  for (const field of ["supports_cancellation", "supports_streaming", "supports_replicas", "supports_cpu_offload"]) {
    booleanValue(engine[field], `${name}.${field}`);
  }
  if (!Array.isArray(engine.variants) || engine.variants.length < 1 || engine.variants.length > MAX_VARIANTS) {
    invalid(`${name}.variants is invalid`);
  }
  engine.variants.forEach((item, index) => validateVariant(item, `${name}.variants[${index}]`));
  if (new Set(engine.variants.map((item) => item.variant_id)).size !== engine.variants.length || engine.variants.filter((item) => item.default).length !== 1) {
    invalid(`${name}.variants identities or default are invalid`);
  }
  return engine;
}

function validateEngineRecord(value, name) {
  const item = exactRecord(value, name, [
    "definition", "component_status", "workers", "runtime_ready",
    "generic_worker_supervision_available", "weighted_runtime_qualified",
    ...(Object.hasOwn(value, "variant_content") ? ["variant_content"] : []),
    ...(Object.hasOwn(value, "variant_content_errors") ? ["variant_content_errors"] : [])
  ]);
  validateOmniEngineDefinition(item.definition, `${name}.definition`);
  boundedText(item.component_status, `${name}.component_status`, 64);
  if (Object.hasOwn(item, "variant_content")) {
    if (!["audio_lab", "anygpt", "groova_music", "minicpm_o", "qwen_omni_7b", "qwen3_omni", "nemotron_nano_omni", "yue2"].includes(item.definition.engine_id) || !Array.isArray(item.variant_content) || item.variant_content.length > MAX_VARIANTS) invalid(`${name}.variant_content is invalid`);
    const seen = new Set();
    for (const content of item.variant_content) {
      exactRecord(content, `${name}.variant_content`, ["variant_id", "content_present", "loader_format", "validation"]);
      if (!item.definition.variants.some(variant => variant.variant_id === content.variant_id) || seen.has(content.variant_id)) invalid(`${name}.variant_content identity differs`);
      seen.add(content.variant_id);
      booleanValue(content.content_present, `${name}.variant_content.content_present`);
      enumValue(content.loader_format, `${name}.variant_content.loader_format`, new Set(["native", "diffusers", "gguf"]));
      if (content.validation !== "loader_files_present") invalid(`${name}.variant_content validation differs`);
    }
  }
  if (Object.hasOwn(item, "variant_content_errors")) {
    if (!["audio_lab", "anygpt", "groova_music", "minicpm_o", "qwen_omni_7b", "qwen3_omni", "nemotron_nano_omni", "yue2"].includes(item.definition.engine_id) || !Array.isArray(item.variant_content_errors) || item.variant_content_errors.length > MAX_VARIANTS) invalid(`${name}.variant_content_errors is invalid`);
    const seen = new Set();
    for (const error of item.variant_content_errors) {
      exactRecord(error, `${name}.variant_content_errors`, ["variant_id", "code"]);
      if (!item.definition.variants.some(variant => variant.variant_id === error.variant_id) || seen.has(error.variant_id) || (item.variant_content || []).some(content => content.variant_id === error.variant_id)) invalid(`${name}.variant_content_errors identity differs`);
      seen.add(error.variant_id);
      if (error.code !== "omni.variant_content_unavailable") invalid(`${name}.variant_content_errors code differs`);
    }
  }
  if (!Array.isArray(item.workers) || item.workers.length > MAX_WORKERS || item.workers.some((worker) => worker === null || typeof worker !== "object" || Array.isArray(worker))) {
    invalid(`${name}.workers is invalid`);
  }
  for (const field of ["runtime_ready", "generic_worker_supervision_available", "weighted_runtime_qualified"]) {
    booleanValue(item[field], `${name}.${field}`);
  }
  return item;
}

function validateColdMemoryEstimate(value, name) {
  if (value === null) return;
  const current = Object.hasOwn(record(value, name), "direct_gpu");
  const estimate = exactRecord(value, name, [
    "cpu_memory_mb", "checkpoint_bytes", "selected_dtype_bytes_estimate", "weight_files",
    "inventory_sha256", "precision", "method",
    ...(current ? ["direct_gpu", "host_tensor_bytes_estimate", "workspace_bytes_estimate"] : [])
  ]);
  safeInteger(estimate.cpu_memory_mb, `${name}.cpu_memory_mb`, 1, 1048576);
  safeInteger(estimate.checkpoint_bytes, `${name}.checkpoint_bytes`, 1, 1024 ** 4);
  safeInteger(estimate.selected_dtype_bytes_estimate, `${name}.selected_dtype_bytes_estimate`, 1, 4 * 1024 ** 4);
  safeInteger(estimate.weight_files, `${name}.weight_files`, 1, 64);
  identifier(estimate.inventory_sha256, `${name}.inventory_sha256`, SHA256);
  enumValue(estimate.precision, `${name}.precision`, new Set(["auto", "fp16", "bf16", "fp32"]));
  enumValue(estimate.method, `${name}.method`, new Set([current
    ? "checkpoint_pages_plus_placement_workspace_and_runtime"
    : "checkpoint_pages_plus_dtype_estimate_15_percent_and_runtime"]));
  if (current) {
    booleanValue(estimate.direct_gpu, `${name}.direct_gpu`);
    safeInteger(estimate.host_tensor_bytes_estimate, `${name}.host_tensor_bytes_estimate`, 0, 4 * 1024 ** 4);
    safeInteger(estimate.workspace_bytes_estimate, `${name}.workspace_bytes_estimate`, 0, 1024 ** 4);
  }
}

function validateGenericWorkerStatus(value, name = "Omni worker") {
  const pending = !Object.hasOwn(record(value, name), "loopback_only");
  if (pending) {
    const worker = exactRecord(value, name, [
      "schema_version", "worker_id", "instance_id", "engine_id", "variant_id", "port",
      "state", "weighted_runtime_qualified"
    ]);
    if (worker.schema_version !== 1 || worker.state !== "starting" || worker.weighted_runtime_qualified !== false) {
      invalid(`${name} pending contract is invalid`);
    }
    identifier(worker.worker_id, `${name}.worker_id`, WORKER_ID);
    identifier(worker.instance_id, `${name}.instance_id`, WORKER_ID);
    identifier(worker.engine_id, `${name}.engine_id`);
    identifier(worker.variant_id, `${name}.variant_id`, VARIANT_ID);
    safeInteger(worker.port, `${name}.port`, 1, 65535);
    return worker;
  }
  const worker = exactRecord(value, name, [
    "schema_version", "worker_id", "instance_id", "engine_id", "variant_id", "port",
    "loopback_only", "state", "generation", "process", "process_integrity_error",
    "placement", "loaded", "health_status", "health_error_type", "active_invocation",
    "operations", "resource_lease", "weighted_runtime_qualified",
    ...(Object.hasOwn(value, "memory_estimate") ? ["memory_estimate"] : [])
  ]);
  if (worker.schema_version !== 1 || worker.loopback_only !== true || worker.weighted_runtime_qualified !== false) {
    invalid(`${name} safety contract is invalid`);
  }
  identifier(worker.worker_id, `${name}.worker_id`, WORKER_ID);
  identifier(worker.instance_id, `${name}.instance_id`, WORKER_ID);
  identifier(worker.engine_id, `${name}.engine_id`);
  identifier(worker.variant_id, `${name}.variant_id`, VARIANT_ID);
  safeInteger(worker.port, `${name}.port`, 1, 65535);
  if (worker.state !== null) enumValue(worker.state, `${name}.state`, WORKER_STATES);
  if (worker.generation !== null) safeInteger(worker.generation, `${name}.generation`, 1);
  if (worker.process !== null) {
    const process = exactRecord(worker.process, `${name}.process`, ["pid", "process_start_token", "contained", "live"]);
    safeInteger(process.pid, `${name}.process.pid`, 1);
    boundedText(process.process_start_token, `${name}.process.process_start_token`, 512);
    if (process.contained !== true) invalid(`${name}.process is not contained`);
    booleanValue(process.live, `${name}.process.live`);
  }
  nullableText(worker.process_integrity_error, `${name}.process_integrity_error`, 512);
  const placement = exactRecord(worker.placement, `${name}.placement`, ["family", "mode", "primary_device", "gpu_uuids"]);
  enumValue(placement.family, `${name}.placement.family`, PLACEMENT_FAMILIES);
  enumValue(placement.mode, `${name}.placement.mode`, PLACEMENT_MODES);
  boundedText(placement.primary_device, `${name}.placement.primary_device`, 256);
  uniqueTextArray(placement.gpu_uuids, `${name}.placement.gpu_uuids`, 16);
  if (worker.loaded !== null) booleanValue(worker.loaded, `${name}.loaded`);
  nullableText(worker.health_status, `${name}.health_status`, 256);
  nullableText(worker.health_error_type, `${name}.health_error_type`, 256);
  if (worker.active_invocation !== null) record(worker.active_invocation, `${name}.active_invocation`);
  if (!Array.isArray(worker.operations) || worker.operations.length > 256) invalid(`${name}.operations exceeds its bound`);
  worker.operations.forEach((item, index) => record(item, `${name}.operations[${index}]`));
  if (Object.hasOwn(worker, "memory_estimate")) validateColdMemoryEstimate(worker.memory_estimate, `${name}.memory_estimate`);
  const resource = exactRecord(worker.resource_lease, `${name}.resource_lease`, [
    "admitted", "status", "lease_id", "expires_at_ns", "process_bound", "release_error", "status_error_type"
  ]);
  booleanValue(resource.admitted, `${name}.resource_lease.admitted`);
  if (resource.status !== null) boundedText(resource.status, `${name}.resource_lease.status`, 64);
  if (resource.lease_id !== null) boundedText(resource.lease_id, `${name}.resource_lease.lease_id`, 256);
  if (resource.expires_at_ns !== null) integer(resource.expires_at_ns, `${name}.resource_lease.expires_at_ns`, 1);
  booleanValue(resource.process_bound, `${name}.resource_lease.process_bound`);
  nullableText(resource.release_error, `${name}.resource_lease.release_error`, 1024);
  nullableText(resource.status_error_type, `${name}.resource_lease.status_error_type`, 256);
  return worker;
}

function validateWorkerAnalysis(value, expectedEngineId) {
  const analysis = exactRecord(value, "Omni worker start analysis", [
    "engine", "variant", "component_status", "placement_plan", "generic_worker_start_supported",
    "worker_start_blockers", "worker_start_ready", "weighted_runtime_qualified",
    "execution_blockers", "execution_ready", "observed_at_ns", "loads_weights"
  ]);
  validateOmniEngineDefinition(analysis.engine, "Omni worker start analysis.engine");
  if (analysis.engine.engine_id !== expectedEngineId) invalid("Omni worker start analysis engine differs");
  validateVariant(analysis.variant, "Omni worker start analysis.variant");
  boundedText(analysis.component_status, "Omni worker start analysis.component_status", 64);
  record(analysis.placement_plan, "Omni worker start analysis.placement_plan");
  for (const field of ["generic_worker_start_supported", "worker_start_ready", "weighted_runtime_qualified", "execution_ready"]) {
    booleanValue(analysis[field], `Omni worker start analysis.${field}`);
  }
  uniqueTextArray(analysis.worker_start_blockers, "Omni worker start analysis.worker_start_blockers", 64);
  uniqueTextArray(analysis.execution_blockers, "Omni worker start analysis.execution_blockers", 64);
  integer(analysis.observed_at_ns, "Omni worker start analysis.observed_at_ns", 1);
  if (analysis.loads_weights !== false) invalid("Omni worker analysis unexpectedly loaded weights");
  return analysis;
}

function validateWorkerLoad(value, workerId) {
  const result = exactRecord(value, "Omni worker load", [
    "worker_id", "engine_id", "variant_id", "loaded", "stage_count", "weighted_runtime_qualified"
  ]);
  if (result.worker_id !== workerId || result.loaded !== true || result.weighted_runtime_qualified !== false) invalid("Omni worker load identity differs");
  identifier(result.engine_id, "Omni worker load.engine_id");
  identifier(result.variant_id, "Omni worker load.variant_id", VARIANT_ID);
  safeInteger(result.stage_count, "Omni worker load.stage_count", 1);
  return result;
}

function validateWorkerUnload(value, workerId) {
  const result = exactRecord(value, "Omni worker unload", ["worker_id", "unloaded", "replayed"]);
  if (result.worker_id !== workerId || result.unloaded !== true) invalid("Omni worker unload identity differs");
  booleanValue(result.replayed, "Omni worker unload.replayed");
  return result;
}

function validateWorkerLoras(value, workerId) {
  const result = exactRecord(value, "Omni ACE-Step LoRA state", ["worker_id", "loras"]);
  if (result.worker_id !== workerId || !Array.isArray(result.loras) || result.loras.length > 64) {
    invalid("Omni ACE-Step LoRA state identity or size differs");
  }
  result.loras.forEach((raw, index) => {
    const item = exactRecord(raw, `Omni ACE-Step LoRA[${index}]`, [
      "name", "multiplier", "adapter_file", "tier", "enables_mode"
    ]);
    identifier(item.name, `Omni ACE-Step LoRA[${index}].name`, ACE_LORA_NAME);
    finiteNumber(item.multiplier, `Omni ACE-Step LoRA[${index}].multiplier`, -2, 2);
    if (item.adapter_file !== null) identifier(item.adapter_file, `Omni ACE-Step LoRA[${index}].adapter_file`, ACE_LORA_ADAPTER);
    if (item.tier !== null) identifier(item.tier, `Omni ACE-Step LoRA[${index}].tier`, WORKER_ID);
    if (item.enables_mode !== null) identifier(item.enables_mode, `Omni ACE-Step LoRA[${index}].enables_mode`, WORKER_ID);
  });
  if (new Set(result.loras.map((item) => item.name)).size !== result.loras.length) invalid("Omni ACE-Step LoRA names are duplicated");
  return result;
}

function validateWorkerAbort(value, workerId, invocationId) {
  const optional = Object.hasOwn(record(value, "Omni worker abort"), "worker_response") ? ["worker_response"] : [];
  const result = exactRecord(value, "Omni worker abort", ["worker_id", "invocation_id", "abort_requested", ...optional]);
  if (result.worker_id !== workerId || result.invocation_id !== invocationId || result.abort_requested !== true) {
    invalid("Omni worker abort identity differs");
  }
  if (optional.length) record(result.worker_response, "Omni worker abort.worker_response");
  return result;
}

function validateWorkerStop(value, workerId) {
  const replayed = value?.replayed === true;
  const fields = replayed
    ? ["worker_id", "clean", "replayed", "survivor_pids", "resource_released"]
    : ["worker_id", "clean", "replayed", "survivor_pids", "process_clean", "lifecycle_clean", "lifecycle_error", "resource_released"];
  const result = exactRecord(value, "Omni worker stop", fields);
  if (result.worker_id !== workerId) invalid("Omni worker stop identity differs");
  for (const field of ["clean", "replayed", "resource_released"]) booleanValue(result[field], `Omni worker stop.${field}`);
  if (!Array.isArray(result.survivor_pids) || result.survivor_pids.length > 32) invalid("Omni worker stop survivor list exceeds its bound");
  result.survivor_pids.forEach((pid, index) => safeInteger(pid, `Omni worker stop.survivor_pids[${index}]`, 1));
  if (!replayed) {
    booleanValue(result.process_clean, "Omni worker stop.process_clean");
    booleanValue(result.lifecycle_clean, "Omni worker stop.lifecycle_clean");
    nullableText(result.lifecycle_error, "Omni worker stop.lifecycle_error", 1024);
  }
  return result;
}

function validateMiniMaxRuntimeStatus(value, name, { schemaVersion = false } = {}) {
  const base = [
    ...(schemaVersion ? ["schema_version"] : []),
    "engine", "content_installed", "license", "license_must_be_presented_before_use",
    "running", "model_loaded"
  ];
  const selected = record(value, name);
  if (schemaVersion && selected.schema_version !== 1) invalid(`${name}.schema_version is invalid`);
  if (
    selected.engine !== "minimax_music3" ||
    selected.license !== "MiniMax-Music3 Community License" ||
    selected.license_must_be_presented_before_use !== true
  ) invalid(`${name} identity differs`);
  booleanValue(selected.content_installed, `${name}.content_installed`);
  booleanValue(selected.running, `${name}.running`);
  booleanValue(selected.model_loaded, `${name}.model_loaded`);
  if (!selected.running) {
    exactRecord(selected, name, base);
    if (selected.model_loaded) invalid(`${name} cannot report a loaded stopped runtime`);
    return selected;
  }
  if (selected.status === "unavailable" || selected.status === "unloading") {
    exactRecord(selected, name, [...base, "status"]);
    if (selected.model_loaded) invalid(`${name} ${selected.status} runtime cannot report loaded weights`);
    return selected;
  }
  exactRecord(selected, name, [...base, "status", "device", "placement"]);
  if (selected.status !== "ready") invalid(`${name}.status is invalid`);
  if (selected.device !== null && typeof selected.device === "object") {
    const device = record(selected.device, `${name}.device`);
    booleanValue(device.available, `${name}.device.available`);
    exactRecord(device, `${name}.device`, device.available
      ? ["available", "logical_device", "uuid", "name", "free_mb", "total_mb"]
      : ["available"]);
    if (device.available) {
      if (device.logical_device !== "cuda:0") invalid(`${name}.device.logical_device is invalid`);
      boundedText(device.uuid, `${name}.device.uuid`, 128);
      boundedText(device.name, `${name}.device.name`, 256);
      safeInteger(device.total_mb, `${name}.device.total_mb`, 1);
      safeInteger(device.free_mb, `${name}.device.free_mb`, 0, device.total_mb);
    }
  } else if (selected.device !== null && typeof selected.device !== "boolean" && typeof selected.device !== "string") {
    invalid(`${name}.device is invalid`);
  }
  record(selected.placement, `${name}.placement`);
  return selected;
}

export function validateOmniCatalog(value) {
  const catalog = exactRecord(value, "Omni catalog", ["schema_version", "engines"]);
  if (catalog.schema_version !== 1 || !Array.isArray(catalog.engines) || catalog.engines.length < 1 || catalog.engines.length > MAX_ENGINES) {
    invalid("Omni catalog is invalid");
  }
  catalog.engines.forEach((item, index) => validateEngineRecord(item, `Omni catalog engine[${index}]`));
  const ids = catalog.engines.map((item) => item.definition.engine_id);
  if (new Set(ids).size !== ids.length || ids.some((id, index) => index > 0 && ids[index - 1] >= id)) {
    invalid("Omni catalog engine identities are not unique and sorted");
  }
  return catalog;
}

export function validateOmniSchema(value, expectedEngineId, expectedMode) {
  const base = [
    "schema_version", "engine_id", "mode", "streaming_supported", "type", "additionalProperties",
    "required", "properties", "private_base64_accepted", "private_paths_accepted"
  ];
  const schema = exactRecord(value, "Omni request schema", expectedMode === "generate_ranked" ? [...base, "application_composed"] : base);
  if (schema.schema_version !== 1 || schema.engine_id !== expectedEngineId || schema.mode !== expectedMode || schema.type !== "object") {
    invalid("Omni request schema identity is invalid");
  }
  booleanValue(schema.streaming_supported, "Omni request schema.streaming_supported");
  if (schema.additionalProperties !== false || schema.private_base64_accepted !== false || schema.private_paths_accepted !== false) {
    invalid("Omni request schema transport boundary is invalid");
  }
  if (expectedMode === "generate_ranked" && schema.application_composed !== true) invalid("Omni ranked schema ownership is invalid");
  const properties = record(schema.properties, "Omni request schema.properties");
  const required = uniqueTextArray(schema.required, "Omni request schema.required", 256, (item, name) => boundedText(item, name, 256));
  if (required.some((field) => !Object.hasOwn(properties, field)) || Object.keys(properties).length > 256) {
    invalid("Omni request schema required fields are invalid");
  }
  Object.entries(properties).forEach(([field, definition]) => {
    boundedText(field, "Omni request schema property", 256);
    record(definition, `Omni request schema.properties.${field}`);
  });
  return schema;
}

function validateArtifactIds(value, name) {
  return uniqueTextArray(value, name, MAX_ARTIFACTS, (item, field) => identifier(item, field, ARTIFACT_ID));
}

function validateOperationProjection(value, expectedOperationId = null, expectedEngineId = null) {
  const optional = ["worker_id", "mode", "streaming"].filter((field) => Object.hasOwn(value, field));
  const operation = exactRecord(value, "Omni operation", [
    "schema_version", "operation_id", "capability_id", "action", "engine_id", "state", "job_id", "result",
    "failure_code", "attempt", "artifact_ids", "revision", "created_at_ns", "updated_at_ns", ...optional
  ]);
  if (operation.schema_version !== 1 || operation.capability_id !== "omni.generate" || operation.action !== "generate") invalid("Omni operation contract is invalid");
  identifier(operation.operation_id, "Omni operation.operation_id", OPERATION_ID);
  identifier(operation.engine_id, "Omni operation.engine_id");
  if (expectedOperationId !== null && operation.operation_id !== expectedOperationId) invalid("Omni operation identity differs");
  if (expectedEngineId !== null && operation.engine_id !== expectedEngineId) invalid("Omni operation engine differs");
  enumValue(operation.state, "Omni operation.state", OPERATION_STATES);
  boundedText(operation.job_id, "Omni operation.job_id", 64);
  if (operation.result !== null) record(operation.result, "Omni operation.result");
  nullableText(operation.failure_code, "Omni operation.failure_code", 256);
  if (operation.attempt !== 1) invalid("Omni operation.attempt is invalid");
  validateArtifactIds(operation.artifact_ids, "Omni operation.artifact_ids");
  safeInteger(operation.revision, "Omni operation.revision", 1);
  integer(operation.created_at_ns, "Omni operation.created_at_ns", 1);
  integer(operation.updated_at_ns, "Omni operation.updated_at_ns", operation.created_at_ns);
  if (Object.hasOwn(operation, "worker_id")) identifier(operation.worker_id, "Omni operation.worker_id", WORKER_ID);
  if (Object.hasOwn(operation, "mode")) identifier(operation.mode, "Omni operation.mode", WORKER_ID);
  if (Object.hasOwn(operation, "streaming")) booleanValue(operation.streaming, "Omni operation.streaming");
  return operation;
}

function validateDryRun(value, expectedEngineId, expectedWorkerId, expectedMode, expectedScorer) {
  const minimax = expectedEngineId === "minimax_music3";
  const ranked = expectedMode === "generate_ranked";
  const fields = minimax
    ? ["status", "engine_id", "request_summary", "runtime_ready", "loads_weights", "starts_process", "executes_generation"]
    : ["status", "engine_id", "worker_id", "mode", "streaming", "timeout_seconds", ...(ranked ? ["n_requested"] : []), "input_artifact_ids", "worker_loaded", "loads_weights", "starts_process", "executes_generation", "private_base64_exposed", "weighted_runtime_qualified"];
  if (ranked && expectedEngineId === "ace_step") fields.push("score_worker_id", "scorer_loaded");
  const result = exactRecord(value, "Omni dry-run", fields);
  if (ranked && expectedEngineId === "ace_step") {
    identifier(result.score_worker_id, "Omni scoring worker", WORKER_ID);
    if (result.score_worker_id !== expectedScorer) invalid("Omni scoring worker identity differs");
    booleanValue(result.scorer_loaded, "Omni scorer_loaded");
  }
  if (result.status !== "planned" || result.engine_id !== expectedEngineId || result.loads_weights !== false || result.starts_process !== false || result.executes_generation !== false) {
    invalid("Omni dry-run truth is invalid");
  }
  if (minimax) {
    const summary = exactRecord(result.request_summary, "Omni dry-run request_summary", ["prompt_chars", "lyrics_chars", "duration_s", "seed"]);
    safeInteger(summary.prompt_chars, "Omni dry-run prompt_chars", 1, 32000);
    safeInteger(summary.lyrics_chars, "Omni dry-run lyrics_chars", 1, 32000);
    finiteNumber(summary.duration_s, "Omni dry-run duration_s", 1, 360);
    safeInteger(summary.seed, "Omni dry-run seed", 0);
    booleanValue(result.runtime_ready, "Omni dry-run runtime_ready");
  } else {
    if (result.worker_id !== expectedWorkerId || result.mode !== expectedMode) invalid("Omni dry-run worker identity differs");
    booleanValue(result.streaming, "Omni dry-run streaming");
    finiteNumber(result.timeout_seconds, "Omni dry-run timeout_seconds", 0.001, 7200);
    if (ranked) safeInteger(result.n_requested, "Omni dry-run n_requested", 1, 16);
    validateArtifactIds(result.input_artifact_ids, "Omni dry-run input_artifact_ids");
    for (const field of ["worker_loaded", "private_base64_exposed", "weighted_runtime_qualified"]) booleanValue(result[field], `Omni dry-run ${field}`);
    if (result.private_base64_exposed !== false) invalid("Omni dry-run private transport boundary is invalid");
  }
  return result;
}

function validateGenerationResult(value, expectedOperationId, expectedEngineId, expectedScorer) {
  const result = record(value, "Omni generation result");
  if (Object.hasOwn(result, "capability_id")) return validateOperationProjection(result, expectedOperationId, expectedEngineId);
  if (result.operation_id !== expectedOperationId || result.engine_id !== expectedEngineId) {
    invalid("Omni generation result identity differs");
  }
  if (result.private_fields_redacted !== true) invalid("Omni generation result redaction truth is invalid");
  if (expectedEngineId === "minimax_music3") {
    exactRecord(result, "MiniMax generation result", [
      "operation_id", "engine_id", "job_id", "artifact", "artifact_reference", "generation",
      "private_fields_redacted", "technical_validation", "perceptual_review"
    ]);
    identifier(result.artifact?.artifact_id, "MiniMax artifact_id", ARTIFACT_ID);
  } else if (result.mode === "generate_ranked") {
    if (result.schema_version !== 1) invalid("Ranked Omni generation schema_version is invalid");
    exactRecord(result, "Ranked Omni generation result", [
      "schema_version", "operation_id", "engine_id", "worker_id", "mode", "job_id", "stage", "n_requested",
      "n_completed", "requested_seed", "seed_strategy", "cancelled", "scoring_failed", "generation_failure_count",
      "candidates", "private_fields_redacted", "weighted_runtime_qualified",
      ...(expectedEngineId === "ace_step" ? ["score_worker_id"] : [])
    ]);
    if (expectedEngineId === "ace_step") {
      identifier(result.score_worker_id, "Ranked Omni scoring worker", WORKER_ID);
      if (result.score_worker_id !== expectedScorer) invalid("Ranked Omni scoring worker identity differs");
    }
    if (!Array.isArray(result.candidates) || result.candidates.length > 16) invalid("Ranked Omni candidates are invalid");
    safeInteger(result.n_requested, "Ranked Omni n_requested", 1, 16);
    safeInteger(result.n_completed, "Ranked Omni n_completed", 0, result.n_requested);
  } else {
    if (result.schema_version !== 1) invalid("Generic Omni generation schema_version is invalid");
    exactRecord(result, "Generic Omni generation result", [
      "schema_version", "operation_id", "engine_id", "worker_id", "mode", "job_id", "artifacts",
      "artifact_references", "output", "private_fields_redacted", "weighted_runtime_qualified",
      ...["input_artifact_references", "artifact_technical_facts"].filter(field => Object.hasOwn(result, field))
    ]);
    if (!Array.isArray(result.artifacts) || result.artifacts.length > MAX_ARTIFACTS) invalid("Generic Omni artifacts are invalid");
    result.artifacts.forEach((item, index) => identifier(item?.artifact_id, `Generic Omni artifact[${index}].artifact_id`, ARTIFACT_ID));
    if (!Array.isArray(result.artifact_references) || result.artifact_references.length > MAX_ARTIFACTS) invalid("Generic Omni artifact references are invalid");
    if (Object.hasOwn(result, "input_artifact_references")) {
      const inputs = result.input_artifact_references;
      if (!Array.isArray(inputs) || inputs.length > MAX_ARTIFACTS) invalid("Generic Omni input references are invalid");
      inputs.forEach((item, index) => {
        record(item, "Generic Omni input reference");
        identifier(item.artifact_id, "Generic Omni input artifact", ARTIFACT_ID);
        if (item.owner_kind !== "operation" || item.owner_id !== expectedOperationId || item.purpose !== "omni-input" ||
            item.reference_id !== `omni:${expectedOperationId}:input:${index + 1}`) invalid("Generic Omni input reference identity differs");
      });
    }
    if (Object.hasOwn(result, "artifact_technical_facts")) {
      const facts = record(result.artifact_technical_facts, "Generic Omni technical facts");
      if (Object.keys(facts).length > MAX_ARTIFACTS) invalid("Generic Omni technical facts exceed limit");
      Object.entries(facts).forEach(([id, value]) => {
        identifier(id, "Generic Omni facts artifact", ARTIFACT_ID);
        if (!result.artifacts.some(item => item.artifact_id === id)) invalid("Generic Omni facts artifact is absent");
        record(value, "Generic Omni artifact facts");
      });
    }
    record(result.output, "Generic Omni output");
  }
  return result;
}

function checkedResponse(result, validate, message) {
  try {
    return validate(result);
  } catch (cause) {
    if (!(cause instanceof OmniProjectionError)) throw cause;
    throw new OmniClientError(message, { cause });
  }
}

function requestOptions(body, timeoutMs, signal) {
  return { method: "POST", body, timeoutMs, signal: optionalSignal(signal) };
}

function genericFields(engineId, { workerId, mode, request, streaming, timeoutSeconds }) {
  const body = {
    engine_id: inputIdentifier(engineId, "engineId"),
    worker_id: inputIdentifier(workerId, "workerId", WORKER_ID),
    mode: inputIdentifier(mode, "mode", WORKER_ID),
    request: requestObject(request),
    streaming
  };
  if (typeof streaming !== "boolean") throw new TypeError("streaming must be boolean");
  if (timeoutSeconds !== null) {
    if (typeof timeoutSeconds !== "number" || !Number.isFinite(timeoutSeconds) || timeoutSeconds <= 0 || timeoutSeconds > 7200) {
      throw new RangeError("timeoutSeconds must be within (0, 7200]");
    }
    body.timeout_seconds = timeoutSeconds;
  }
  return body;
}

export class OmniClient {
  constructor(applicationClient, { requestTimeoutMs = DEFAULT_TIMEOUT_MS, effectTimeoutMs = DEFAULT_EFFECT_TIMEOUT_MS } = {}) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") throw new TypeError("applicationClient must provide invoke()");
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = requestTimeout(requestTimeoutMs, "requestTimeoutMs");
    this._effectTimeoutMs = requestTimeout(effectTimeoutMs, "effectTimeoutMs");
  }

  async catalog({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({ action: "catalog" }, this._requestTimeoutMs, signal));
    return checkedResponse(result, validateOmniCatalog, "Omni catalog response is invalid");
  }

  async engine(engineId, { signal = null } = {}) {
    const selected = inputIdentifier(engineId, "engineId");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({ action: "engine", engine_id: selected }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const recordValue = validateEngineRecord(value, "Omni engine");
      if (recordValue.definition.engine_id !== selected) invalid("Omni engine response identity differs");
      return recordValue;
    }, "Omni engine response is invalid");
  }

  async workers({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(
      MANAGE_PATH,
      requestOptions({ action: "worker_list" }, this._requestTimeoutMs, signal)
    );
    return checkedResponse(result, (value) => {
      const projection = exactRecord(value, "Omni worker list", [
        "schema_version", "workers", "maximum_workers", "private_port_range"
      ]);
      if (projection.schema_version !== 1 || projection.maximum_workers !== 32) invalid("Omni worker-list limits are invalid");
      if (!Array.isArray(projection.private_port_range) || projection.private_port_range.length !== 2) invalid("Omni private port range is invalid");
      projection.private_port_range.forEach((port, index) => safeInteger(port, `Omni private port range[${index}]`, 1, 65535));
      if (projection.private_port_range[0] !== 18400 || projection.private_port_range[1] !== 18463) invalid("Omni private port range differs");
      if (!Array.isArray(projection.workers) || projection.workers.length > projection.maximum_workers) invalid("Omni worker list exceeds its bound");
      projection.workers.forEach((item, index) => validateGenericWorkerStatus(item, `Omni worker[${index}]`));
      const identities = projection.workers.map((item) => item.worker_id);
      if (new Set(identities).size !== identities.length) invalid("Omni worker identities are duplicated");
      return projection;
    }, "Omni worker-list response is invalid");
  }

  async workerStatus(workerId, { signal = null } = {}) {
    const selected = inputIdentifier(workerId, "workerId", WORKER_ID);
    const result = await this._applicationClient.invoke(
      MANAGE_PATH,
      requestOptions({ action: "worker_status", worker_id: selected }, this._requestTimeoutMs, signal)
    );
    return checkedResponse(result, (value) => {
      const worker = validateGenericWorkerStatus(value);
      if (worker.worker_id !== selected) invalid("Omni worker status identity differs");
      return worker;
    }, "Omni worker-status response is invalid");
  }

  async assets(engineId, { signal = null } = {}) {
    const engine = inputIdentifier(engineId, "engineId");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({ action: "asset_list", engine_id: engine }, this._requestTimeoutMs, signal));
    return checkedResponse(result, value => {
      record(value, "Omni assets");
      if (value.engine_id !== engine || !Array.isArray(value.assets) || value.assets.length > 96 || !Array.isArray(value.available) || value.available.length > 512 || !Array.isArray(value.kinds)) invalid("Omni asset inventory is invalid");
      return value;
    }, "Omni asset inventory is invalid");
  }

  async registerAsset(engineId, request, { dryRun = true, signal = null } = {}) {
    const engine = inputIdentifier(engineId, "engineId");
    const body = { ...requestObject(request), action: "asset_register", engine_id: engine, dry_run: dryRun };
    if (!dryRun) body.confirmation = `register-asset:${engine}:${body.kind}:${body.name}`;
    return checkedResponse(await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._effectTimeoutMs, signal)), value => {
      record(value, "Omni asset registration");
      if (!value.asset || value.asset.engine_id !== engine || value.asset.kind !== body.kind || value.asset.name !== body.name || value.status !== (dryRun ? "planned" : "registered")) invalid("Omni asset registration identity differs");
      return value;
    }, "Omni asset registration is invalid");
  }

  async removeAsset(engineId, kind, name, { signal = null } = {}) {
    const engine = inputIdentifier(engineId, "engineId");
    const body = { action: "asset_remove", engine_id: engine, kind, name, confirmation: `remove-asset:${engine}:${kind}:${name}` };
    return checkedResponse(await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._effectTimeoutMs, signal)), value => {
      record(value, "Omni asset removal");
      if (value.identity !== `custom:${name}` || value.removed !== true || value.downloaded_files_retained !== true) invalid("Omni asset removal identity differs");
      return value;
    }, "Omni asset removal is invalid");
  }

  async analyzeWorkerStart({ engineId, variantId = null, placement = null, signal = null } = {}) {
    const selectedEngine = inputIdentifier(engineId, "engineId");
    const body = { action: "analyze", engine_id: selectedEngine };
    if (variantId !== null) body.variant_id = inputIdentifier(variantId, "variantId", VARIANT_ID);
    if (placement !== null) body.placement = requestObject(placement, "placement");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkerAnalysis(value, selectedEngine), "Omni worker-start analysis is invalid");
  }

  async startWorker({
    engineId,
    instanceId,
    variantId = null,
    port = null,
    placement = null,
    precision = "auto",
    trustRemoteCode = false,
    loraAsset = null,
    confirmation = null,
    signal = null
  } = {}) {
    const selectedEngine = inputIdentifier(engineId, "engineId");
    const selectedInstance = inputIdentifier(instanceId, "instanceId", WORKER_ID);
    if (!PRECISIONS.has(precision)) throw new TypeError("precision is unsupported");
    if (typeof trustRemoteCode !== "boolean") throw new TypeError("trustRemoteCode must be boolean");
    if (trustRemoteCode && confirmation !== `trust-remote-code:${selectedEngine}:${selectedInstance}`) {
      throw new TypeError("remote-code confirmation is invalid");
    }
    const body = {
      action: "worker_start",
      engine_id: selectedEngine,
      instance_id: selectedInstance,
      precision,
      trust_remote_code: trustRemoteCode
    };
    if (variantId !== null) body.variant_id = inputIdentifier(variantId, "variantId", VARIANT_ID);
    if (loraAsset !== null) body.lora_asset = inputIdentifier(loraAsset, "loraAsset", /^custom:[a-z0-9][a-z0-9._-]{0,63}$/);
    if (port !== null) {
      if (!Number.isSafeInteger(port) || port < 1 || port > 65535) throw new RangeError("port is invalid");
      body.port = port;
    }
    if (placement !== null) body.placement = requestObject(placement, "placement");
    if (trustRemoteCode) body.confirmation = confirmation;
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "Omni worker start", ["schema_version", "action", "worker", "worker_start_analysis"]);
      if (outcome.schema_version !== 1 || outcome.action !== "worker_start") invalid("Omni worker-start contract is invalid");
      const worker = validateGenericWorkerStatus(outcome.worker, "Omni started worker");
      if (worker.engine_id !== selectedEngine || worker.instance_id !== selectedInstance) invalid("Omni started worker identity differs");
      validateWorkerAnalysis(outcome.worker_start_analysis, selectedEngine);
      return outcome;
    }, "Omni worker-start response is invalid");
  }

  async loadWorker(workerId, { request = {}, confirmation, signal = null } = {}) {
    const selected = inputIdentifier(workerId, "workerId", WORKER_ID);
    if (confirmation !== `load:${selected}`) throw new TypeError("worker load confirmation is invalid");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "worker_load", worker_id: selected, request: requestObject(request), confirmation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkerLoad(value, selected), "Omni worker-load response is invalid");
  }

  async workerLoras(workerId, { signal = null } = {}) {
    const selected = inputIdentifier(workerId, "workerId", WORKER_ID);
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "worker_lora_list", worker_id: selected
    }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkerLoras(value, selected), "Omni ACE-Step LoRA-list response is invalid");
  }

  async attachWorkerLora(workerId, {
    name,
    multiplier = 1,
    adapterFile = null,
    confirmation,
    signal = null
  } = {}) {
    const selected = inputIdentifier(workerId, "workerId", WORKER_ID);
    const selectedName = inputIdentifier(name, "name", ACE_LORA_NAME);
    if (typeof multiplier !== "number" || !Number.isFinite(multiplier) || multiplier < -2 || multiplier > 2) {
      throw new RangeError("multiplier must be within [-2, 2]");
    }
    const selectedAdapter = adapterFile === null || adapterFile === ""
      ? null
      : inputIdentifier(adapterFile, "adapterFile", ACE_LORA_ADAPTER);
    if (confirmation !== `attach-lora:${selected}:${selectedName}`) throw new TypeError("LoRA attachment confirmation is invalid");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "worker_lora_attach",
      worker_id: selected,
      name: selectedName,
      multiplier,
      adapter_file: selectedAdapter,
      confirmation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkerLoras(value, selected), "Omni ACE-Step LoRA-attach response is invalid");
  }

  async detachWorkerLora(workerId, { name, confirmation, signal = null } = {}) {
    const selected = inputIdentifier(workerId, "workerId", WORKER_ID);
    const selectedName = inputIdentifier(name, "name", ACE_LORA_NAME);
    if (confirmation !== `detach-lora:${selected}:${selectedName}`) throw new TypeError("LoRA detachment confirmation is invalid");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "worker_lora_detach", worker_id: selected, name: selectedName, confirmation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkerLoras(value, selected), "Omni ACE-Step LoRA-detach response is invalid");
  }

  async abortWorker(workerId, invocationId, { signal = null } = {}) {
    const selected = inputIdentifier(workerId, "workerId", WORKER_ID);
    const invocation = inputIdentifier(invocationId, "invocationId", INVOCATION_ID);
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "worker_abort", worker_id: selected, invocation_id: invocation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkerAbort(value, selected, invocation), "Omni worker-abort response is invalid");
  }

  async unloadWorker(workerId, { confirmation, signal = null } = {}) {
    const selected = inputIdentifier(workerId, "workerId", WORKER_ID);
    if (confirmation !== `unload:${selected}`) throw new TypeError("worker unload confirmation is invalid");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "worker_unload", worker_id: selected, confirmation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkerUnload(value, selected), "Omni worker-unload response is invalid");
  }

  async stopWorker(workerId, { confirmation, signal = null } = {}) {
    const selected = inputIdentifier(workerId, "workerId", WORKER_ID);
    if (confirmation !== `stop:${selected}`) throw new TypeError("worker stop confirmation is invalid");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "worker_stop", worker_id: selected, confirmation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkerStop(value, selected), "Omni worker-stop response is invalid");
  }

  async miniMaxRuntimeStatus({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "runtime_status", engine_id: "minimax_music3"
    }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateMiniMaxRuntimeStatus(
      value, "MiniMax runtime status", { schemaVersion: true }
    ), "MiniMax runtime-status response is invalid");
  }

  async loadMiniMax({ request = {}, signal = null } = {}) {
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "load", engine_id: "minimax_music3", request: requestObject(request)
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "MiniMax runtime load", ["schema_version", "engine_id", "action", "runtime", "status"]);
      if (outcome.schema_version !== 1 || outcome.engine_id !== "minimax_music3" || outcome.action !== "load") invalid("MiniMax runtime-load identity differs");
      record(outcome.runtime, "MiniMax runtime load.runtime");
      validateMiniMaxRuntimeStatus(outcome.status, "MiniMax runtime load.status");
      return outcome;
    }, "MiniMax runtime-load response is invalid");
  }

  async unloadMiniMax({ confirmation, signal = null } = {}) {
    if (confirmation !== "unload:minimax_music3") throw new TypeError("MiniMax unload confirmation is invalid");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "unload", engine_id: "minimax_music3", confirmation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "MiniMax runtime unload", ["schema_version", "engine_id", "action", "runtime", "status"]);
      if (outcome.schema_version !== 1 || outcome.engine_id !== "minimax_music3" || outcome.action !== "unload") invalid("MiniMax runtime-unload identity differs");
      record(outcome.runtime, "MiniMax runtime unload.runtime");
      validateMiniMaxRuntimeStatus(outcome.status, "MiniMax runtime unload.status");
      return outcome;
    }, "MiniMax runtime-unload response is invalid");
  }

  async schema(engineId, mode, { workerId = null, signal = null } = {}) {
    const selectedEngine = inputIdentifier(engineId, "engineId");
    const selectedMode = inputIdentifier(mode, "mode", WORKER_ID);
    const body = { action: "schema", engine_id: selectedEngine, mode: selectedMode };
    if (workerId !== null) {
      if (selectedEngine !== "audio_lab") throw new TypeError("Worker-specific schemas require Audio Lab");
      body.worker_id = inputIdentifier(workerId, "workerId", WORKER_ID);
    }
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateOmniSchema(value, selectedEngine, selectedMode), "Omni request schema response is invalid");
  }

  async status(engineId, { workerId = null, signal = null } = {}) {
    const selectedEngine = inputIdentifier(engineId, "engineId");
    const body = { action: "status", engine_id: selectedEngine };
    if (selectedEngine !== "minimax_music3") body.worker_id = inputIdentifier(workerId, "workerId", WORKER_ID);
    else if (workerId !== null) throw new TypeError("workerId is not accepted for MiniMax status");
    const result = await this._applicationClient.invoke(GENERATE_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const status = record(value, "Omni status");
      if (status.schema_version !== 1) invalid("Omni status schema_version is invalid");
      if (selectedEngine === "minimax_music3") {
        if (status.engine !== selectedEngine || typeof status.running !== "boolean" || typeof status.model_loaded !== "boolean") invalid("MiniMax status identity is invalid");
      } else {
        exactRecord(status, "Generic Omni status", ["schema_version", "engine_id", "worker", "weighted_runtime_qualified"]);
        if (status.engine_id !== selectedEngine || status.worker?.worker_id !== workerId || status.worker?.engine_id !== selectedEngine) invalid("Generic Omni status identity differs");
        booleanValue(status.weighted_runtime_qualified, "Generic Omni weighted_runtime_qualified");
      }
      return status;
    }, "Omni status response is invalid");
  }

  async dryRun({ engineId, workerId = null, mode = null, request, streaming = false, timeoutSeconds = null, signal = null }) {
    const selectedEngine = inputIdentifier(engineId, "engineId");
    let body;
    if (selectedEngine === "minimax_music3") {
      if (workerId !== null || mode !== null || streaming !== false || timeoutSeconds !== null) throw new TypeError("MiniMax dry-run does not accept generic worker options");
      body = { action: "dry_run", engine_id: selectedEngine, request: requestObject(request) };
    } else {
      body = { action: "dry_run", ...genericFields(selectedEngine, { workerId, mode, request, streaming, timeoutSeconds }) };
    }
    const result = await this._applicationClient.invoke(GENERATE_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateDryRun(value, selectedEngine, workerId, mode, request?.score_worker_id), "Omni dry-run response is invalid");
  }

  async generate({ engineId, operationId, idempotencyKey, workerId = null, mode = null, request, streaming = false, timeoutSeconds = null, signal = null }) {
    const selectedEngine = inputIdentifier(engineId, "engineId");
    const selectedOperation = inputIdentifier(operationId, "operationId", OPERATION_ID);
    const key = inputText(idempotencyKey, "idempotencyKey", 256);
    let body;
    if (selectedEngine === "minimax_music3") {
      if (workerId !== null || mode !== null || streaming !== false || timeoutSeconds !== null) throw new TypeError("MiniMax generation does not accept generic worker options");
      body = { action: "generate", engine_id: selectedEngine, operation_id: selectedOperation, idempotency_key: key, request: requestObject(request) };
    } else {
      body = {
        action: "generate",
        ...genericFields(selectedEngine, { workerId, mode, request, streaming, timeoutSeconds }),
        operation_id: selectedOperation,
        idempotency_key: key
      };
    }
    const result = await this._applicationClient.invoke(GENERATE_PATH, requestOptions(body, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateGenerationResult(value, selectedOperation, selectedEngine, request?.score_worker_id), "Omni generation response is invalid");
  }

  async operation(operationId, { signal = null } = {}) {
    const selected = inputIdentifier(operationId, "operationId", OPERATION_ID);
    const result = await this._applicationClient.invoke(GENERATE_PATH, requestOptions({ action: "operation", operation_id: selected }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateOperationProjection(value, selected), "Omni operation response is invalid");
  }

  async recover(operationId, { signal = null } = {}) {
    const selected = inputIdentifier(operationId, "operationId", OPERATION_ID);
    const result = await this._applicationClient.invoke(GENERATE_PATH, requestOptions({ action: "recover", operation_id: selected }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const candidate = record(value, "Omni recovery result");
      if (Object.hasOwn(candidate, "capability_id")) return validateOperationProjection(candidate, selected);
      if (candidate.operation_id !== selected) invalid("Omni recovery result identity differs");
      return candidate;
    }, "Omni recovery response is invalid");
  }

  async cancel(operationId, engineId, { signal = null } = {}) {
    const selectedOperation = inputIdentifier(operationId, "operationId", OPERATION_ID);
    const selectedEngine = inputIdentifier(engineId, "engineId");
    const result = await this._applicationClient.invoke(GENERATE_PATH, requestOptions({ action: "cancel", operation_id: selectedOperation, engine_id: selectedEngine }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "Omni cancellation", ["operation", "runtime"]);
      validateOperationProjection(outcome.operation, selectedOperation, selectedEngine);
      if (outcome.runtime !== null) record(outcome.runtime, "Omni cancellation.runtime");
      return outcome;
    }, "Omni cancellation response is invalid");
  }
}
