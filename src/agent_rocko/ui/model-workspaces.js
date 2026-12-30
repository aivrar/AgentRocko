"use strict";
import {errorState} from "./ui-states.js";

import { createLMStudioRenderer } from "./lm-studio-workspace.js";
import { createEndpointSettingsRenderer } from "./endpoint-settings.js";
import { createFirstConnectionRenderer } from "./first-connection.js";
import { readSetupHardware } from "./setup-hardware.js";
import { createOnDemandSetup } from "./on-demand-setup.js";

const MODEL_CATALOG_PATH = "/models/catalog";
const MODEL_FLEET_PATH = "/models/fleet";
const MODEL_INFERENCE_PATH = "/models/inference";
const MODEL_HUB_PATH = "/models/hub";
const MODEL_HUB_ACTIONS_PATH = "/models/hub/actions";
const MODEL_CATALOG_CAPABILITY_ID = "models.catalog";
const TEAM_ADOPTION_STORAGE_KEY = "agent-rocko.models.last-inference-team-adoption-id";
const READ_TIMEOUT_MS = 10_000;
// Remote metadata uses an existing twenty-second HTTP read; allow it to finish.
const HUB_REMOTE_READ_TIMEOUT_MS = 30_000;
// Match the bounded native cold-start allowance; other effects remain shorter.
const MODEL_LOAD_TIMEOUT_MS = 30 * 60 * 1000;
// Explicit integrity review can read large split models in full at the admitted
// I/O rate. Ordinary metadata/status reads keep their shorter deadlines.
const LOAD_REVIEW_TIMEOUT_MS = MODEL_LOAD_TIMEOUT_MS;
const EFFECT_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_RESPONSE_BYTES = 8 * 1024 * 1024;
const MAX_MODELS = 129;
const MAX_PRESETS = 64;
const MAX_MANAGED_ROUTES = 64;
const MAX_AGGREGATE_ROUTES = 1024; // Fleet status and team catalog use the same backend bound.
const FLEET_OVERVIEW_ROWS = 100;
const MAX_WORKERS = 100;
const MAX_COMPONENTS = 512;
const MAX_HUB_MODELS = 50;
const MAX_HUB_FILES = 20_000;
const MAX_HUB_DOWNLOADS = 512;
const MAX_TEAM_SPECS = 64;
const MAX_TEAM_ROLE_GROUPS = 16;
const MAX_TEAM_SEATS = 64;
const MAX_MESSAGE_CHARS = 256 * 1024;
const MAX_MODEL_CONTENT_CHARS = 1024 * 1024;
const MAX_TOOLS_BYTES = 256 * 1024;
const MAX_TOOL_CALLS = 32;
const MAX_TOOL_SCHEMA_BYTES = 64 * 1024;
const PRIVATE_PORT_MIN = 18_500;
const PRIVATE_PORT_MAX = 18_563;
const MIB = 1024 * 1024;

const IDENTIFIER = /^[a-z0-9][a-z0-9._-]{0,95}$/;
const ROUTE_REF = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const SERVED_MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const HF_REPOSITORY_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const HF_FILENAME = /^(?!\.)(?!.*(?:^|\/)\.\.?(?:\/|$))[A-Za-z0-9][A-Za-z0-9._+@/-]{0,1023}$/;
const GPU_ID = /^(?:GPU|MIG)-[A-Za-z0-9._:-]{4,120}$/;
const SAFE_OPTION = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
const MODEL_OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/;
const MODEL_TOOL_NAME = /^[A-Za-z0-9_-]{1,64}$/;
const TEAM_NAME = /^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$/;
const TEAM_SPEC_REF = /^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,255}$/;
// Preserve ordinary tab/newline/carriage-return text used by prompts and model
// output while rejecting the remaining C0/C1 control range.
const CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/u;

const ROLE_KINDS = Object.freeze([
  "orchestrator", "planner", "worker", "coder", "researcher",
  "reviewer", "browser", "media", "auxiliary", "verification"
]);
const VLLM_DTYPES = Object.freeze(["auto", "half", "float16", "bfloat16", "float", "float32"]);
const VLLM_QUANTIZATIONS = Object.freeze([
  "", "aqlm", "awq", "awq_marlin", "bitsandbytes", "compressed-tensors",
  "deepspeedfp", "experts_int8", "fp8", "fp8_e4m3", "fp8_e5m2", "gptq",
  "gptq_marlin", "gptq_marlin_24", "hqq", "modelopt", "modelopt_fp4"
]);
const VLLM_KV_DTYPES = Object.freeze([
  "", "auto", "float16", "bfloat16", "fp8", "fp8_ds_mla", "fp8_e4m3", "fp8_e5m2", "fp8_inc",
  "fp8_per_token_head", "int8_per_token_head", "nvfp4",
  "turboquant_k8v4", "turboquant_4bit_nc", "turboquant_k3v4_nc", "turboquant_3bit_nc"
]);
const SGLANG_QUANTIZATIONS = Object.freeze([
  "", "awq", "fp8", "mxfp8", "gptq", "gptq_marlin", "awq_marlin", "bitsandbytes",
  "modelopt", "modelopt_fp8", "modelopt_fp4", "nvfp4_online", "modelopt_mixed",
  "petit_nvfp4", "w8a8_int8", "w8a8_fp8", "moe_wna16", "w4afp8", "mxfp4",
  "auto-round", "auto-round-int8", "compressed-tensors", "modelslim", "mxfp_w4a8",
  "quark", "quark_int4fp8_moe", "quark_mxfp4", "unquant", "humming"
]);
const SGLANG_KV_DTYPES = Object.freeze(["auto", "fp8_e5m2", "fp8_e4m3", "mxfp8", "bf16", "bfloat16", "nvfp4", "fp4_mx_block16"]);
const LLAMA_KV_DTYPES = Object.freeze(["", "f16", "q8_0", "q4_0", "iq4_nl"]);
const BUUN_KV_DTYPES = Object.freeze([...LLAMA_KV_DTYPES, "turbo8", "turbo4", "turbo3", "turbo2", "turbo3_tcq", "turbo2_tcq", "turbo1_tcq", "vbr"]);
const ROTOR_KV_DTYPES = Object.freeze([...LLAMA_KV_DTYPES, "turbo4", "turbo3", "turbo2", "planar3", "planar4", "iso3", "iso4"]);
const BUUN_KV_LABELS = Object.freeze({ turbo8: "TurboQuant 8", turbo4: "TurboQuant 4", turbo3: "TurboQuant 3", turbo2: "TurboQuant 2", turbo3_tcq: "TCQ 3", turbo2_tcq: "TCQ 2", turbo1_tcq: "TCQ 1", vbr: "VBR (adaptive)" });
const LLAMA_BATCH_SIZES = Object.freeze([
  "64", "96", "128", "192", "256", "384", "512", "768",
  "1024", "1536", "2048", "3072", "4096", "8192"
]);
function llamaCacheTypes(build) {
  if (build === "buun") return BUUN_KV_DTYPES;
  if (build === "rotor") return ROTOR_KV_DTYPES;
  if (build === "llamampere") return [...LLAMA_KV_DTYPES, "sjkvarn4"];
  if (build === "beellama") return [...LLAMA_KV_DTYPES, "kvarn4", "kvarn5"];
  return LLAMA_KV_DTYPES;
}
const NATIVE_OPTION_BUILDS = ["llamampere", "beellama", "ik", "expert-cache"];
const STRATA_RECIPE = Object.freeze({
  repositoryId: "ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF",
  revision: "ed59f92082b1e93c0e96d60a8b11aab089b52f09",
  hubFilename: "IQ2_XS/Qwen3.8-Flash-Next-GSQ-RCO-IQ2_XS-00001-of-00002.gguf",
  hubSha256: "92cee27ae5bbadcd732416a0f7a7f0acc092399dbbe8f5a5efa707c2ec0a49d7",
  companionFilename: "IQ2_XS/Qwen3.8-Flash-Next-GSQ-RCO-IQ2_XS-00002-of-00002.gguf",
  companionSha256: "316b46f3a2dbd68c900f43136ab9449f9dcc3725dfd8c794847c204bc161e113",
  strataDraftRepository: "SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF",
  strataDraftRevision: "eec4e10a2c29b440a2ae85591fa11569ce752963",
  strataDraftFilename: "mtp-q2_0.gguf",
  strataDraftSha256: "a22206a4d74eafbf31063a84610292535fb3b49af9a339963817fd04aed81e4d"
});

const PRESET_RUNTIME = Object.freeze({
  "local.strata": Object.freeze({ engine: "strata", runtimeBuild: "strata", gpuPolicy: "required" }),
  "local.strata-qwen36": Object.freeze({ engine: "strata", runtimeBuild: "strata", gpuPolicy: "required" }),
  "local.tqllm": Object.freeze({ engine: "tqllm", runtimeBuild: "tqllm", gpuPolicy: "required" }),
  "local.magnitude": Object.freeze({ engine: "magnitude", runtimeBuild: "magnitude", gpuPolicy: "required" }),
  "local.llama-cpp-stock-next": Object.freeze({ engine: "llama_cpp", runtimeBuild: "stock", gpuPolicy: "required" }),
  "local.llamampere": Object.freeze({ engine: "llama_cpp", runtimeBuild: "llamampere", gpuPolicy: "required" }),
  "local.beellama": Object.freeze({ engine: "llama_cpp", runtimeBuild: "beellama", gpuPolicy: "required" }),
  "local.ik-llama": Object.freeze({ engine: "llama_cpp", runtimeBuild: "ik", gpuPolicy: "required" }),
  "local.llama-cpp-expert-cache": Object.freeze({ engine: "llama_cpp", runtimeBuild: "expert-cache", gpuPolicy: "required" }),
  "local.exllamav3": Object.freeze({ engine: "exllamav3", runtimeBuild: "exllamav3", gpuPolicy: "required" }),
  "local.ninfer-3090": Object.freeze({ engine: "ninfer", runtimeBuild: "ninfer", gpuPolicy: "required" }),
  "local.hyperqwen": Object.freeze({ engine: "vllm", runtimeBuild: "hyperqwen", gpuPolicy: "required" }),
  "local.sglang-throughput": Object.freeze({ engine: "sglang", runtimeBuild: "sglang", gpuPolicy: "required" }),
  "local.vllm-isolated": Object.freeze({ engine: "vllm", runtimeBuild: "vllm", gpuPolicy: "required" }),
  "local.vllm-throughput": Object.freeze({ engine: "vllm", runtimeBuild: "vllm", gpuPolicy: "required" }),
  "local.llama-cpp-stock": Object.freeze({ engine: "llama_cpp", runtimeBuild: "stock", gpuPolicy: "forbidden" }),
  "local.llama-cpp-stock-cuda": Object.freeze({ engine: "llama_cpp", runtimeBuild: "stock", gpuPolicy: "optional" }),
  "local.llama-cpp-buun": Object.freeze({ engine: "llama_cpp", runtimeBuild: "buun", gpuPolicy: "optional" }),
  "local.llama-cpp-rotor": Object.freeze({ engine: "llama_cpp", runtimeBuild: "rotor", gpuPolicy: "optional" }),
  "local.llama-cpp-prism": Object.freeze({ engine: "llama_cpp", runtimeBuild: "prism", gpuPolicy: "optional" })
});

class ModelWorkspaceError extends Error {
  constructor(message, code = "models.ui_invalid_response", cause = null) {
    super(message, cause === null ? undefined : { cause });
    this.name = "ModelWorkspaceError";
    this.code = code;
  }
}

function invalid(message) {
  throw new ModelWorkspaceError(message);
}

function record(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    invalid(`${name} must be an object`);
  }
  return value;
}

function boundedString(value, name, maximum = 2048, { allowEmpty = false } = {}) {
  if (
    typeof value !== "string" || value.length > maximum || CONTROL.test(value) ||
    (!allowEmpty && value.length === 0)
  ) invalid(`${name} must be bounded control-free text`);
  return value;
}

function safeInteger(value, name, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    invalid(`${name} must be a safe integer in range`);
  }
  return value;
}

function finiteNumber(value, name, minimum = 0, maximum = Number.MAX_VALUE) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < minimum || value > maximum) {
    invalid(`${name} must be a finite number in range`);
  }
  return value;
}

function booleanValue(value, name) {
  if (typeof value !== "boolean") invalid(`${name} must be boolean`);
  return value;
}

function array(value, name, maximum) {
  if (!Array.isArray(value) || value.length > maximum) invalid(`${name} exceeds its item bound`);
  return value;
}

function optionalSignal(signal) {
  if (signal === null) return null;
  if (
    !signal || typeof signal !== "object" || typeof signal.aborted !== "boolean" ||
    typeof signal.addEventListener !== "function" || typeof signal.removeEventListener !== "function"
  ) throw new TypeError("signal must be an AbortSignal or null");
  return signal;
}

function boundedJson(value, name, maximum = MAX_RESPONSE_BYTES) {
  let encoded;
  try {
    encoded = JSON.stringify(value, (_key, item) => {
      if (typeof item === "number" && !Number.isFinite(item)) throw new TypeError("non-finite number");
      return item;
    });
  } catch (cause) {
    throw new ModelWorkspaceError(`${name} is not finite JSON`, "models.ui_invalid_json", cause);
  }
  if (encoded === undefined || new TextEncoder().encode(encoded).byteLength > maximum) {
    invalid(`${name} exceeds its byte bound`);
  }
  return value;
}

function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${canonicalJson(value[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

function validateCatalog(value) {
  const result = record(boundedJson(value, "model catalog", 1024 * 1024), "model catalog");
  if (result.schema_version !== 1) invalid("model catalog schema version is invalid");
  const models = array(result.models, "model catalog entries", MAX_MODELS);
  const ids = [];
  for (const [index, raw] of models.entries()) {
    const model = record(raw, `model catalog entry ${index}`);
    boundedString(model.id, `model catalog entry ${index}.id`, 256);
    if (model.object !== "model" || model.owned_by !== "agent-rocko") {
      invalid(`model catalog entry ${index} identity is invalid`);
    }
    safeInteger(model.created, `model catalog entry ${index}.created`);
    if (!["canonical", "configured_local", "configured"].includes(model.route_kind)) {
      invalid(`model catalog entry ${index}.route_kind is invalid`);
    }
    if (model.route_kind === "canonical" && model.route_ref !== null) {
      invalid(`model catalog entry ${index} canonical route must not expose a route reference`);
    }
    if (["configured_local", "configured"].includes(model.route_kind)) {
      boundedString(model.route_ref, `model catalog entry ${index}.route_ref`, 256);
      if (model.route_ref !== model.id) invalid(`model catalog entry ${index} route identity crossed`);
    }
    boundedString(model.served_model, `model catalog entry ${index}.served_model`, 512);
    if (model.display_name !== undefined) boundedString(model.display_name, "model display name", 512);
    if (model.reasoning_effort !== undefined) boundedString(model.reasoning_effort, "model reasoning effort", 64);
    if (model.provider_id !== undefined) boundedString(model.provider_id, `model catalog entry ${index}.provider_id`, 128);
    ids.push(model.id);
  }
  if (new Set(ids).size !== ids.length || ids.some((id, index) => index > 0 && ids[index - 1] >= id)) {
    invalid("model catalog IDs must be unique and sorted");
  }
  return result;
}

function validateHubBinding(value, name = "Hub model binding") {
  const binding = record(value, name);
  if (binding.kind !== "huggingface_file") invalid(`${name}.kind is invalid`);
  inputIdentifier(binding.repository_id, `${name}.repository_id`, HF_REPOSITORY_ID);
  if (typeof binding.revision !== "string" || !/^[0-9a-f]{40}$/.test(binding.revision)) invalid(`${name}.revision is invalid`);
  if (typeof binding.filename !== "string" || !HF_FILENAME.test(binding.filename)) invalid(`${name}.filename is invalid`);
  if (typeof binding.sha256 !== "string" || !SHA256.test(binding.sha256)) invalid(`${name}.sha256 is invalid`);
  return binding;
}

function validateDownloadedBinding(value) {
  const binding = record(value, "Downloaded binding");
  if (binding.kind !== "product_artifact") return validateHubBinding(binding);
  if (!ARTIFACT_ID.test(binding.artifact_id)) invalid("Downloaded artifact identity is invalid");
  return binding;
}

function validateHubSource(value, name) {
  if (value.source_kind === "direct_url" || value.plan_kind === "direct_url") {
    if (value.repository_id !== null || value.revision !== null) invalid(`${name} must not claim a Hub repository`);
    boundedString(value.source_origin, `${name}.source_origin`, 1024);
    let origin;
    try { origin = new URL(value.source_origin); } catch { invalid(`${name} origin is invalid`); }
    if (origin.protocol !== "https:" || origin.origin !== value.source_origin || origin.username || origin.password) invalid(`${name} origin is invalid`);
  } else {
    inputIdentifier(value.repository_id, `${name}.repository_id`, HF_REPOSITORY_ID);
    if (typeof value.revision !== "string" || !/^[0-9a-f]{40}$/.test(value.revision)) invalid(`${name}.revision is invalid`);
  }
}

function validateHubSearch(value) {
  const result = record(boundedJson(value, "Hub search", 4 * 1024 * 1024), "Hub search");
  if (result.schema_version !== 1 || result.source !== "live_huggingface") invalid("Hub search identity is invalid");
  boundedString(result.query, "Hub search query", 256, { allowEmpty: true });
  if (!["gguf", "safetensors", "gptq", "awq", "all"].includes(result.model_type)) invalid("Hub model type is invalid");
  if (!["downloads", "likes", "createdAt", "lastModified", "trendingScore"].includes(result.sort)) invalid("Hub sort is invalid");
  const models = array(result.models, "Hub search models", MAX_HUB_MODELS);
  safeInteger(result.returned, "Hub search returned", 0, MAX_HUB_MODELS);
  if (models.length !== result.returned) invalid("Hub search count differs");
  models.forEach((raw, index) => {
    const model = record(raw, `Hub search model ${index}`);
    inputIdentifier(model.repository_id, `Hub search model ${index}.repository_id`, HF_REPOSITORY_ID);
    if (model.revision !== null && (typeof model.revision !== "string" || !/^[0-9a-f]{40}$/.test(model.revision))) invalid(`Hub search model ${index}.revision is invalid`);
    boundedString(model.author, `Hub search model ${index}.author`, 256, { allowEmpty: true });
    safeInteger(model.downloads, `Hub search model ${index}.downloads`);
    safeInteger(model.likes, `Hub search model ${index}.likes`);
    boundedString(model.pipeline_tag, `Hub search model ${index}.pipeline_tag`, 256, { allowEmpty: true });
    booleanValue(model.gated, `Hub search model ${index}.gated`);
    boundedString(model.last_modified, `Hub search model ${index}.last_modified`, 256, { allowEmpty: true });
    array(model.tags, `Hub search model ${index}.tags`, 64).forEach((tag) => boundedString(tag, "Hub tag", 128));
  });
  return result;
}

function validateHubInfo(value) {
  const result = record(boundedJson(value, "Hub repository", 16 * 1024 * 1024), "Hub repository");
  if (result.schema_version !== 1 || result.source !== "exact_huggingface_repository") invalid("Hub repository identity is invalid");
  inputIdentifier(result.repository_id, "Hub repository ID", HF_REPOSITORY_ID);
  if (typeof result.revision !== "string" || !/^[0-9a-f]{40}$/.test(result.revision)) invalid("Hub repository revision is invalid");
  booleanValue(result.gated, "Hub repository gated");
  booleanValue(result.private, "Hub repository private");
  safeInteger(result.downloads, "Hub repository downloads");
  safeInteger(result.likes, "Hub repository likes");
  boundedString(result.pipeline_tag, "Hub repository pipeline tag", 256, { allowEmpty: true });
  for (const key of ["model_type", "architecture", "gguf_architecture"]) {
    if (result[key] !== null) boundedString(result[key], `Hub repository ${key}`, 128);
  }
  if (result.architecture_variant !== null && !["dense", "mixture_of_experts"].includes(result.architecture_variant)) invalid("Hub repository architecture variant is invalid");
  const files = array(result.files, "Hub repository files", MAX_HUB_FILES);
  safeInteger(result.file_count, "Hub repository file count", 0, MAX_HUB_FILES);
  if (files.length !== result.file_count) invalid("Hub repository file count differs");
  files.forEach((raw, index) => {
    const file = record(raw, `Hub repository file ${index}`);
    if (typeof file.filename !== "string" || !HF_FILENAME.test(file.filename)) invalid(`Hub repository file ${index}.filename is invalid`);
    if (file.size_bytes !== null) safeInteger(file.size_bytes, `Hub repository file ${index}.size_bytes`, 0);
    if (file.sha256 !== null && (typeof file.sha256 !== "string" || !SHA256.test(file.sha256))) invalid(`Hub repository file ${index}.sha256 is invalid`);
    if (!["gguf", "safetensors", "metadata"].includes(file.kind)) invalid(`Hub repository file ${index}.kind is invalid`);
  });
  return result;
}

function validateHubDownloadEntry(raw, index) {
  const entry = record(raw, `Hub download ${index}`);
  boundedString(entry.download_id, `Hub download ${index}.download_id`, 80);
  boundedString(entry.batch_id, `Hub download ${index}.batch_id`, 80);
  if (!["queued", "downloading", "complete", "error", "cancelled"].includes(entry.status)) invalid(`Hub download ${index}.status is invalid`);
  validateHubSource(entry, `Hub download ${index}`);
  if (typeof entry.filename !== "string" || !HF_FILENAME.test(entry.filename)) invalid(`Hub download ${index}.filename is invalid`);
  if (!["gguf", "safetensors", "metadata", "file"].includes(entry.kind)) invalid(`Hub download ${index}.kind is invalid`);
  if (entry.expected_size !== null) safeInteger(entry.expected_size, `Hub download ${index}.expected_size`, 0);
  safeInteger(entry.bytes_downloaded, `Hub download ${index}.bytes_downloaded`, 0);
  if (entry.sha256 !== null && (typeof entry.sha256 !== "string" || !SHA256.test(entry.sha256))) invalid(`Hub download ${index}.sha256 is invalid`);
  if (entry.binding !== null) validateDownloadedBinding(entry.binding);
  if (entry.error !== null) boundedString(entry.error, `Hub download ${index}.error`, 1024);
  booleanValue(entry.private_path_exposed, `Hub download ${index}.private_path_exposed`);
  if (entry.private_path_exposed) invalid(`Hub download ${index} exposed a private path`);
  array(entry.log_tail, `Hub download ${index}.log_tail`, 8);
  return entry;
}

function validateHubDownloads(value) {
  const result = record(boundedJson(value, "Hub downloads", 8 * 1024 * 1024), "Hub downloads");
  if (result.schema_version !== 1 || result.single_copy_shared_cache !== true) invalid("Hub download boundary is invalid");
  const downloads = array(result.downloads, "Hub downloads", MAX_HUB_DOWNLOADS);
  safeInteger(result.returned, "Hub downloads returned", 0, MAX_HUB_DOWNLOADS);
  safeInteger(result.active, "Hub downloads active", 0, MAX_HUB_DOWNLOADS);
  safeInteger(result.queue_depth, "Hub queue depth", 0, 512);
  safeInteger(result.queue_max, "Hub queue maximum", 1, 512);
  safeInteger(result.worker_count, "Hub worker count", 1, 8);
  downloads.forEach(validateHubDownloadEntry);
  return result;
}

function validateHubInventory(value) {
  const result = record(boundedJson(value, "Hub inventory", 8 * 1024 * 1024), "Hub inventory");
  if (result.schema_version !== 1 || result.single_copy_shared_cache !== true) invalid("Hub inventory boundary is invalid");
  const models = array(result.models, "Hub inventory models", 512);
  safeInteger(result.returned, "Hub inventory returned", 0, 512);
  if (models.length !== result.returned) invalid("Hub inventory count differs");
  booleanValue(result.has_more, "Hub inventory has_more");
  models.forEach((raw, index) => {
    const model = record(raw, `Hub inventory model ${index}`);
    validateHubSource(model, `Hub inventory model ${index}`);
    if (typeof model.filename !== "string" || !HF_FILENAME.test(model.filename)) invalid(`Hub inventory model ${index}.filename is invalid`);
    safeInteger(model.size_bytes, `Hub inventory model ${index}.size_bytes`, 1);
    if (typeof model.sha256 !== "string" || !SHA256.test(model.sha256)) invalid(`Hub inventory model ${index}.sha256 is invalid`);
    validateDownloadedBinding(model.binding);
    booleanValue(model.single_copy_shared_cache, `Hub inventory model ${index}.single_copy_shared_cache`);
  });
  return result;
}

function validateHubPlan(value) {
  const plan = record(boundedJson(value, "Hub download plan", 8 * 1024 * 1024), "Hub download plan");
  if (plan.schema_version !== 1 || !["huggingface_files", "huggingface_snapshot", "direct_url"].includes(plan.plan_kind)) invalid("Hub plan identity is invalid");
  validateHubSource(plan, "Hub plan");
  if (plan.plan_kind === "direct_url") {
    safeInteger(plan.maximum_bytes, "Download size limit", 1, 256 * 1024 ** 3);
    safeInteger(plan.timeout_seconds, "Download timeout", 1, 86400);
    if (plan.maximum_disk_bytes !== plan.maximum_bytes * 2 || !SHA256.test(plan.source_sha256) || plan.file_count !== 1) invalid("Direct download bounds are invalid");
  }
  const files = array(plan.files, "Hub plan files", 512);
  safeInteger(plan.file_count, "Hub plan file count", 1, 512);
  if (files.length !== plan.file_count) invalid("Hub plan file count differs");
  safeInteger(plan.known_total_bytes, "Hub plan known bytes", 0);
  safeInteger(plan.unknown_size_count, "Hub plan unknown sizes", 0, files.length);
  if (plan.single_copy_shared_cache !== true || plan.automatic_load !== false || plan.automatic_engine_install !== false) invalid("Hub plan effect boundary is invalid");
  if (typeof plan.plan_sha256 !== "string" || !SHA256.test(plan.plan_sha256)) invalid("Hub plan digest is invalid");
  return plan;
}

function validatePreset(raw, index) {
  const preset = record(raw, `fleet preset ${index}`);
  boundedString(preset.preset_id, `fleet preset ${index}.preset_id`, 128);
  boundedString(preset.version, `fleet preset ${index}.version`, 64);
  if (preset.preset_ref !== `${preset.preset_id}@${preset.version}`) {
    invalid(`fleet preset ${index} versioned reference is invalid`);
  }
  boundedString(preset.display_name, `fleet preset ${index}.display_name`, 256);
  boundedString(preset.description, `fleet preset ${index}.description`, 2048);
  array(preset.component_ids, `fleet preset ${index}.component_ids`, 16).forEach((item) => {
    if (typeof item !== "string" || !IDENTIFIER.test(item)) invalid(`fleet preset ${index} component identity is invalid`);
  });
  array(preset.supported_roles, `fleet preset ${index}.supported_roles`, ROLE_KINDS.length).forEach((item) => {
    if (!ROLE_KINDS.includes(item)) invalid(`fleet preset ${index} role is invalid`);
  });
  array(preset.selection_capabilities, `fleet preset ${index}.selection_capabilities`, 64).forEach((item) => {
    boundedString(item, `fleet preset ${index} capability`, 256);
  });
  if (preset.model_binding !== "caller_supplied") invalid(`fleet preset ${index} model binding is invalid`);
  if (!["qualified", "pending_ar_qualification", "catalog_changed", "unsupported"].includes(preset.qualification_state)) {
    invalid(`fleet preset ${index} qualification state is invalid`);
  }
  if (!["installed", "partial", "absent"].includes(preset.installation_state)) {
    invalid(`fleet preset ${index} installation state is invalid`);
  }
  if (preset.request_ready !== false) invalid(`fleet preset ${index} must not claim request readiness`);
  array(preset.qualification_blockers, `fleet preset ${index}.qualification_blockers`, 64);
  array(preset.components, `fleet preset ${index}.components`, 16);
  array(preset.shared_dependency_groups, `fleet preset ${index}.shared_dependency_groups`, 32);
  return preset;
}

function validatePresets(value) {
  const result = record(boundedJson(value, "fleet presets"), "fleet presets");
  if (result.schema_version !== "1.0.0") invalid("fleet preset schema version is invalid");
  const presets = array(result.presets, "fleet presets", MAX_PRESETS);
  safeInteger(result.preset_count, "fleet preset count", 0, MAX_PRESETS);
  if (result.preset_count !== presets.length) invalid("fleet preset count is inconsistent");
  if (result.executes_commands !== false || result.mutates_state !== false || result.starts_models !== false) {
    invalid("fleet preset read unexpectedly reports effects");
  }
  presets.forEach(validatePreset);
  const ids = presets.map((item) => item.preset_id);
  if (new Set(ids).size !== ids.length) invalid("fleet preset IDs must be unique");
  return result;
}

function validateResourceAdmission(route) {
  if (route.resource_admission === undefined) return;
  const value = record(route.resource_admission, "Resource admission");
  if (value.basis !== "configured_ceiling_with_pressure_recovery") invalid("Resource admission basis is invalid");
  safeInteger(value.limit, "Resource admission limit", 1, route.capacity);
  safeInteger(value.active_dispatches, "Resource dispatches", 0, route.active_invocation_count);
  safeInteger(value.available, "Resource admission availability", 0, route.capacity);
  booleanValue(value.reduced, "Resource admission reduction");
  booleanValue(value.requires_fresh_headroom, "Resource admission fresh check");
  if (value.reduced !== (value.limit < route.capacity) ||
      value.available !== Math.min(route.available_capacity, Math.max(0, value.limit - value.active_dispatches))) {
    invalid("Resource admission contradicts route capacity");
  }
}

function validateRouteStatus(value, name = "model route") {
  const route = record(value, name);
  if (route.schema_version !== 1) invalid(`${name} schema version is invalid`);
  boundedString(route.instance_id, `${name}.instance_id`, 96);
  boundedString(route.route_ref, `${name}.route_ref`, 256);
  boundedString(route.state, `${name}.state`, 64);
  booleanValue(route.published, `${name}.published`);
  boundedString(route.engine, `${name}.engine`, 64);
  boundedString(route.runtime_build, `${name}.runtime_build`, 64);
  boundedString(route.served_model_id, `${name}.served_model_id`, 128);
  array(route.supported_roles, `${name}.supported_roles`, ROLE_KINDS.length);
  safeInteger(route.capacity, `${name}.capacity`, 1, 64);
  safeInteger(route.active_invocation_count, `${name}.active_invocation_count`, 0, route.capacity);
  safeInteger(route.available_capacity, `${name}.available_capacity`, 0, route.capacity);
  safeInteger(route.queued_invocation_count, `${name}.queued_invocation_count`, 0);
  validateResourceAdmission(route);
  booleanValue(route.queueing_enabled, `${name}.queueing_enabled`);
  safeInteger(route.context_tokens, `${name}.context_tokens`, 512, 2_097_152);
  safeInteger(route.contained_process_count, `${name}.contained_process_count`, 0, 64);
  if (route.worker_state !== null) boundedString(route.worker_state, `${name}.worker_state`, 64);
  if (route.active_health !== null) booleanValue(route.active_health, `${name}.active_health`);
  array(route.gpu_uuids, `${name}.gpu_uuids`, 32).forEach((item) => {
    if (typeof item !== "string" || !GPU_ID.test(item)) invalid(`${name} GPU identity is invalid`);
  });
  if (route.private_endpoint_exposed !== false || route.automatic_download !== false || route.automatic_install !== false) {
    invalid(`${name} violates private or opt-in lifecycle boundaries`);
  }
  return route;
}

function validateRoutes(value) {
  const result = record(boundedJson(value, "model routes"), "model routes");
  if (result.schema_version !== 1 || result.private_endpoints_exposed !== false) {
    invalid("model route inventory boundary is invalid");
  }
  const routes = array(result.routes, "model route inventory", MAX_MANAGED_ROUTES);
  routes.forEach((item, index) => validateRouteStatus(item, `model route inventory ${index}`));
  array(result.configured_routes, "configured model routes", MAX_AGGREGATE_ROUTES);
  const lmRoutes = array(result.lmstudio_routes ?? [], "LM Studio routes", 16);
  for (const route of lmRoutes) {
    record(route, "LM Studio route");
    boundedString(route.route_ref, "LM Studio route identity", 256);
    if (!/^model-route:lmstudio\/[a-z0-9-]+$/.test(route.route_ref)) invalid("LM Studio route identity is invalid");
    boundedString(route.display_name, "LM Studio model name", 512);
    boundedString(route.state, "LM Studio model state", 64);
    booleanValue(route.published, "LM Studio model publication");
    safeInteger(route.capacity, "LM Studio model capacity", 1, 64);
    safeInteger(route.active_invocation_count, "LM Studio active requests", 0, route.capacity);
    safeInteger(route.available_capacity, "LM Studio available capacity", 0, route.capacity - route.active_invocation_count);
    if (route.context_tokens != null) safeInteger(route.context_tokens, "LM Studio context", 512, 2_097_152);
  }
  return result;
}

function validateResourceVector(value, name) {
  const vector = record(value, name);
  for (const field of [
    "cpu_millicores", "ram_bytes", "process_slots", "io_read_bytes_per_second",
    "io_write_bytes_per_second", "network_receive_bytes_per_second",
    "network_send_bytes_per_second"
  ]) safeInteger(vector[field], `${name}.${field}`);
  const vram = record(vector.vram_bytes_by_device, `${name}.vram_bytes_by_device`);
  const devices = Object.keys(vram);
  if (devices.length > 32) invalid(`${name} has too many stable GPU identities`);
  for (const device of devices) {
    if (!GPU_ID.test(device)) invalid(`${name} contains an invalid stable GPU identity`);
    safeInteger(vram[device], `${name}.${device} VRAM bytes`);
  }
  record(vector.provider_slots_by_provider, `${name}.provider_slots_by_provider`);
  return vector;
}

function validateFleetStatus(value) {
  const result = record(boundedJson(value, "fleet status"), "fleet status");
  if (result.schema_version !== 1) invalid("fleet status schema version is invalid");
  if (
    result.secrets_included !== false || result.private_endpoints_included !== false ||
    result.active_health_probes_performed !== false || result.executes_commands !== false ||
    result.mutates_state !== false || result.starts_models !== false || result.reserves_resources !== false
  ) invalid("fleet status violates its read-only projection boundary");
  const routes = array(result.configured_model_routes, "fleet status routes", MAX_AGGREGATE_ROUTES);
  safeInteger(result.configured_model_route_count, "fleet status route count", 0, MAX_AGGREGATE_ROUTES);
  if (routes.length !== result.configured_model_route_count) invalid("fleet status route count is inconsistent");
  boundedString(result.request_readiness_state, "fleet status readiness", 128);
  routes.forEach((raw, index) => {
    const route = record(raw, `fleet status route ${index}`);
    boundedString(route.route_ref, `fleet status route ${index}.route_ref`, 256);
    boundedString(route.model, `fleet status route ${index}.model`, 512);
    boundedString(route.route_status_kind, `fleet status route ${index}.route_status_kind`, 128);
    boundedString(route.request_readiness_state, `fleet status route ${index}.request_readiness_state`, 128);
    boundedString(route.health_state, `fleet status route ${index}.health_state`, 128);
    safeInteger(route.capacity, `fleet status route ${index}.capacity`, 1, 64);
    for (const field of ["active_invocation_count", "available_capacity", "queued_invocation_count", "occupancy_ratio_millionths"]) {
      if (route[field] !== null) safeInteger(route[field], `fleet status route ${index}.${field}`, 0);
    }
    validateResourceAdmission(route);
    if (route.effective_available_capacity !== undefined) {
      safeInteger(route.effective_available_capacity, "effective available capacity", 0, route.available_capacity);
    }
    if (route.local_model_admission !== undefined) {
      const native = record(route.local_model_admission, "native pool admission");
      safeInteger(native.capacity, "native pool capacity", 1, 64);
      safeInteger(native.active_invocation_count, "native pool active", 0, native.capacity);
      safeInteger(native.available_capacity, "native pool available", 0, native.capacity - native.active_invocation_count);
      if (native.resource_admission !== null) validateResourceAdmission(native);
    }
    if (route.queueing_enabled !== null) booleanValue(route.queueing_enabled, `fleet status route ${index}.queueing_enabled`);
    if (route.endpoint_included !== false) invalid(`fleet status route ${index} exposed a private endpoint`);
  });
  const workers = array(result.private_workers, "fleet status workers", MAX_WORKERS);
  safeInteger(result.private_worker_count_in_page, "fleet status worker count", 0, MAX_WORKERS);
  if (workers.length !== result.private_worker_count_in_page) invalid("fleet status worker count is inconsistent");
  safeInteger(result.model_route_status_count, "fleet status observed route count", 0, MAX_AGGREGATE_ROUTES);
  safeInteger(result.request_ready_private_worker_count, "fleet status ready worker count", 0, MAX_WORKERS);
  const presets = record(result.engine_presets, "fleet status engine presets");
  const presetEntries = array(presets.presets, "fleet status engine preset entries", MAX_PRESETS);
  safeInteger(presets.preset_count, "fleet status preset count", 0, MAX_PRESETS);
  if (presetEntries.length !== presets.preset_count) invalid("fleet status preset count is inconsistent");
  presetEntries.forEach(validatePreset);
  const resources = record(result.resources, "fleet status resources");
  booleanValue(resources.authority_available, "fleet status resource authority");
  const pressure = record(resources.reservation_pressure, "fleet status reservation pressure");
  boundedString(pressure.state, "fleet status reservation pressure state", 128);
  boundedString(pressure.basis, "fleet status reservation pressure basis", 256);
  if (resources.authority_available) {
    validateResourceVector(resources.total_resources, "fleet status total resources");
    validateResourceVector(resources.reserved_resources, "fleet status reserved resources");
    safeInteger(resources.active_count, "fleet status active resource leases");
    booleanValue(resources.active_leases_have_more, "fleet status resource lease tail");
    safeInteger(pressure.maximum_reserved_ratio_millionths, "fleet status maximum reserved ratio");
    if (pressure.live_usage_included !== false) invalid("fleet status resource pressure must not claim live utilization");
    boundedString(resources.queue_pressure_state, "fleet status resource queue pressure", 128);
  }
  const scheduler = record(result.global_scheduler_waiting, "fleet status scheduler");
  booleanValue(scheduler.authority_available, "fleet status scheduler authority");
  if (scheduler.broker_queue_available !== false || scheduler.performs_admission !== false || scheduler.mutates_state !== false) {
    invalid("fleet status scheduler projection violates its read-only boundary");
  }
  if (scheduler.authority_available) {
    for (const field of ["ready_but_unadmitted_count", "dependency_waiting_count", "not_yet_eligible_count", "failed_dependency_count"]) {
      safeInteger(scheduler[field], `fleet status scheduler ${field}`);
    }
    booleanValue(scheduler.coverage_complete, "fleet status scheduler coverage");
  } else {
    boundedString(scheduler.reason, "fleet status scheduler unavailable reason", 256);
  }
  array(result.known_incomplete_dimensions, "fleet status known gaps", 64).forEach((gap, index) => {
    boundedString(gap, `fleet status known gap ${index}`, 256);
  });
  return result;
}

function validateTeamCatalog(value) {
  const result = record(boundedJson(value, "inference team catalog", 2 * 1024 * 1024), "inference team catalog");
  if (result.schema_version !== "1.0.0") invalid("inference team catalog schema version is invalid");
  const specs = array(result.team_specs, "inference team specs", MAX_TEAM_SPECS);
  safeInteger(result.team_spec_count, "inference team spec count", 0, MAX_TEAM_SPECS);
  if (specs.length !== result.team_spec_count) invalid("inference team spec count is inconsistent");
  if (
    result.live_logical_teams_included !== false || result.secrets_included !== false ||
    result.executes_commands !== false || result.mutates_state !== false ||
    result.starts_models !== false
  ) invalid("inference team catalog violates its read-only boundary");
  const specRefs = [];
  for (const [index, raw] of specs.entries()) {
    const spec = record(raw, `inference team spec ${index}`);
    inputIdentifier(spec.team_spec_ref, `inference team spec ${index}.team_spec_ref`, TEAM_SPEC_REF);
    boundedString(spec.display_name, `inference team spec ${index}.display_name`, 256);
    boundedString(spec.description, `inference team spec ${index}.description`, 2048);
    boundedString(spec.topology, `inference team spec ${index}.topology`, 128);
    inputIdentifier(spec.completion_authority_role_id, `inference team spec ${index}.completion_authority_role_id`);
    booleanValue(spec.reviewer_independence_required, `inference team spec ${index}.reviewer_independence_required`);
    safeInteger(spec.default_max_parallel_tasks, `inference team spec ${index}.default_max_parallel_tasks`, 1, 64);
    const roles = array(spec.roles, `inference team spec ${index}.roles`, MAX_TEAM_ROLE_GROUPS);
    const roleIds = [];
    for (const [roleIndex, rawRole] of roles.entries()) {
      const role = record(rawRole, `inference team spec ${index}.roles[${roleIndex}]`);
      inputIdentifier(role.role_id, `inference team role ${roleIndex}.role_id`);
      if (!ROLE_KINDS.includes(role.role_kind)) invalid(`inference team role ${roleIndex}.role_kind is invalid`);
      safeInteger(role.min_count, `inference team role ${roleIndex}.min_count`, 1, MAX_TEAM_SEATS);
      safeInteger(role.default_count, `inference team role ${roleIndex}.default_count`, role.min_count, MAX_TEAM_SEATS);
      safeInteger(role.max_count, `inference team role ${roleIndex}.max_count`, role.default_count, MAX_TEAM_SEATS);
      booleanValue(role.coordinator, `inference team role ${roleIndex}.coordinator`);
      booleanValue(role.independent, `inference team role ${roleIndex}.independent`);
      roleIds.push(role.role_id);
    }
    if (!roles.length || new Set(roleIds).size !== roleIds.length) invalid(`inference team spec ${index} role identities are invalid`);
    specRefs.push(spec.team_spec_ref);
  }
  if (new Set(specRefs).size !== specRefs.length) invalid("inference team spec references must be unique");
  const routes = array(result.configured_model_routes, "inference team configured routes", MAX_AGGREGATE_ROUTES);
  safeInteger(result.configured_model_route_count, "inference team route count", 0, MAX_AGGREGATE_ROUTES);
  if (routes.length !== result.configured_model_route_count) invalid("inference team route count is inconsistent");
  for (const [index, raw] of routes.entries()) {
    const route = record(raw, `inference team route ${index}`);
    inputIdentifier(route.route_ref, `inference team route ${index}.route_ref`, ROUTE_REF);
    safeInteger(route.capacity, `inference team route ${index}.capacity`, 1, 64);
    array(route.supported_roles, `inference team route ${index}.supported_roles`, ROLE_KINDS.length).forEach((role) => {
      if (!ROLE_KINDS.includes(role)) invalid(`inference team route ${index} has an invalid role`);
    });
  }
  return result;
}

function validateTeamPlan(value, request) {
  const result = record(boundedJson(value, "inference team plan", 4 * 1024 * 1024), "inference team plan");
  if (result.schema_version !== 1) invalid("inference team plan schema version is invalid");
  inputIdentifier(result.plan_id, "inference team plan ID", ROUTE_REF);
  if (typeof result.plan_sha256 !== "string" || !SHA256.test(result.plan_sha256)) invalid("inference team plan digest is invalid");
  if (!['blocked', 'approval_required', 'review_ready'].includes(result.status)) invalid("inference team plan status is invalid");
  if (result.team_spec_ref !== request.team_spec_ref || result.team_name !== request.team_name) {
    invalid("inference team plan crossed its requested identity");
  }
  const roles = array(result.roles, "inference team planned roles", MAX_TEAM_ROLE_GROUPS);
  let seats = 0;
  for (const [index, raw] of roles.entries()) {
    const role = record(raw, `inference team planned role ${index}`);
    inputIdentifier(role.role_id, `inference team planned role ${index}.role_id`);
    if (!ROLE_KINDS.includes(role.role_kind)) invalid(`inference team planned role ${index}.role_kind is invalid`);
    seats += safeInteger(role.count, `inference team planned role ${index}.count`, 1, MAX_TEAM_SEATS);
    boundedString(role.binding_mode, `inference team planned role ${index}.binding_mode`, 64);
    array(role.blockers, `inference team planned role ${index}.blockers`, 64);
  }
  if (seats > MAX_TEAM_SEATS) invalid("inference team planned seats exceed the UI bound");
  const blockers = array(result.blockers, "inference team plan blockers", 256);
  array(result.approvals_required, "inference team plan approvals", 64);
  array(result.warnings, "inference team plan warnings", 256);
  const summary = record(result.summary, "inference team plan summary");
  safeInteger(summary.role_groups, "inference team plan role groups", 1, MAX_TEAM_ROLE_GROUPS);
  safeInteger(summary.seats, "inference team plan seats", 1, MAX_TEAM_SEATS);
  safeInteger(summary.existing_route_groups, "inference team plan existing routes", 0, MAX_TEAM_ROLE_GROUPS);
  safeInteger(summary.new_route_groups, "inference team plan new routes", 0, MAX_TEAM_ROLE_GROUPS);
  safeInteger(summary.blocker_count, "inference team plan blocker count", 0, 256);
  if (summary.blocker_count !== blockers.length || summary.seats !== seats || summary.role_groups !== roles.length) {
    invalid("inference team plan summary is inconsistent");
  }
  booleanValue(result.apply_available, "inference team plan apply availability");
  if (result.apply_available && result.status !== "review_ready") invalid("inference team apply cannot be available for an unready plan");
  for (const field of ["plan_persisted", "executes_commands", "mutates_state", "installs_components", "starts_models", "reserves_resources", "creates_logical_team"]) {
    if (result[field] !== false) invalid(`inference team plan unexpectedly reports ${field}`);
  }
  return result;
}

function validateTeamAdoption(value, adoptionId = null) {
  const result = record(boundedJson(value, "inference team adoption", 4 * 1024 * 1024), "inference team adoption");
  if (result.schema_version !== 1) invalid("inference team adoption schema version is invalid");
  inputIdentifier(result.adoption_id, "inference team adoption ID", ROUTE_REF);
  if (adoptionId !== null && result.adoption_id !== adoptionId) invalid("inference team adoption crossed its requested identity");
  if (!['applying', 'active', 'apply_failed', 'rollback_incomplete', 'releasing', 'release_failed', 'released'].includes(result.state)) {
    invalid("inference team adoption state is invalid");
  }
  inputIdentifier(result.team_spec_ref, "inference team adoption spec", TEAM_SPEC_REF);
  boundedString(result.team_name, "inference team adoption name", 64);
  inputIdentifier(result.team_id, "inference team adoption team ID", ROUTE_REF);
  array(result.capsules, "inference team adoption capsules", MAX_TEAM_SEATS);
  array(result.routes, "inference team adoption routes", MAX_TEAM_ROLE_GROUPS);
  array(result.drift, "inference team adoption drift", 256);
  booleanValue(result.replayed, "inference team adoption replay marker");
  if (
    result.adopted_routes_owned !== false || result.active_health_probes_performed !== false ||
    result.private_endpoints_included !== false || result.mutates_state !== false
  ) invalid("inference team adoption projection violates its ownership boundary");
  return result;
}

function validateLoadPlan(value, configuration) {
  const plan = record(boundedJson(value, "model load plan"), "model load plan");
  if (
    plan.schema_version !== 1 || plan.status !== "review_ready" ||
    typeof plan.plan_id !== "string" || !/^model-load-plan-[0-9a-f]{24}$/.test(plan.plan_id) ||
    typeof plan.plan_sha256 !== "string" || !SHA256.test(plan.plan_sha256) ||
    typeof plan.configuration_sha256 !== "string" || !SHA256.test(plan.configuration_sha256) ||
    plan.confirmation_required !== true || plan.executes_effects !== false ||
    plan.automatic_download !== false || plan.automatic_install !== false || plan.shell !== false
  ) invalid("model load plan safety contract is invalid");
  if (canonicalJson(plan.configuration) !== canonicalJson(configuration)) {
    invalid("model load plan crossed the requested configuration");
  }
  const runtime = record(plan.runtime, "model load plan runtime");
  boundedString(runtime.component_id, "model load plan runtime component", 128);
  boundedString(runtime.version_ref, "model load plan runtime version", 128);
  if (
    runtime.engine !== configuration.engine ||
    runtime.runtime_build !== configuration.runtime_build ||
    typeof runtime.runtime_identity_sha256 !== "string" || !SHA256.test(runtime.runtime_identity_sha256)
  ) invalid("model load plan runtime crossed the requested engine");
  const model = record(plan.model, "model load plan model");
  if (canonicalJson(model.binding) !== canonicalJson(configuration.model_binding)) {
    invalid("model load plan crossed the requested model binding");
  }
  if (typeof model.content_identity_sha256 !== "string" || !SHA256.test(model.content_identity_sha256)) {
    invalid("model load plan content identity is invalid");
  }
  safeInteger(model.size_bytes, "model load plan model size", 1, Number.MAX_SAFE_INTEGER);
  if (configuration.projector_binding != null) {
    const projector = record(model.projector, "Resolved projector");
    if (canonicalJson(projector.binding) !== canonicalJson(configuration.projector_binding) ||
        typeof projector.content_identity_sha256 !== "string" || !SHA256.test(projector.content_identity_sha256)) invalid("model load plan crossed the requested projector");
    safeInteger(projector.size_bytes, "projector size", 1, Number.MAX_SAFE_INTEGER);
  } else if (model.projector != null) invalid("model load plan added an unrequested projector");
  if (configuration.companion_model_binding != null) {
    const companion=record(model.companion,"Resolved Strata second shard");
    if (canonicalJson(companion.binding) !== canonicalJson(configuration.companion_model_binding) ||
        typeof companion.content_identity_sha256 !== "string" || !SHA256.test(companion.content_identity_sha256)) invalid("model load plan crossed the requested companion shard");
    safeInteger(companion.size_bytes,"second shard size",1,Number.MAX_SAFE_INTEGER);
    safeInteger(model.total_size_bytes,"combined model size",1,Number.MAX_SAFE_INTEGER);
    if (model.total_size_bytes !== model.size_bytes+companion.size_bytes+(model.draft?.size_bytes??0)) invalid("model load plan combined shard size is invalid");
  } else if (model.companion != null) invalid("model load plan added an unrequested companion shard");
  if (configuration.draft_model_binding != null) {
    const draft = record(model.draft, "Resolved draft");
    if (canonicalJson(draft.binding) !== canonicalJson(configuration.draft_model_binding) ||
        typeof draft.content_identity_sha256 !== "string" || !SHA256.test(draft.content_identity_sha256)) invalid("model load plan crossed the requested draft");
    safeInteger(draft.size_bytes, "draft size", 1, Number.MAX_SAFE_INTEGER);
    safeInteger(model.total_size_bytes, "combined model size", 1, Number.MAX_SAFE_INTEGER);
    if (model.total_size_bytes !== model.size_bytes + draft.size_bytes + (model.companion?.size_bytes??0)) invalid("model load plan combined size is invalid");
  } else if (model.draft != null) invalid("model load plan added an unrequested draft");
  const endpoint = record(plan.loopback_endpoint, "model load plan loopback endpoint");
  if (endpoint.host !== "127.0.0.1" || endpoint.port !== configuration.port) {
    invalid("model load plan listener crossed the reviewed private port");
  }
  array(plan.effects, "model load plan effects", 32).forEach((effect, index) => {
    boundedString(effect, `model load plan effect ${index}`, 128);
  });
  if (plan.resource_advice !== undefined) {
    const advice = record(plan.resource_advice, "model resource advice");
    const requestContext = ["llama_cpp", "tqllm"].includes(configuration.engine)
      ? Math.floor(configuration.context_tokens / configuration.capacity) : configuration.context_tokens;
    if (advice.advisory_only !== true || advice.memory_peak_estimate !== null || advice.context_tokens !== configuration.context_tokens || advice.sequence_capacity !== configuration.capacity || advice.request_context_tokens !== requestContext || advice.configured_token_slots !== requestContext * configuration.capacity) invalid("model resource advice crossed the configuration");
    safeInteger(advice.cpu_thread_budget, "CPU thread budget", 1, 4096);
    safeInteger(advice.model_file_bytes, "model file size", 1, Number.MAX_SAFE_INTEGER);
    array(advice.notes, "resource advice notes", 8).forEach(note => boundedString(note, "resource advice note", 1024));
  }
  if (plan.qualification_warnings !== undefined) {
    array(plan.qualification_warnings, "model load qualification warnings", 16).forEach((warning) => {
      boundedString(warning, "model load qualification warning", 1024);
    });
  }
  return plan;
}

function validateLoadReceipt(value, planSha256, action) {
  const receipt = record(boundedJson(value, `model ${action} receipt`), `model ${action} receipt`);
  if (receipt.schema_version !== 1 || receipt.action !== action) {
    invalid(`model ${action} receipt identity is invalid`);
  }
  if (action === "load" && receipt.plan_sha256 !== planSha256) {
    invalid("model load receipt crossed the reviewed plan");
  }
  booleanValue(receipt.idempotent, `model ${action} receipt idempotency state`);
  const route = validateRouteStatus(receipt.route, `model ${action} receipt route`);
  if (action === "load" && (
    route.state !== "ready" || route.published !== true || route.active_health !== true ||
    route.worker_state !== "loaded" || route.contained_process_count !== 1 ||
    route.active_invocation_count + route.available_capacity !== route.capacity
  )) invalid("model load receipt did not prove a ready published terminal route");
  if (action === "release" && (
    route.state !== "stopped" || route.published !== false ||
    route.active_invocation_count !== 0 || route.available_capacity !== 0 ||
    route.queued_invocation_count !== 0 || route.contained_process_count !== 0 ||
    route.active_health !== null || ![null, "stopped"].includes(route.worker_state)
  )) invalid("model release receipt did not prove terminal owned cleanup");
  return receipt;
}

function validateInference(value, sessionId, requestId) {
  const outcome = record(boundedJson(value, "model inference", 32 * 1024 * 1024), "model inference");
  if (outcome.session_id !== sessionId || outcome.request_id !== requestId || outcome.status !== "completed") {
    invalid("model inference response crossed its request identity");
  }
  booleanValue(outcome.replayed, "model inference replayed");
  const result = record(outcome.result, "model inference result");
  if (result.request_id !== requestId) invalid("model inference result request identity differs");
  boundedString(result.provider_id, "model inference provider", 256);
  boundedString(result.requested_model, "model inference requested model", 512);
  boundedString(result.content, "model inference content", MAX_MODEL_CONTENT_CHARS, { allowEmpty: true });
  finiteNumber(result.latency_ms, "model inference latency", 0);
  if (result.usage !== null && result.usage !== undefined) record(result.usage, "model inference usage");
  if (result.tool_calls !== undefined) array(result.tool_calls, "model inference tool calls", 32);
  return outcome;
}

function requestOptions(body, timeoutMs, signal) {
  return { method: "POST", body, timeoutMs, signal: optionalSignal(signal) };
}

function readRequestOptions(body, timeoutMs, signal) {
  return { ...requestOptions(body, timeoutMs, signal), readOnly: true };
}

function validateTeamRequest(value) {
  const request = record(value, "inference team request");
  const teamSpecRef = inputIdentifier(request.team_spec_ref, "team_spec_ref", TEAM_SPEC_REF);
  const teamName = inputText(request.team_name, "team_name", 64);
  if (!TEAM_NAME.test(teamName)) throw new TypeError("team_name contains unsupported characters");
  if (!['batch', 'interactive', 'recovery'].includes(request.resource_admission_class)) {
    throw new TypeError("resource_admission_class is unsupported");
  }
  const sourceBindings = array(request.role_bindings, "role_bindings", MAX_TEAM_ROLE_GROUPS);
  const roleIds = [];
  const roleBindings = sourceBindings.map((raw, index) => {
    const binding = record(raw, `role_bindings[${index}]`);
    const roleId = inputIdentifier(binding.role_id, `role_bindings[${index}].role_id`);
    const count = inputInteger(binding.count, `role_bindings[${index}].count`, 1, MAX_TEAM_SEATS);
    const routeRef = inputIdentifier(binding.route_ref, `role_bindings[${index}].route_ref`, ROUTE_REF);
    roleIds.push(roleId);
    return { role_id: roleId, count, route_ref: routeRef };
  });
  if (!roleBindings.length || new Set(roleIds).size !== roleIds.length) {
    throw new TypeError("role_bindings must contain unique role identities");
  }
  return {
    team_spec_ref: teamSpecRef,
    team_name: teamName,
    role_bindings: roleBindings,
    resource_admission_class: request.resource_admission_class
  };
}

function validateHubCredentialStatus(value) {
  const result = record(value, "Hub credential status");
  const keys = Object.keys(result);
  if (keys.length !== 2 || !keys.includes("schema_version") || !keys.includes("configured") || result.schema_version !== 1 || typeof result.configured !== "boolean") {
    invalid("Invalid Hub credential status response");
  }
  return { schema_version: 1, configured: result.configured };
}

function validHubToken(token) {
  return typeof token === "string" && /^hf_[A-Za-z0-9]{1,509}$/.exec(token)?.[0] === token;
}

function createClient(applicationClient) {
  return Object.freeze({
    async hubCredentialStatus({ signal = null } = {}) {
      try {
        return validateHubCredentialStatus(await applicationClient.invoke(
          MODEL_HUB_PATH,
          readRequestOptions({ action: "credential_status" }, READ_TIMEOUT_MS, signal)
        ));
      } catch {
        throw new ModelWorkspaceError("Credential status could not be read.");
      }
    },
    async hubCredentialSave(token, { signal = null } = {}) {
      if (!validHubToken(token)) invalid("Enter a valid HF token.");
      try {
        return validateHubCredentialStatus(await applicationClient.invoke(
          MODEL_HUB_ACTIONS_PATH,
          requestOptions({ action: "credential_save", token }, EFFECT_TIMEOUT_MS, signal)
        ));
      } catch {
        throw new ModelWorkspaceError("Token could not be saved.");
      }
    },
    async hubCredentialClear({ signal = null } = {}) {
      try {
        return validateHubCredentialStatus(await applicationClient.invoke(
          MODEL_HUB_ACTIONS_PATH,
          requestOptions({ action: "credential_clear" }, EFFECT_TIMEOUT_MS, signal)
        ));
      } catch {
        throw new ModelWorkspaceError("Token could not be removed.");
      }
    },
    async catalog({ signal = null } = {}) {
      return validateCatalog(await applicationClient.invoke(MODEL_CATALOG_PATH, {
        timeoutMs: READ_TIMEOUT_MS,
        signal: optionalSignal(signal)
      }));
    },
    async hubModelCard(repositoryId,revision,{signal=null}={}) {
      const result=record(await applicationClient.invoke(MODEL_HUB_PATH,readRequestOptions({action:"model_card",repository_id:repositoryId,revision},30_000,signal)),"Model card");
      if(result.schema_version!==1||result.repository_id!==repositoryId||result.revision!==revision||typeof result.found!=="boolean"||typeof result.truncated!=="boolean"||result.format!=="markdown_text")invalid("Model card identity is invalid");
      boundedString(result.content,"Model card text",256*1024,{allowEmpty:true});
      return result;
    },
    async hubSearch(query, modelType, sort, limit = 20, { signal = null } = {}) {
      return validateHubSearch(await applicationClient.invoke(
        MODEL_HUB_PATH,
        readRequestOptions({ action: "search", query, model_type: modelType, sort, limit }, HUB_REMOTE_READ_TIMEOUT_MS, signal)
      ));
    },
    async hubInfo(repositoryId, { signal = null, revision = null } = {}) {
      if (revision !== null && (typeof revision !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$/u.test(revision) || revision.split('/').some(part => ['', '.', '..'].includes(part)))) throw new TypeError("Model revision is invalid");
      const result = validateHubInfo(await applicationClient.invoke(
        MODEL_HUB_PATH,
        readRequestOptions({ action: "info", repository_id: repositoryId, ...(revision !== null ? {revision} : {}) }, HUB_REMOTE_READ_TIMEOUT_MS, signal)
      ));
      if (result.repository_id !== repositoryId || (revision !== null && /^[a-f0-9]{40}$/u.test(revision) && result.revision !== revision)) invalid("Repository files differ from the requested revision");
      return result;
    },
    async hubDownloads({ signal = null } = {}) {
      return validateHubDownloads(await applicationClient.invoke(
        MODEL_HUB_PATH,
        readRequestOptions({ action: "downloads" }, READ_TIMEOUT_MS, signal)
      ));
    },
    async hubInventory(limit = 200, { signal = null } = {}) {
      return validateHubInventory(await applicationClient.invoke(
        MODEL_HUB_PATH,
        readRequestOptions({ action: "inventory", limit }, READ_TIMEOUT_MS, signal)
      ));
    },
    async hubRemoveReview(model, signal) {
      const target = { binding: model.binding, ...(model.receipt_id ? { receipt_id: model.receipt_id } : {}) };
      const review = record(await applicationClient.invoke(MODEL_HUB_PATH,
        readRequestOptions({ action: "remove_review", ...target }, READ_TIMEOUT_MS, signal)), "Model removal review");
      if (!SHA256.test(review.review_sha256) || review.model?.filename !== model.filename ||
          !Array.isArray(review.files) || !review.files.some(f => f.filename === model.filename && f.size_bytes === model.size_bytes) ||
          review.model.size_bytes !== review.files.reduce((sum, file) => sum + file.size_bytes, 0) || !Array.isArray(review.references) ||
          !Array.isArray(review.blockers)) invalid("Model removal review changed. Refresh the library.");
      return review;
    },
    async hubRemove(model, review, also, signal) {
      return record(await applicationClient.invoke(MODEL_HUB_ACTIONS_PATH,
        requestOptions({ action: "remove", binding: model.binding, review_sha256: review.review_sha256,
          ...(model.receipt_id ? { receipt_id: model.receipt_id } : {}), also_remove_references: also },
        EFFECT_TIMEOUT_MS, signal)), "Model removal result");
    },
    async hubDownloadReview(repositoryId, filenames, snapshot = false, { signal = null, revision = null } = {}) {
      if (revision !== null && (typeof revision !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$/u.test(revision) || revision.split('/').some(part => ['', '.', '..'].includes(part)))) throw new TypeError("Model revision is invalid");
      const plan = validateHubPlan(await applicationClient.invoke(
        MODEL_HUB_PATH,
        readRequestOptions({ action: "download_review", repository_id: repositoryId, filenames, snapshot, ...(revision !== null ? {revision} : {}) }, HUB_REMOTE_READ_TIMEOUT_MS, signal)
      ));
      if (plan.repository_id !== repositoryId || plan.plan_kind !== (snapshot ? "huggingface_snapshot" : "huggingface_files")
          || plan.files.length !== new Set(filenames).size || plan.files.some(file => !filenames.includes(file.filename))
          || (revision !== null && /^[a-f0-9]{40}$/u.test(revision) && plan.revision !== revision)) invalid("Reviewed files differ from the requested source");
      return plan;
    },
    async hubUrlReview(request, { signal = null } = {}) {
      const result = validateHubPlan(await applicationClient.invoke(MODEL_HUB_PATH,
        readRequestOptions({ action: "url_review", ...request }, READ_TIMEOUT_MS, signal)));
      if (result.plan_kind !== "direct_url" || result.files[0]?.filename !== request.filename ||
          result.maximum_bytes !== request.maximum_bytes || result.timeout_seconds !== request.timeout_seconds ||
          result.files[0]?.sha256 !== request.sha256) invalid("Direct download review differs from the request");
      return result;
    },
    async hubDownloadStart(planSha256, { signal = null } = {}) {
      const result = record(await applicationClient.invoke(
        MODEL_HUB_ACTIONS_PATH,
        requestOptions({ action: "download", reviewed_plan_sha256: planSha256, confirmed: true }, EFFECT_TIMEOUT_MS, signal)
      ), "Hub download start");
      if (result.schema_version !== 1 || result.automatic_load !== false || result.automatic_engine_install !== false) invalid("Hub download start boundary is invalid");
      boundedString(result.batch_id, "Hub download batch ID", 80);
      const downloads = array(result.downloads, "Hub started downloads", 512);
      safeInteger(result.queued, "Hub queued count", 1, 512);
      if (downloads.length !== result.queued) invalid("Hub queued count differs");
      downloads.forEach(validateHubDownloadEntry);
      return result;
    },
    async hubDownloadCancel(downloadId, { signal = null } = {}) {
      return validateHubDownloadEntry(await applicationClient.invoke(
        MODEL_HUB_ACTIONS_PATH,
        requestOptions({ action: "cancel", download_id: downloadId }, EFFECT_TIMEOUT_MS, signal)
      ), 0);
    },
    async loadPresets({signal=null}={}) {
      const result=record(await applicationClient.invoke(MODEL_FLEET_PATH,readRequestOptions({action:"load_presets"},READ_TIMEOUT_MS,signal)),"Saved load setups");
      if(result.schema_version!==1 || result.starts_models!==false) invalid("Saved setup safety contract is invalid");
      const presets=array(result.presets,"Saved load setups",64);
      const names=new Set();
      for(const row of presets){
        record(row,"Saved setup"); boundedString(row.name,"Setup name",64);
        if(names.has(row.name)||typeof row.configuration_sha256!=="string"||!SHA256.test(row.configuration_sha256)) invalid("Saved setup identity is invalid");
        names.add(row.name); record(row.configuration,"Saved launch configuration");
      }
      return presets;
    },
    async saveLoadPreset(name,configuration,expectedSha256,{signal=null}={}) {
      const result=record(await applicationClient.invoke(MODEL_FLEET_PATH,requestOptions({action:"load_preset_save",name,configuration,expected_sha256:expectedSha256,confirmed:true},READ_TIMEOUT_MS,signal)),"Saved setup receipt");
      if(result.schema_version!==1||result.saved!==true||result.starts_models!==false||result.name!==name||typeof result.configuration_sha256!=="string"||!SHA256.test(result.configuration_sha256)) invalid("Saved setup receipt is invalid");
      return result;
    },
    async deleteLoadPreset(name,expectedSha256,{signal=null}={}) {
      const result=record(await applicationClient.invoke(MODEL_FLEET_PATH,requestOptions({action:"load_preset_delete",name,expected_sha256:expectedSha256,confirmed:true},READ_TIMEOUT_MS,signal)),"Removed setup receipt");
      if(result.schema_version!==1||typeof result.deleted!=="boolean"||result.starts_models!==false||result.name!==name) invalid("Removed setup receipt is invalid");
      return result;
    },
    async presets({ signal = null } = {}) {
      return validatePresets(await applicationClient.invoke(
        MODEL_FLEET_PATH,
        readRequestOptions({ action: "presets" }, READ_TIMEOUT_MS, signal)
      ));
    },
    async status({ signal = null } = {}) {
      return validateFleetStatus(await applicationClient.invoke(
        MODEL_FLEET_PATH,
        // L3: the whole status; a model's plain read of status gets the bounded summary instead.
        readRequestOptions({ action: "status", view: "full" }, READ_TIMEOUT_MS, signal)
      ));
    },
    async teamCatalog({ signal = null } = {}) {
      return validateTeamCatalog(await applicationClient.invoke(
        MODEL_FLEET_PATH,
        readRequestOptions({ action: "team_catalog" }, READ_TIMEOUT_MS, signal)
      ));
    },
    async teamPlan(request, { signal = null } = {}) {
      const selected = validateTeamRequest(request);
      return validateTeamPlan(await applicationClient.invoke(
        MODEL_FLEET_PATH,
        readRequestOptions({ action: "team_plan", ...selected }, READ_TIMEOUT_MS, signal)
      ), selected);
    },
    async teamApply(request, planSha256, idempotencyKey, { signal = null } = {}) {
      const selected = validateTeamRequest(request);
      if (typeof planSha256 !== "string" || !SHA256.test(planSha256)) throw new TypeError("planSha256 is invalid");
      const key = inputIdentifier(idempotencyKey, "idempotencyKey", ROUTE_REF);
      return validateTeamAdoption(await applicationClient.invoke(
        MODEL_FLEET_PATH,
        requestOptions({
          action: "team_apply",
          ...selected,
          reviewed_plan_sha256: planSha256,
          idempotency_key: key,
          confirmed: true
        }, EFFECT_TIMEOUT_MS, signal)
      ));
    },
    async teamStatus(adoptionId, { signal = null } = {}) {
      const selected = inputIdentifier(adoptionId, "adoption_id", ROUTE_REF);
      return validateTeamAdoption(await applicationClient.invoke(
        MODEL_FLEET_PATH,
        readRequestOptions({ action: "team_status", adoption_id: selected }, READ_TIMEOUT_MS, signal)
      ), selected);
    },
    async teamRelease(adoptionId, idempotencyKey, { signal = null } = {}) {
      const selected = inputIdentifier(adoptionId, "adoption_id", ROUTE_REF);
      const key = inputIdentifier(idempotencyKey, "idempotencyKey", ROUTE_REF);
      return validateTeamAdoption(await applicationClient.invoke(
        MODEL_FLEET_PATH,
        requestOptions({
          action: "team_release",
          adoption_id: selected,
          idempotency_key: key,
          confirmed: true
        }, EFFECT_TIMEOUT_MS, signal)
      ), selected);
    },
    async routes({ signal = null } = {}) {
      return validateRoutes(await applicationClient.invoke(
        MODEL_FLEET_PATH,
        readRequestOptions({ action: "routes" }, READ_TIMEOUT_MS, signal)
      ));
    },
    async routeStatus(instanceId, { signal = null } = {}) {
      const selected = inputIdentifier(instanceId, "instance_id", IDENTIFIER);
      const result = await applicationClient.invoke(
        MODEL_FLEET_PATH,
        readRequestOptions({ action: "route_status", instance_id: selected }, READ_TIMEOUT_MS, signal)
      );
      const route = validateRouteStatus(result, "model route status");
      if (route.instance_id !== selected) invalid("model route status crossed its requested identity");
      return route;
    },
    async loadPlan(configuration, { signal = null } = {}) {
      const selected = validateLaunchConfiguration(configuration);
      const result = await applicationClient.invoke(
        MODEL_FLEET_PATH,
        readRequestOptions({ action: "load_plan", configuration: selected }, LOAD_REVIEW_TIMEOUT_MS, signal)
      );
      return validateLoadPlan(result, selected);
    },
    async load(configuration, planSha256, idempotencyKey, { signal = null } = {}) {
      const selected = validateLaunchConfiguration(configuration);
      if (typeof planSha256 !== "string" || !SHA256.test(planSha256)) throw new TypeError("planSha256 is invalid");
      const key = inputIdentifier(idempotencyKey, "idempotencyKey", ROUTE_REF);
      const result = await applicationClient.invoke(
        MODEL_FLEET_PATH,
        requestOptions({
          action: "load",
          configuration: selected,
          reviewed_plan_sha256: planSha256,
          idempotency_key: key,
          confirmed: true
        }, MODEL_LOAD_TIMEOUT_MS, signal)
      );
      return validateLoadReceipt(result, planSha256, "load");
    },
    async release(instanceId, idempotencyKey, { signal = null } = {}) {
      const selected = inputIdentifier(instanceId, "instance_id", IDENTIFIER);
      const key = inputIdentifier(idempotencyKey, "idempotencyKey", ROUTE_REF);
      const result = await applicationClient.invoke(
        MODEL_FLEET_PATH,
        requestOptions({
          action: "route_release",
          instance_id: selected,
          idempotency_key: key,
          confirmed: true
        }, EFFECT_TIMEOUT_MS, signal)
      );
      const receipt = validateLoadReceipt(result, null, "release");
      if (receipt.route.instance_id !== selected) invalid("model release receipt crossed its target identity");
      return receipt;
    },
    async infer(request, { signal = null } = {}) {
      const selected = validateInferenceRequest(request);
      const result = await applicationClient.invoke(
        MODEL_INFERENCE_PATH,
        requestOptions(selected, EFFECT_TIMEOUT_MS, signal)
      );
      return validateInference(result, selected.session_id, selected.request_id);
    }
  });
}

function modelCatalogAvailability(value) {
  const catalog = record(value, "API capability catalog");
  const capabilities = array(catalog.capabilities, "API capabilities", 256);
  const capability = capabilities.find(
    (item) => item?.capability_id === MODEL_CATALOG_CAPABILITY_ID
  );
  if (!capability) {
    return Object.freeze({
      available: false,
      availability: "unavailable",
      lifecycleState: "not_declared",
      reason: "The models.catalog capability is not present in current API discovery."
    });
  }
  booleanValue(capability.authorized, "models.catalog authorization");
  const status = record(capability.status, "models.catalog status");
  if (!["available", "degraded", "unavailable"].includes(status.availability)) {
    invalid("models.catalog availability is invalid");
  }
  boundedString(status.lifecycle_state, "models.catalog lifecycle state", 128);
  booleanValue(status.accepts_requests, "models.catalog request acceptance");
  if (
    status.reason !== null && status.reason !== undefined &&
    (typeof status.reason !== "string" || status.reason.length > 1024 || CONTROL.test(status.reason))
  ) {
    invalid("models.catalog availability reason is invalid");
  }
  const available = capability.authorized && status.accepts_requests &&
    status.availability !== "unavailable";
  let reason = status.reason;
  if (!capability.authorized) {
    reason = "The current first-party session is not authorized to read models.catalog.";
  } else if (!status.accepts_requests && !reason) {
    reason = "The current models.catalog runtime does not accept requests.";
  } else if (!available && !reason) {
    reason = "The current models.catalog runtime is unavailable.";
  }
  return Object.freeze({
    available,
    availability: status.availability,
    lifecycleState: status.lifecycle_state,
    reason: reason || "The model list is available in pages."
  });
}

async function readModelCatalogAvailability(apiClient, signal) {
  return modelCatalogAvailability(await apiClient.discover({
    includeUnavailable: true,
    signal
  }));
}

function inputText(value, name, maximum, { allowEmpty = false } = {}) {
  if (
    typeof value !== "string" || value.length > maximum || CONTROL.test(value) ||
    (!allowEmpty && value.length === 0)
  ) throw new TypeError(`${name} must be bounded control-free text`);
  return value;
}

function inputIdentifier(value, name, pattern = IDENTIFIER) {
  if (typeof value !== "string" || !pattern.test(value)) throw new TypeError(`${name} is invalid`);
  return value;
}

function inputInteger(value, name, minimum, maximum) {
  const number = typeof value === "number" ? value : Number(value);
  if (!Number.isSafeInteger(number) || number < minimum || number > maximum) {
    throw new TypeError(`${name} must be a whole number between ${minimum} and ${maximum}`);
  }
  return number;
}

function inputNumber(value, name, minimum, maximum) {
  const number = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(number) || number < minimum || number > maximum) {
    throw new TypeError(`${name} must be between ${minimum} and ${maximum}`);
  }
  return number;
}

function mibToBytes(value, name, { allowZero = true } = {}) {
  const amount = inputInteger(value, name, allowZero ? 0 : 1, Math.floor(Number.MAX_SAFE_INTEGER / MIB));
  return amount * MIB;
}

function parseGpuReservations(value) {
  const text = inputText(String(value ?? ""), "GPU reservations", 8192, { allowEmpty: true }).trim();
  if (!text) return { gpuUuids: [], vramBytesByDevice: {} };
  const lines = text.split(/\r?\n/u).map((item) => item.trim()).filter(Boolean);
  if (lines.length > 32) throw new TypeError("GPU reservations may contain at most 32 devices");
  const gpuUuids = [];
  const vramBytesByDevice = {};
  for (const [index, line] of lines.entries()) {
    const separator = line.indexOf("=");
    if (separator < 1 || line.indexOf("=", separator + 1) !== -1) {
      throw new TypeError(`GPU reservation line ${index + 1} must use GPU-ID=MiB`);
    }
    const gpuId = line.slice(0, separator).trim();
    if (!GPU_ID.test(gpuId)) throw new TypeError(`GPU reservation line ${index + 1} has an invalid stable GPU identity`);
    if (Object.hasOwn(vramBytesByDevice, gpuId)) throw new TypeError("GPU reservation identities must be unique");
    gpuUuids.push(gpuId);
    vramBytesByDevice[gpuId] = mibToBytes(line.slice(separator + 1).trim(), `GPU ${gpuId} VRAM`, { allowZero: false });
  }
  return { gpuUuids, vramBytesByDevice };
}

function parseTensorSplit(value) {
  const text = inputText(String(value ?? ""), "tensor split", 1024, { allowEmpty: true }).trim();
  if (!text) return [];
  const entries = text.split(",").map((item) => item.trim()).filter(Boolean);
  if (entries.length > 32) throw new TypeError("tensor split has too many entries");
  return entries.map((item, index) => inputInteger(item, `tensor split ${index + 1}`, 1, Number.MAX_SAFE_INTEGER));
}

function validateLaunchConfiguration(value) {
  const configuration = record(boundedJson(value, "model launch configuration", 1024 * 1024), "model launch configuration");
  if (configuration.schema_version !== "1.0.0") throw new TypeError("configuration schema_version is invalid");
  inputIdentifier(configuration.instance_id, "instance_id", IDENTIFIER);
  const runtime = PRESET_RUNTIME[configuration.preset_ref];
  if (!runtime || configuration.engine !== runtime.engine || configuration.runtime_build !== runtime.runtimeBuild) {
    throw new TypeError("preset, engine, and runtime build do not match");
  }
  inputInteger(configuration.port, "private port", PRIVATE_PORT_MIN, PRIVATE_PORT_MAX);
  inputIdentifier(configuration.served_model_id, "served_model_id", SERVED_MODEL_ID);
  if (configuration.served_model_id.includes("..")) throw new TypeError("served_model_id must not contain path traversal syntax");
  const binding = record(configuration.model_binding, "model_binding");
  if (["vllm", "sglang", "exllamav3"].includes(runtime.engine)) {
    if (binding.kind !== "huggingface_snapshot") throw new TypeError(`${runtime.engine} requires a local Hugging Face snapshot binding`);
    inputIdentifier(binding.repository_id, "Hugging Face repository", HF_REPOSITORY_ID);
    if (typeof binding.revision !== "string" || !/^[0-9a-f]{40}$/.test(binding.revision)) {
      throw new TypeError("Hugging Face revision must be an exact 40-character commit SHA");
    }
  } else {
    if (["tqllm", "magnitude"].includes(runtime.engine) && (binding.kind !== "huggingface_file" || !binding.filename?.endsWith(".gguf"))) throw new TypeError("This engine requires one verified GGUF Hub file");
    if (runtime.engine === "strata" && binding.kind !== "huggingface_file") throw new TypeError(configuration.preset_ref === "local.strata-qwen36" ? "Strata Qwen3.6 requires one verified Hub GGUF file" : "Strata requires two verified Hub GGUF files");
    if (runtime.engine === "ninfer" && (binding.kind !== "huggingface_file" || !binding.filename?.endsWith(".ninfer"))) throw new TypeError("NInfer requires a verified .ninfer Hub file");
    if (binding.kind === "product_artifact") {
      if (typeof binding.artifact_id !== "string" || !ARTIFACT_ID.test(binding.artifact_id)) throw new TypeError("llama.cpp product artifact identity is invalid");
    } else if (binding.kind === "huggingface_file") {
      validateHubBinding(binding, "llama.cpp Hub binding");
    } else throw new TypeError("llama.cpp requires one exact product artifact or shared Hub file binding");
  }
  if (configuration.preset_ref === "local.strata-qwen36") {
    if (!binding.filename?.endsWith(".gguf") || /-\d{5}-of-\d{5}\.gguf$/.test(binding.filename) || configuration.companion_model_binding != null || configuration.draft_model_binding != null) throw new TypeError("Strata Qwen3.6 needs one complete MTP GGUF, with no second shard or separate draft.");
  } else if (runtime.engine === "strata") {
    const companion = validateHubBinding(configuration.companion_model_binding, "Strata second shard");
    if (!/-00001-of-00002\.gguf$/.test(binding.filename) ||
        companion.filename !== binding.filename.replace("-00001-of-00002.gguf", "-00002-of-00002.gguf") ||
        companion.repository_id !== binding.repository_id || companion.revision !== binding.revision ||
        companion.sha256 === binding.sha256) throw new TypeError("Strata needs both model shards from the same repository version, in the correct order.");
  } else if (runtime.engine === "tqllm") {
    if ((configuration.draft_model_binding == null) !== (configuration.companion_model_binding == null)) throw new TypeError("tqLLM draft and vocabulary must be selected together");
    if (configuration.companion_model_binding != null && !validateHubBinding(configuration.companion_model_binding,"tqLLM vocabulary").filename.endsWith(".txt")) throw new TypeError("tqLLM vocabulary must be a verified text file");
  } else if (configuration.companion_model_binding != null) throw new TypeError("A companion requires Strata shards or tqLLM vocabulary");
  if (configuration.projector_binding != null) {
    if (runtime.engine !== "llama_cpp") throw new TypeError("Projectors require llama.cpp.");
    const projector = record(configuration.projector_binding, "Projector binding");
    if (projector.kind === "huggingface_file") validateHubBinding(projector, "Projector Hub binding");
    else if (projector.kind !== "product_artifact" || !ARTIFACT_ID.test(projector.artifact_id)) throw new TypeError("Projector requires a verified GGUF artifact or Hub file.");
    if (canonicalJson(projector) === canonicalJson(binding)) throw new TypeError("Projector must differ from the language model.");
  }
  if (configuration.draft_model_binding != null) {
    const draft = record(configuration.draft_model_binding, "Draft binding");
    if (runtime.engine === "strata") validateHubBinding(draft, "Strata MTP draft");
    else if (runtime.engine === "tqllm") {
      if (!validateHubBinding(draft,"tqLLM draft").filename.endsWith(".gguf")) throw new TypeError("tqLLM draft must be a verified GGUF file");
    }
    else if (runtime.engine !== "vllm" || draft.kind !== "huggingface_snapshot") throw new TypeError("DFlash requires a local vLLM draft snapshot");
    inputIdentifier(draft.repository_id, "Draft repository", HF_REPOSITORY_ID);
    if (typeof draft.revision !== "string" || !/^[0-9a-f]{40}$/.test(draft.revision)) throw new TypeError("Draft revision must be an exact 40-character commit SHA");
    if (canonicalJson(draft) === canonicalJson(binding)) throw new TypeError("Draft must differ from the target model");
  }
  const roles = array(configuration.supported_roles, "supported_roles", ROLE_KINDS.length);
  if (roles.length === 0 || roles.some((role) => !ROLE_KINDS.includes(role)) || new Set(roles).size !== roles.length) {
    throw new TypeError("supported_roles must be a unique non-empty role selection");
  }
  inputInteger(configuration.capacity, "capacity", 1, 64);
  inputInteger(configuration.context_tokens, "context_tokens", 512, 2_097_152);
  const resources = record(configuration.resource_request, "resource_request");
  inputInteger(resources.cpu_millicores, "CPU millicores", 1, Number.MAX_SAFE_INTEGER);
  inputInteger(resources.ram_bytes, "RAM bytes", 1, Number.MAX_SAFE_INTEGER);
  inputInteger(resources.process_slots, "process slots", 1, Number.MAX_SAFE_INTEGER);
  for (const field of [
    "io_read_bytes_per_second", "io_write_bytes_per_second",
    "network_receive_bytes_per_second", "network_send_bytes_per_second"
  ]) inputInteger(resources[field], field, 0, Number.MAX_SAFE_INTEGER);
  const vram = record(resources.vram_bytes_by_device, "VRAM reservations");
  const gpus = array(configuration.gpu_uuids, "gpu_uuids", 32);
  if (Object.keys(vram).length !== gpus.length || gpus.some((gpu) => !GPU_ID.test(gpu) || !Object.hasOwn(vram, gpu))) {
    throw new TypeError("VRAM reservation identities must exactly match selected GPUs");
  }
  gpus.forEach((gpu) => inputInteger(vram[gpu], `${gpu} VRAM bytes`, 1, Number.MAX_SAFE_INTEGER));
  const providerSlots = record(resources.provider_slots_by_provider, "provider slots");
  if (Object.keys(providerSlots).length !== 0) throw new TypeError("local model routes cannot reserve provider slots");
  const options = record(configuration.engine_options, "engine_options");
  if (["tqllm", "magnitude"].includes(runtime.engine)) {
    if (gpus.length !== 1 || resources.process_slots < 2) throw new TypeError("Native inference needs one GPU and at least two process slots for supervised startup");
    if (runtime.engine === "magnitude") {
      if (configuration.served_model_id !== `hf:${binding.repository_id}/${binding.filename}`) throw new TypeError("Magnitude model ID must match the selected Hub file");
      inputInteger(configuration.capacity,"Magnitude concurrent requests",1,2);
      if (Object.keys(options).length !== 1) throw new TypeError("Magnitude option fields differ");
      inputInteger(options.load_timeout_seconds,"Model load deadline",30,1800);
    } else {
      const keys=["kv_cache_dtype","gpu_reserve_mib","prefill_chunk","gemm_rows","graph_cache","prompt_caching","reasoning","reasoning_budget","max_output_tokens"];
      if (Object.keys(options).length !== keys.length || keys.some(key=>!Object.hasOwn(options,key))) throw new TypeError("tqLLM option fields differ");
      if (options.kv_cache_dtype !== "q8" || !["on","off"].includes(options.reasoning) || typeof options.prompt_caching !== "boolean") throw new TypeError("tqLLM cache/reasoning options differ");
      for (const [key,low,high] of [["gpu_reserve_mib",512,1048576],["prefill_chunk",128,2048],["gemm_rows",256,8192],["graph_cache",0,128],["reasoning_budget",0,32768],["max_output_tokens",1,32768]]) inputInteger(options[key],key,low,high);
      if (options.prefill_chunk%128 || options.gemm_rows%128) throw new TypeError("tqLLM prefill and GEMM sizes must be multiples of 128");
      if (configuration.capacity>1 && options.prompt_caching) throw new TypeError("tqLLM persistent prompt caching needs one slot");
      if (Math.floor(configuration.context_tokens/configuration.capacity)<512) throw new TypeError("tqLLM needs at least 512 context tokens per slot");
    }
  } else if (configuration.preset_ref === "local.strata-qwen36") {
    const keys = ["gpu_reserve_mib", "prefill_tokens", "speculation_tokens", "reasoning_effort", "reasoning_budget"];
    if (Object.keys(options).length !== keys.length || keys.some(key => !Object.hasOwn(options,key))) throw new TypeError("Strata Qwen3.6 option fields differ");
    if (gpus.length !== 1 || configuration.capacity !== 1 || configuration.context_tokens > 131072) throw new TypeError("Strata Qwen3.6 currently supports one GPU and one request, up to 131072 context tokens");
    if (resources.ram_bytes < 8192*MIB || resources.process_slots < 4 || vram[gpus[0]] < 8192*MIB) throw new TypeError("Strata Qwen3.6 needs the full model size plus 8 GiB working RAM, 4 process slots and 8 GiB reserved VRAM. The load review checks the actual file size.");
    inputInteger(options.gpu_reserve_mib,"GPU free reserve MiB",512,131072);
    inputInteger(options.prefill_tokens,"Prefill tokens",0,4096);
    if (options.prefill_tokens%128) throw new TypeError("Prefill must be automatic (0) or a multiple of 128");
    inputInteger(options.speculation_tokens,"Embedded MTP tokens",0,4);
    inputInteger(options.reasoning_budget,"Reasoning token budget",0,32768);
    if (!["none","low","medium","high"].includes(options.reasoning_effort)) throw new TypeError("Choose a supported reasoning effort");
  } else if (runtime.engine === "strata") {
    const keys = ["kv_cache_dtype", "gpu_reserve_mib", "prefill_tokens", "speculation_tokens", "reasoning_effort", "reasoning_budget", ...(Object.hasOwn(options,"ple_io") ? ["ple_io"] : [])];
    if (Object.keys(options).length !== keys.length || keys.some(key => !Object.hasOwn(options,key))) throw new TypeError("Strata engine option fields differ");
    if (gpus.length !== 1 || configuration.capacity !== 1 || configuration.context_tokens > 262144) throw new TypeError("Strata requires one GPU and one sequence, at most 262144 context tokens");
    if (resources.ram_bytes < 8192*MIB || resources.process_slots < 4 || vram[gpus[0]] < 6144*MIB) throw new TypeError("Strata requires at least 8 GiB RAM, 4 process slots and 6 GiB reserved VRAM; larger models need more");
    if (options.kv_cache_dtype !== "int8" || !["none","low","medium","high"].includes(options.reasoning_effort)) throw new TypeError("Strata cache or reasoning effort is unsupported");
    inputInteger(options.gpu_reserve_mib,"GPU free reserve MiB",512,131072);
    inputInteger(options.prefill_tokens,"Prefill tokens",0,8192);
    if (options.prefill_tokens%128) throw new TypeError("Strata prefill must be automatic (0) or a multiple of 128");
    inputInteger(options.speculation_tokens,"MTP speculation tokens",0,4);
    inputInteger(options.reasoning_budget,"Reasoning token budget",0,32768);
    if (options.ple_io !== undefined && !["direct","mmap"].includes(options.ple_io)) throw new TypeError("Strata table reading must be Direct reads or System cache");
    if (Boolean(options.speculation_tokens) !== (configuration.draft_model_binding != null)) throw new TypeError("Strata MTP draft and speculation must be selected together");
  } else if (["exllamav3", "ninfer"].includes(runtime.engine)) {
    if (gpus.length !== 1) throw new TypeError("This runtime requires exactly one GPU");
    const keys = runtime.engine === "exllamav3" ? ["kv_cache_dtype", "chunk_size", "gpu_reserve_mib"] : ["kv_cache_dtype", "prefill_chunk", "host_kv_mib", "greedy"];
    if (Object.keys(options).length !== keys.length || keys.some(key => !Object.hasOwn(options, key))) throw new TypeError("Specialized engine option fields differ");
    if (runtime.engine === "exllamav3") {
      if (options.kv_cache_dtype !== "Q8") throw new TypeError("ExL3 currently supports the tested Q8 cache");
      inputInteger(options.chunk_size, "Chunk size", 128, 8192);
      if (options.chunk_size % 128) throw new TypeError("Chunk size must be a multiple of 128");
      inputInteger(options.gpu_reserve_mib, "GPU free reserve MiB", 256, 32768);
    } else {
      if (options.kv_cache_dtype !== "int8" || options.greedy !== true) throw new TypeError("NInfer currently supports the tested int8 greedy profile");
      inputInteger(configuration.capacity, "NInfer capacity", 1, 2);
      inputInteger(configuration.context_tokens, "NInfer context", 2048, 16384);
      inputInteger(options.prefill_chunk, "Prefill chunk", 128, 256);
      if (options.prefill_chunk % 128) throw new TypeError("Prefill chunk must be a multiple of 128");
      inputInteger(options.host_kv_mib, "Host KV MiB", 64, 4096);
      if (resources.ram_bytes < (8192 + options.host_kv_mib) * MIB) throw new TypeError(`NInfer requires at least ${8192 + options.host_kv_mib} MiB RAM: 8 GiB working memory plus host KV cache. Adjust the reservation before review.`);
      if (vram[gpus[0]] < 20480 * MIB) throw new TypeError("NInfer requires at least 20480 MiB (20 GiB) reserved GPU memory. Adjust the reservation before review.");
    }
  } else if (runtime.engine === "sglang") {
    const keys = ["dtype", "quantization", "kv_cache_dtype", "tool_parser", "reasoning_parser", "attention_backend", "linear_attention_backend", "prefix_caching", "enforce_eager", "gpu_memory_utilization_basis_points", "chunked_prefill_size", "max_total_tokens"];
    const optional = ["watchdog_timeout_seconds"];
    if (Object.keys(options).some(key => !keys.includes(key) && !optional.includes(key)) || keys.some(key => !Object.hasOwn(options, key))) throw new TypeError("SGLang engine option fields differ");
    if (Object.hasOwn(options, "watchdog_timeout_seconds")) inputInteger(options.watchdog_timeout_seconds, "SGLang watchdog seconds", 30, 1800);
    if (gpus.length === 0) throw new TypeError("SGLang requires at least one GPU reservation");
    if (!VLLM_DTYPES.includes(options.dtype)) throw new TypeError("SGLang dtype is unsupported");
    if (options.quantization !== null && (options.quantization === "" || !SGLANG_QUANTIZATIONS.includes(options.quantization))) throw new TypeError("SGLang quantization is unsupported");
    if (!SGLANG_KV_DTYPES.includes(options.kv_cache_dtype)) throw new TypeError("SGLang KV cache dtype is unsupported");
    for (const key of ["tool_parser", "reasoning_parser", "attention_backend", "linear_attention_backend"]) {
      if (options[key] !== null && (typeof options[key] !== "string" || !SAFE_OPTION.test(options[key]))) throw new TypeError(`SGLang ${key} is invalid`);
    }
    if (typeof options.prefix_caching !== "boolean" || typeof options.enforce_eager !== "boolean") throw new TypeError("SGLang boolean controls are invalid");
    inputInteger(options.gpu_memory_utilization_basis_points, "GPU utilization basis points", 1, 9500);
    inputInteger(options.chunked_prefill_size, "Chunked prefill size", 128, 131072);
    if (options.chunked_prefill_size % 128) throw new TypeError("SGLang chunked prefill must be a multiple of 128");
    if (options.max_total_tokens !== null) inputInteger(options.max_total_tokens, "Shared token pool limit", 512, 2_097_152 * 64);
  } else if (runtime.engine === "vllm") {
    validateVllmMultimodal(options);
    if ((configuration.draft_model_binding != null) !== (options.dflash_tokens != null)) throw new TypeError("DFlash tokens and a draft snapshot must be selected together");
    if (options.dflash_tokens != null) {
      if (typeof options.dflash_tokens !== "number") throw new TypeError("DFlash tokens must be a number");
      inputInteger(options.dflash_tokens, "DFlash tokens", 1, 16);
      if (options.trust_remote_code) throw new TypeError("DFlash uses native engine support; remote code is not enabled");
    }
    if (typeof (options.wsl_pin_memory ?? false) !== "boolean" || (options.wsl_pin_memory && options.dflash_tokens == null)) throw new TypeError("WSL pinned memory requires DFlash");
    if (gpus.length === 0) throw new TypeError("vLLM requires at least one GPU reservation");
    if (!VLLM_DTYPES.includes(options.dtype)) throw new TypeError("vLLM dtype is unsupported");
    if (options.quantization !== null && !VLLM_QUANTIZATIONS.includes(options.quantization)) throw new TypeError("vLLM quantization is unsupported");
    if (options.kv_cache_dtype !== null && !VLLM_KV_DTYPES.includes(options.kv_cache_dtype)) throw new TypeError("vLLM KV cache dtype is unsupported");
    if (options.tool_parser !== null && (typeof options.tool_parser !== "string" || !SAFE_OPTION.test(options.tool_parser))) {
      throw new TypeError("vLLM tool parser is invalid");
    }
    if (options.reasoning_parser != null && (typeof options.reasoning_parser !== "string" || !SAFE_OPTION.test(options.reasoning_parser))) {
      throw new TypeError("vLLM reasoning parser is invalid");
    }
    if (typeof options.trust_remote_code !== "boolean" || typeof options.enforce_eager !== "boolean" || typeof options.prefix_caching !== "boolean") {
      throw new TypeError("vLLM boolean controls are invalid");
    }
    if (options.trust_remote_code !== (typeof options.trust_remote_code_review_sha256 === "string")) {
      throw new TypeError("trust remote code requires exactly one review SHA and vice versa");
    }
    if (options.trust_remote_code && !SHA256.test(options.trust_remote_code_review_sha256)) {
      throw new TypeError("remote-code review SHA is invalid");
    }
    inputInteger(options.gpu_memory_utilization_basis_points, "GPU utilization basis points", 1, 9500);
    if (runtime.runtimeBuild === "hyperqwen" && (gpus.length !== 1 || !options.enforce_eager || !options.prefix_caching || options.kv_cache_dtype !== "bfloat16" || options.dtype !== "bfloat16" || options.quantization !== null || options.tool_parser !== "qwen3_coder" || options.reasoning_parser !== "qwen3" || options.trust_remote_code || options.dflash_tokens != null || options.limit_mm_per_prompt != null || options.mm_processor_kwargs != null)) throw new TypeError("HyperQwen requires its tested single-GPU eager/BF16 profile");
  } else {
    const cacheTypes = [options.kv_cache_dtype, options.kv_cache_dtype_v ?? null].filter((value) => value !== null);
    const allowedCacheTypes = llamaCacheTypes(runtime.runtimeBuild);
    if (cacheTypes.some((value) => value === "" || !allowedCacheTypes.includes(value))) throw new TypeError("llama.cpp KV cache dtype is unsupported by this runtime");
    const twoGpuFixedTurbo4 = runtime.runtimeBuild === "buun" && gpus.length === 2
      && options.kv_cache_dtype === "turbo4" && [null, "turbo4"].includes(options.kv_cache_dtype_v ?? null)
      && (options.split_mode ?? "layer") === "layer" && options.gpu_layers !== 0 && options.buun_vbr == null;
    if (cacheTypes.some((value) => !LLAMA_KV_DTYPES.includes(value)) && !twoGpuFixedTurbo4 && (gpus.length !== 1 || options.gpu_layers === 0)) {
      throw new TypeError("TurboQuant, TCQ and VBR require one selected GPU with offload, except qualified Buun TurboQuant 4 on two GPUs in Layer mode");
    }
    if (NATIVE_OPTION_BUILDS.includes(runtime.runtimeBuild) && (gpus.length !== 1 || options.gpu_layers === 0)) throw new TypeError("This optional runtime currently requires one GPU with offload");
    const compressedTail = cacheTypes.some(value => ["sjkvarn4", "kvarn4", "kvarn5"].includes(value));
    if (compressedTail !== (options.kv_tail_tokens != null)) throw new TypeError("Compressed cache needs a KV tail length. Other cache types do not use this setting.");
    if (options.kv_tail_tokens != null) {
      const tail = inputInteger(options.kv_tail_tokens, "Exact KV tail", 128, 131072);
      if (tail % 128 || tail >= Math.floor(configuration.context_tokens / configuration.capacity)) throw new TypeError("Exact KV tail must be a multiple of 128, smaller than each slot context");
    }
    if (options.reasoning_effort != null && (configuration.preset_ref !== "local.llama-cpp-stock-next" || !["minimal", "low", "medium", "high", "xhigh", "max"].includes(options.reasoning_effort))) throw new TypeError("Native reasoning effort requires the qualified stock-next runtime and a supported level");
    if (options.reasoning_effort != null && options.reasoning === "off") throw new TypeError("Native reasoning effort requires thinking enabled or auto");
    if (options.speculation != null && (configuration.preset_ref !== "local.llama-cpp-stock-next" || !["none", "mtp", "prompt_lookup"].includes(options.speculation))) throw new TypeError("Speculation requires the optional stock-next runtime");
    if ((options.cpu_expert_cache != null) !== (runtime.runtimeBuild === "expert-cache")) throw new TypeError("Expert slots require the separate expert-cache runtime");
    if (options.cpu_expert_cache != null) inputInteger(options.cpu_expert_cache, "Expert cache slots", 1, 256);
    if (cacheTypes.includes("vbr") !== (options.buun_vbr != null)) throw new TypeError("VBR requires explicit memory and quality controls; these controls require VBR");
    if (options.buun_vbr != null) {
      const vbr = record(options.buun_vbr, "VBR controls");
      const keys = ["vram_mib", "floor_bpv", "reclaim_floor_bpv", "reset_keep_fraction"];
      if (Object.keys(vbr).some(key => ![...keys, "codec", "entry"].includes(key)) || keys.some((key) => !Object.hasOwn(vbr, key))) throw new TypeError("VBR control fields are invalid");
      if (vbr.codec != null && !["auto", "turbo", "classic"].includes(vbr.codec)) throw new TypeError("VBR codec is invalid");
      if (vbr.entry != null && !["f16", "turbo8", "turbo4", "turbo3_tcq", "turbo2_tcq", "turbo1_tcq", "q8_0", "q4_0"].includes(vbr.entry)) throw new TypeError("VBR entry is invalid");
      if (["q8_0", "q4_0"].includes(vbr.entry) && vbr.codec !== "classic") throw new TypeError("Classic VBR entry requires the classic codec");
      if (vbr.codec === "classic" && vbr.entry != null && !["f16", "q8_0", "q4_0"].includes(vbr.entry)) throw new TypeError("Classic VBR codec requires an F16, Q8 or Q4 entry");
      const memory = inputInteger(vbr.vram_mib, "VBR memory MiB", 64, 1_048_576);
      for (const [key, low, high] of [["floor_bpv", 1.25, 16], ["reclaim_floor_bpv", 0, 16], ["reset_keep_fraction", 0, 1]]) {
        if (typeof vbr[key] !== "number" || !Number.isFinite(vbr[key]) || vbr[key] < low || vbr[key] > high) throw new TypeError(`VBR ${key} must be within ${low}..${high}`);
      }
      if (memory * MIB >= configuration.resource_request.vram_bytes_by_device[gpus[0]]) throw new TypeError("VBR memory must leave reserved VRAM for weights and compute");
    }
    if (typeof options.tool_template !== "boolean") throw new TypeError("llama.cpp tool template must be boolean");
    if (!["auto", "off", "on"].includes(options.reasoning)) throw new TypeError("llama.cpp reasoning mode is invalid");
    if (!options.tool_template && (options.reasoning !== "auto" || options.reasoning_budget !== null || options.reasoning_effort != null)) {
      throw new TypeError("llama.cpp reasoning controls require the tool template");
    }
    if (options.reasoning_budget !== null) inputInteger(options.reasoning_budget, "reasoning budget", -1, 2_097_152);
    if (options.threads !== null) inputInteger(options.threads, "llama.cpp threads", 1, 4_096);
    inputInteger(options.batch_size, "llama.cpp batch size", 1, 2_097_152);
    if (options.ubatch_size != null) inputInteger(options.ubatch_size, "Physical batch size", 1, options.batch_size);
    const flash = options.flash_attention ?? "auto", splitMode = options.split_mode ?? "layer";
    if (!["auto", "on", "off"].includes(flash)) throw new TypeError("Flash Attention must be Auto, On or Off");
    if (flash === "off" && cacheTypes.some(value => value !== "f16")) throw new TypeError("Quantized KV cache requires Flash Attention; choose Auto or On");
    if (typeof (options.mmap ?? true) !== "boolean" || typeof (options.mlock ?? false) !== "boolean") throw new TypeError("Model memory controls must be boolean");
    if (!["none", "layer", "row"].includes(splitMode)) throw new TypeError("Choose a supported GPU split mode");
    if (splitMode === "none" && gpus.length > 1) throw new TypeError("No split uses one GPU; select only the GPU to use");
    if (splitMode === "row" && (gpus.length < 2 || options.gpu_layers === 0)) throw new TypeError("Row split requires two or more selected GPUs with offload");
    if (options.main_gpu_uuid != null && (splitMode === "layer" || !gpus.includes(options.main_gpu_uuid))) throw new TypeError("Main GPU must be a selected stable GPU and uses None or Row split mode");
    if (options.gpu_layers !== "all") inputInteger(options.gpu_layers, "GPU layers", 0, 1_000_000);
    const split = array(options.tensor_split, "tensor split", 32);
    split.forEach((amount, index) => inputInteger(amount, `tensor split ${index + 1}`, 1, Number.MAX_SAFE_INTEGER));
    if (runtime.gpuPolicy === "forbidden" && (gpus.length !== 0 || options.gpu_layers !== 0 || split.length !== 0)) {
      throw new TypeError("The qualified stock llama.cpp runtime is CPU-only; GPU reservations, GPU layers, and tensor split are unavailable");
    }
    if (gpus.length > 1 && split.length !== gpus.length) throw new TypeError("multi-GPU llama.cpp requires one tensor split entry per GPU");
    if (gpus.length <= 1 && split.length) throw new TypeError("tensor split is only valid for multi-GPU llama.cpp");
    if (gpus.length === 0 && options.gpu_layers !== 0) throw new TypeError("CPU-only llama.cpp requires zero GPU layers");
  }
  return configuration;
}

function validateInferenceRequest(value) {
  const request = record(boundedJson(value, "model inference request", 1024 * 1024), "model inference request");
  if (request.action !== "invoke") throw new TypeError("model inference action is invalid");
  inputIdentifier(request.session_id, "session_id", ROUTE_REF);
  inputIdentifier(request.request_id, "request_id", MODEL_OPAQUE_ID);
  const messages = array(request.messages, "messages", 256);
  if (!messages.length) throw new TypeError("messages must not be empty");
  let imageCount=0;
  for (const [index, raw] of messages.entries()) {
    const message = record(raw, `message ${index}`);
    const fields = Object.keys(message);
    if (fields.some((field) => !["role", "content", "tool_calls", "tool_call_id", "image_artifact_ids"].includes(field))) {
      throw new TypeError(`message ${index} contains an unsupported field`);
    }
    if (!["system", "user", "assistant", "tool"].includes(message.role)) throw new TypeError(`message ${index} role is invalid`);
    if(Object.hasOwn(message,"image_artifact_ids")) {
      const images=array(message.image_artifact_ids,`message ${index} images`,2);imageCount+=images.length;
      if(images.some(id=>typeof id!=="string"||!ARTIFACT_ID.test(id))||(images.length&&message.role!=="user")||imageCount>2)throw new TypeError("Images must be saved artifact IDs on user messages, with at most two per request.");
    }
    const calls = Object.hasOwn(message, "tool_calls")
      ? array(message.tool_calls, `message ${index} tool_calls`, MAX_TOOL_CALLS)
      : [];
    const callIds = [];
    for (const [callIndex, rawCall] of calls.entries()) {
      const call = record(rawCall, `message ${index} tool call ${callIndex}`);
      if (
        Object.keys(call).length !== 3 ||
        !Object.hasOwn(call, "call_id") || !Object.hasOwn(call, "name") ||
        !Object.hasOwn(call, "arguments")
      ) throw new TypeError(`message ${index} tool call ${callIndex} fields are invalid`);
      inputIdentifier(call.call_id, `message ${index} tool call ${callIndex} ID`, MODEL_OPAQUE_ID);
      inputIdentifier(call.name, `message ${index} tool call ${callIndex} name`, MODEL_TOOL_NAME);
      record(call.arguments, `message ${index} tool call ${callIndex} arguments`);
      boundedJson(call.arguments, `message ${index} tool call ${callIndex} arguments`, 64 * 1024);
      callIds.push(call.call_id);
    }
    if (new Set(callIds).size !== callIds.length) throw new TypeError(`message ${index} tool call IDs must be unique`);
    if (calls.length && message.role !== "assistant") throw new TypeError(`message ${index} tool calls require the assistant role`);
    inputText(message.content, `message ${index} content`, MAX_MESSAGE_CHARS, { allowEmpty: message.role === "assistant" && calls.length > 0 });
    const toolCallId = Object.hasOwn(message, "tool_call_id") ? message.tool_call_id : null;
    if (toolCallId !== null) inputIdentifier(toolCallId, `message ${index} tool_call_id`, MODEL_OPAQUE_ID);
    if ((message.role === "tool") !== (toolCallId !== null)) {
      throw new TypeError(`message ${index} tool role requires exactly one tool_call_id`);
    }
  }
  inputInteger(request.max_output_tokens, "max_output_tokens", 1, 32_768);
  inputNumber(request.temperature, "temperature", 0, 2);
  if (Object.hasOwn(request, "top_p")) {
    inputNumber(request.top_p, "top_p", 0, 1);
    if (request.top_p === 0) throw new TypeError("top_p must be greater than 0");
  }
  if (Object.hasOwn(request, "top_k")) inputInteger(request.top_k, "top_k", 0, 1000);
  if (Object.hasOwn(request, "min_p")) inputNumber(request.min_p, "min_p", 0, 1);
  if (request.require_json_object !== true && request.require_json_object !== false) throw new TypeError("require_json_object must be boolean");
  if (request.stream !== false) throw new TypeError("this bounded Playground renderer requires stream=false");
  const tools = array(request.tools, "tools", 128);
  boundedJson(tools, "tools", MAX_TOOLS_BYTES);
  const toolNames = [];
  for (const [index, raw] of tools.entries()) {
    const tool = record(raw, `tool ${index}`);
    if (
      Object.keys(tool).some((key) => !["name", "description", "parameters", "strict"].includes(key)) ||
      !Object.hasOwn(tool, "name") || !Object.hasOwn(tool, "description") ||
      !Object.hasOwn(tool, "parameters")
    ) throw new TypeError(`tool ${index} fields are invalid`);
    if (Object.hasOwn(tool, "strict") && tool.strict !== null && typeof tool.strict !== "boolean") {
      throw new TypeError(`tool ${index} strict must be boolean or null`);
    }
    inputIdentifier(tool.name, `tool ${index} name`, MODEL_TOOL_NAME);
    const description = inputText(tool.description, `tool ${index} description`, 4096);
    if (!description.trim()) throw new TypeError(`tool ${index} description must not be blank`);
    const parameters = record(tool.parameters, `tool ${index} parameters`);
    const parameterFields = Object.keys(parameters).sort();
    if (parameterFields.join("\n") !== ["additionalProperties", "properties", "required", "type"].sort().join("\n")) {
      throw new TypeError(`tool ${index} parameters must be one closed object schema`);
    }
    if (parameters.type !== "object" || parameters.additionalProperties !== false) {
      throw new TypeError(`tool ${index} parameters must be a closed object`);
    }
    const properties = record(parameters.properties, `tool ${index} properties`);
    if (Object.keys(properties).length > 64) throw new TypeError(`tool ${index} has too many properties`);
    const required = array(parameters.required, `tool ${index} required properties`, 64);
    if (
      required.some((name) => typeof name !== "string") ||
      new Set(required).size !== required.length ||
      required.some((name) => !Object.hasOwn(properties, name))
    ) throw new TypeError(`tool ${index} required properties are invalid`);
    boundedJson(parameters, `tool ${index} parameters`, MAX_TOOL_SCHEMA_BYTES);
    toolNames.push(tool.name);
  }
  if (new Set(toolNames).size !== toolNames.length) throw new TypeError("tool names must be unique");
  if (!tools.length && messages.some((message) => message.role === "tool" || (message.tool_calls?.length ?? 0) > 0)) {
    throw new TypeError("tool transcript messages require tool definitions");
  }
  if (Object.hasOwn(request, "route_ref")) inputIdentifier(request.route_ref, "route_ref", ROUTE_REF);
  return request;
}

function humanize(value) {
  if (value === null || value === undefined || value === "") return "Unavailable";
  if (value === "orchestrator" || value === "sub_orchestrator") return "Team leader";
  if (value === "master_orchestrator") return "Main agent";
  if (value === "qualified") return "Checks passed";
  return String(value).replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatBytes(value) {
  if (!Number.isFinite(value) || value < 0) return "Unavailable";
  if (value === 0) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let amount = value;
  let index = 0;
  while (amount >= 1024 && index < units.length - 1) {
    amount /= 1024;
    index += 1;
  }
  const digits = amount >= 100 ? 0 : amount >= 10 ? 1 : 2;
  return `${amount.toFixed(digits)} ${units[index]}`;
}

// Downloaded Hub repositories (diffusers, ACE-Step and similar) arrive as many
// sibling files. Fold 2+ non-GGUF/non-.ninfer files sharing one exact
// (repository_id, revision) into a single repository entry; every loadable
// model file, standalone download and lone sibling stays an individual entry.
export function groupDownloadedLocalModels(models) {
  if (!Array.isArray(models) || models.length === 0) return [];
  const loadable = (model) => {
    const filename = typeof model?.filename === "string" ? model.filename : "";
    return filename.toLowerCase().endsWith(".gguf") || filename.endsWith(".ninfer");
  };
  const repositoryOf = (model) => typeof model?.repository_id === "string" && model.repository_id.trim()
    ? model.repository_id : null;
  const keyOf = (model) => JSON.stringify([model.repository_id, model.revision || ""]);
  const groups = new Map();
  for (const model of models) {
    if (loadable(model) || repositoryOf(model) === null) continue;
    const key = keyOf(model);
    const files = groups.get(key);
    if (files) files.push(model);
    else groups.set(key, [model]);
  }
  const result = [];
  const emitted = new Set();
  for (const model of models) {
    if (loadable(model) || repositoryOf(model) === null) {
      result.push({ kind: "file", model });
      continue;
    }
    const key = keyOf(model);
    const files = groups.get(key);
    if (files.length < 2) {
      result.push({ kind: "file", model });
      continue;
    }
    if (emitted.has(key)) continue;
    emitted.add(key);
    const first = files[0];
    const total = files.reduce((sum, file) => {
      const size = file.size_bytes;
      return typeof size === "number" && Number.isFinite(size) && size >= 0 ? sum + size : sum;
    }, 0);
    result.push({
      kind: "repository",
      repository_id: first.repository_id,
      revision: first.revision || "",
      source_origin: first.source_origin,
      total_size_bytes: total,
      files: files.slice()
    });
  }
  return result;
}

function safeError(error, fallback) {
  if (error instanceof Error && typeof error.message === "string" && error.message) return error.message;
  return fallback;
}

function uniqueIdentity(prefix, makeIdentity) {
  const raw = makeIdentity(prefix);
  return inputIdentifier(String(raw), `${prefix} identity`, ROUTE_REF);
}

function createElementFactory(documentRef) {
  return (tagName, className = "", text = null) => {
    const node = documentRef.createElement(tagName);
    if (className) node.className = className;
    if (text !== null && text !== undefined) node.textContent = String(text);
    return node;
  };
}

function makeButton(el, label, className = "button") {
  const result = el("button", className, label);
  result.type = "button";
  return result;
}

function chip(el, label, tone = "") {
  return el("span", `status-chip${tone ? ` ${tone}` : ""}`, label);
}

function toneFor(value) {
  const selected = String(value ?? "").toLowerCase();
  if (["ready", "available", "installed", "qualified", "completed", "nominal", "request_ready"].includes(selected)) return "ready";
  if (["failed", "unhealthy", "unsupported", "over_budget", "critical", "stop_failed", "start_failed"].includes(selected)) return "danger";
  if (["partial", "blocked", "pending_ar_qualification", "elevated", "stale", "saturated", "unknown_route_health"].includes(selected)) return "warning";
  return "info";
}

function stateList(el, entries) {
  const list = el("dl", "state-list");
  for (const [label, value] of entries) {
    const row = el("div");
    row.append(el("dt", "", label), el("dd", "", value ?? "Unavailable"));
    list.append(row);
  }
  return list;
}

function header(el, title, description, chips = []) {
  const result = el("header", "creator-workspace-header");
  const copy = el("div", "creator-workspace-heading");
  copy.append(el("span", "panel-kicker", "MODELS & ENGINES"), el("h2", "", title), el("p", "", description));
  const row = el("div", "creator-chip-row");
  chips.forEach((item) => row.append(chip(el, item.label, item.tone)));
  result.append(copy, row);
  return result;
}

let modelFieldIdentity = 0;
function field(el, label, control, help = "") {
  const shell = el("label", "creator-field");
  const caption = el("span", "creator-field-label", label);
  caption.id = `model-field-${++modelFieldIdentity}`;
  control.setAttribute("aria-labelledby", caption.id);
  shell.append(caption);
  if (help) {
    const note = el("small", "creator-field-help", help); note.id = `${caption.id}-help`;
    control.setAttribute("aria-describedby", note.id); shell.append(note);
  }
  shell.append(control);
  return shell;
}

function input(el, type, value, { min = null, max = null, step = null, placeholder = "" } = {}) {
  const control = el("input", "creator-input");
  control.type = type;
  control.value = value ?? "";
  if (min !== null) control.min = String(min);
  if (max !== null) control.max = String(max);
  if (step !== null) control.step = String(step);
  if (placeholder) control.placeholder = placeholder;
  return control;
}

function select(el, value, options) {
  const control = el("select", "creator-input");
  for (const [optionValue, label] of options) {
    const option = el("option", "", label);
    option.value = optionValue;
    option.selected = String(value) === String(optionValue);
    control.append(option);
  }
  control.value = String(value);
  return control;
}

function validateVllmMultimodal(options) {
  if (options.limit_mm_per_prompt != null) {
    const limits = record(options.limit_mm_per_prompt, "Media limits");
    for (const [key, value] of Object.entries(limits)) {
      if (!["image", "audio", "video"].includes(key)) throw new TypeError("Media limits accept image, audio and video counts.");
      inputInteger(value, `${key} limit`, 0, 64);
    }
  }
  if (options.mm_processor_kwargs == null) return;
  const value = record(options.mm_processor_kwargs, "Processor options");
  const pending = [[value, 0]]; let visited = 0;
  while (pending.length) {
    const [item, depth] = pending.pop();
    if (++visited > 256 || depth > 4) throw new TypeError("Processor options exceed their nesting or value limit.");
    if (Array.isArray(item)) {
      if (item.length > 64) throw new TypeError("Processor option arrays allow at most 64 values.");
      pending.push(...item.map(child => [child, depth + 1]));
    } else if (item && typeof item === "object") {
      const entries = Object.entries(item);
      if (entries.length > 32 || entries.some(([key]) => !/^[A-Za-z][A-Za-z0-9_]{0,63}$/u.test(key))) throw new TypeError("Processor options contain invalid field names.");
      if (entries.some(([key]) => ["trust_remote_code", "token", "cache_dir", "revision", "code_revision", "local_files_only"].includes(key))) throw new TypeError("Processor options cannot override model acquisition or code review.");
      pending.push(...entries.map(([, child]) => [child, depth + 1]));
    } else if ((typeof item === "string" && (item.length > 256 || /[\u0000-\u001f]/u.test(item))) ||
               (typeof item === "number" && !Number.isFinite(item)) ||
               (item !== null && !["string", "number", "boolean"].includes(typeof item))) throw new TypeError("Processor options must contain bounded JSON values.");
  }
  if (new TextEncoder().encode(JSON.stringify(value)).length > 8192) throw new TypeError("Processor options must fit within 8 KiB.");
}

function vllmMultimodalForm(form) {
  const options = {}, limits = {};
  for (const [key, fieldName] of [["image", "vllmImageLimit"], ["audio", "vllmAudioLimit"], ["video", "vllmVideoLimit"]]) {
    const text = String(form[fieldName] ?? "").trim();
    if (text) limits[key] = inputInteger(text, `${key} limit`, 0, 64);
  }
  if (Object.keys(limits).length) options.limit_mm_per_prompt = limits;
  const text = String(form.vllmMmProcessor ?? "").trim();
  if (text) options.mm_processor_kwargs = JSON.parse(text);
  validateVllmMultimodal(options);
  return options;
}

function textarea(el, value, rows = 5, placeholder = "") {
  const control = el("textarea", "creator-input creator-textarea");
  control.rows = rows;
  control.value = value ?? "";
  control.placeholder = placeholder;
  control.spellcheck = false;
  return control;
}

function setControlsDisabled(container, disabled) {
  if (!disabled) return;
  for (const tagName of ["input", "textarea", "select", "button"]) {
    for (const control of container.querySelectorAll(tagName)) control.disabled = true;
  }
}

function emptyPanel(el, title, description) {
  const result = el("section", "panel creator-error-panel");
  result.append(el("span", "panel-kicker", "CURRENT STATUS"), el("h3", "", title), el("p", "", description));
  return result;
}

function errorPanel(el, error, retry) {
  return errorState(error,{element:el,className:"creator-error-panel",fallback:"The model list could not be loaded.",onRetry:retry});
}

function jsonPanel(el, title, value) {
  const result = el("section", "panel creator-result-panel");
  result.append(el("span", "panel-kicker", title));
  const output = el("pre", "creator-json compact");
  const encoded = JSON.stringify(value, null, 2);
  output.textContent = encoded.length > 65_536 ? `${encoded.slice(0, 65_536)}\n... bounded display` : encoded;
  result.append(output);
  return result;
}

function activeLifecycle(reportError) {
  let mounted = true;
  let suspended = false;
  let epoch = 0;
  let controller = null;

  function begin() {
    controller?.abort();
    controller = new AbortController();
    epoch += 1;
    return { controller, epoch };
  }

  return Object.freeze({
    begin,
    current(selectedEpoch, selectedController) {
      return mounted && !suspended && !selectedController.signal.aborted && selectedEpoch === epoch;
    },
    report(context, error) {
      if (error?.name !== "AbortError") reportError(context, error);
    },
    get active() { return mounted && !suspended; },
    dispose() {
      mounted = false;
      epoch += 1;
      controller?.abort();
      controller = null;
    },
    suspend() {
      if (!mounted || suspended) return false;
      suspended = true;
      epoch += 1;
      controller?.abort();
      controller = null;
      return true;
    },
    resume() {
      if (!mounted || !suspended) return false;
      suspended = false;
      return true;
    }
  });
}

function mountResult(lifecycle, { draw, reload, onSuspend = () => {}, onResume = () => {}, onDispose = () => {} }) {
  return Object.freeze({
    dispose() { lifecycle.dispose(); onDispose(); },
    suspend() {
      if (!lifecycle.suspend()) return;
      onSuspend();
      draw();
    },
    resume() {
      if (!lifecycle.resume()) return;
      onResume();
      reload();
    },
    onProductState() {
      // Model workspaces use finite reads and explicit refresh only.
    }
  });
}

function createLibraryRenderer(context) {
  const { el, panel, client, apiClient, navigate, notify, reportError, shared } = context;
  return function renderModelsLibrary() {
    const lifecycle = activeLifecycle(reportError);
    const pollLifecycle = activeLifecycle(reportError);
    const credentialLifecycle = activeLifecycle(() => {});
    const credential = { open: false, phase: "idle", configured: null, feedback: "", error: "" };
    let credentialDraft = "";
    let credentialInput = null;
    let downloadView = null;
    let libraryMetrics = null;

    function resetCredentialUI() {
      credentialDraft = "";
      if (credentialInput) credentialInput.value = "";
      credentialInput = null;
      credential.phase = "idle";
      credential.configured = null;
      credential.feedback = "";
      credential.error = "";
    }

    async function requestCredential(action) {
      if (!credentialLifecycle.active || credential.phase === "pending") return;
      if (action === "save" && !validHubToken(credentialDraft)) return;
      const request = credentialLifecycle.begin();
      credential.phase = "pending";
      credential.feedback = "";
      credential.error = "";
      const options = { signal: request.controller.signal };
      try {
        const pending = action === "save"
          ? client.hubCredentialSave(credentialDraft, options)
          : action === "clear"
            ? client.hubCredentialClear(options)
            : client.hubCredentialStatus(options);
        draw();
        const result = await pending;
        if (!credentialLifecycle.current(request.epoch, request.controller)) return;
        credential.configured = result.configured;
        credential.phase = "ready";
        if (action !== "status") {
          credentialDraft = "";
          if (credentialInput) credentialInput.value = "";
          credential.feedback = action === "save" ? "Saved" : "Removed";
        }
      } catch {
        if (!credentialLifecycle.current(request.epoch, request.controller)) return;
        credential.phase = "error";
        credential.error = "The credential request failed. Retry to check the saved status.";
      }
      if (credentialLifecycle.current(request.epoch, request.controller)) draw();
    }

    function renderHubCredentials(hub) {
      if (credentialInput) credentialInput.value = "";
      const details = el("details", "creator-advanced");
      details.open = credential.open;
      details.append(el("summary", "", "Hugging Face access"));
      details.addEventListener("toggle", () => {
        if (!details.isConnected || !credentialLifecycle.active) return;
        credential.open = details.open;
        if (credential.open && credential.phase === "idle") void requestCredential("status");
      });
      const status = el("p", "", credential.configured === null
        ? "Token status: Not checked"
        : `Token status: ${credential.configured ? "Saved" : "Not set"}`);
      status.setAttribute("aria-live", "polite");
      details.append(status);
      if (credential.phase === "pending") details.append(el("p", "", "Loading…"));
      if (credential.error) {
        const error = el("p", "", credential.error);
        error.setAttribute("role", "status");
        const retry = makeButton(el, "Retry", "button secondary");
        retry.type = "button";
        retry.disabled = !credentialLifecycle.active || credential.phase === "pending";
        retry.addEventListener("click", () => void requestCredential("status"));
        details.append(error, retry);
      }
      if (credential.feedback) {
        const feedback = el("p", "", credential.feedback);
        feedback.setAttribute("role", "status");
        details.append(feedback);
      }
      const input = el("input", "creator-input");
      const label = field(el, "HF token", input);
      input.type = "password";
      input.maxLength = 512;
      input.autocomplete = "off";
      input.spellcheck = false;
      input.value = credentialDraft;
      credentialInput = input;
      input.disabled = !credentialLifecycle.active || credential.phase === "pending";
      const save = makeButton(el, "Save token", "button secondary");
      const remove = makeButton(el, "Remove token", "button secondary");
      save.type = "button";
      remove.type = "button";
      save.disabled = input.disabled || !validHubToken(credentialDraft);
      remove.disabled = input.disabled || credential.configured !== true;
      input.addEventListener("input", () => {
        if (!input.isConnected || !credentialLifecycle.active || credential.phase === "pending") return;
        credentialDraft = input.value;
        save.disabled = !validHubToken(credentialDraft);
      });
      save.addEventListener("click", () => void requestCredential("save"));
      remove.addEventListener("click", () => void requestCredential("clear"));
      const actions = el("div", "creator-actions");
      actions.append(save, remove);
      details.append(label, actions,
        el("p", "creator-field-help", "Some models also require access approval on Hugging Face."));
      const link = el("a", "button secondary", "Manage tokens");
      link.href = "https://huggingface.co/settings/tokens";
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      details.append(link);
      hub.append(details);
    }

    const state = {
      status: "loading",
      catalog: null,
      presets: null,
      availability: null,
      error: null,
      query: "",
      stale: false,
      hubQuery: "Qwen3.8 27B",
      hubType: "gguf",
      hubSort: "downloads",
      hubStatus: "idle",
      hubError: null,
      hubActivityError: null,
      hubInventoryError: null,
      removal: null,
      removalNotice: "",
      hubResults: null,
      hubRepository: null,
      hubCard:null, hubFileFilter:"", hubFilePage:0, hubRevisionRef:"", hubShowOtherFiles:false,
      hubPlan: null,
      hubConfirmed: false,
      directUrl: "", directFilename: "", directSha256: "", directMaxMiB: "16384", directTimeout: "3600",
      downloads: null,
      inventory: null
    };
    const requestedSearch = context.shared.pendingHubQuery ?? context.consumeModelSearch?.();
    context.shared.pendingHubQuery = null;
    if (typeof requestedSearch === "string" && requestedSearch.trim() && requestedSearch.length <= 256 && !/[\u0000-\u001f\u007f]/u.test(requestedSearch)) {
      state.hubQuery = requestedSearch; state.hubType = "all";
    }
    const requestedSource = context.shared.pendingHubSource ?? context.consumeModelSource?.();
    context.shared.pendingHubSource = null;
    const requestedUrl = context.consumeModelUrl?.();
    if (requestedUrl) {
      state.directUrl = inputText(requestedUrl.url, 'Model URL', 4096);
      state.directFilename = inputIdentifier(requestedUrl.filename, 'File name', HF_FILENAME);
    }
    if (requestedSource) {
      inputIdentifier(requestedSource.repository_id, "Model repository", HF_REPOSITORY_ID);
      inputText(requestedSource.filename, "Model filename", 1024);
      inputText(requestedSource.revision, "Model revision", 128);
      state.hubQuery = requestedSource.repository_id; state.hubType = "all";
    }
    let pollTimer = null;
    let inventoryAttemptAt = 0;
    let terminalDownloads = "";
    const inventoryRefreshMs = 60000;

    function terminalDownloadKey(downloads) {
      return JSON.stringify(downloads.downloads
        .filter(item => !["queued", "downloading"].includes(item.status))
        .map(item => [item.download_id, item.batch_id, item.status]).sort());
    }

    function applyFilter(root) {
      const query = state.query.trim().toLocaleLowerCase();
      const cards = Array.from(root.querySelectorAll("[data-model-search]"));
      let shown = 0;
      for (const card of cards) {
        const matches = !query || String(card.dataset.modelSearch || "").includes(query);
        card.hidden = !matches;
        if (matches) shown += 1;
      }
      const count = root.querySelector("[data-model-filter-count]");
      if (count) count.textContent = `${shown} of ${cards.length} models shown`;
    }

    function scheduleDownloadRefresh() {
      if (pollTimer !== null) clearTimeout(pollTimer);
      pollTimer = null;
      if (!lifecycle.active || !state.downloads) return;
      const delay = state.downloads.active > 0 ? 2000 : inventoryRefreshMs;
      pollTimer = setTimeout(() => {
        pollTimer = null;
        refreshDownloads(true, delay === inventoryRefreshMs);
      }, delay);
    }

    function renderHub(root) {
      const hub = el("section", "panel models-filter-panel");
      const heading = el("div", "models-summary-heading");
      const copy = el("div");
      copy.append(
        el("span", "panel-kicker", "LIVE MODEL HUB"),
        el("h2", "", "Hugging Face"),
        el("p", "", "Find models, choose files, and review downloads.")
      );
      const refresh = makeButton(el, state.hubStatus === "refreshing" ? "Refreshing…" : "Refresh activity", "button secondary");
      refresh.disabled = state.hubStatus !== "idle";
      refresh.addEventListener("click", () => refreshDownloads(false));
      heading.append(copy, refresh);
      hub.append(heading);
      renderHubCredentials(hub);

      const controls = el("div", "creator-form-grid two");
      const query = input(el, "search", state.hubQuery, { placeholder: "Model name or repository" });
      query.dataset.focusKey = "models.library.hub.query";
      query.maxLength = 256;
      query.addEventListener("input", () => { state.hubQuery = query.value; });
      const type = select(el, state.hubType, [
        ["gguf", "GGUF / llama.cpp"],
        ["safetensors", "Safetensors / vLLM / SGLang"],
        ["gptq", "GPTQ"],
        ["awq", "AWQ"],
        ["all", "All model formats"]
      ]);
      type.dataset.focusKey = "models.library.hub.type";
      type.addEventListener("change", () => { state.hubType = type.value; });
      const sort = select(el, state.hubSort, [
        ["downloads", "Most downloaded"],
        ["trendingScore", "Trending"],
        ["likes", "Most liked"],
        ["lastModified", "Recently updated"],
        ["createdAt", "Recently created"]
      ]);
      sort.dataset.focusKey = "models.library.hub.sort";
      sort.addEventListener("change", () => { state.hubSort = sort.value; });
      const search = makeButton(el, state.hubStatus === "searching" ? "Searching…" : "Search Hugging Face", "button primary");
      search.dataset.focusKey = "models.library.hub.search";
      search.disabled = state.hubStatus !== "idle";
      search.addEventListener("click", searchHub);
      controls.append(
        field(el, "Search", query),
        field(el, "Model format", type),
        field(el, "Sort", sort),
        search
      );
      hub.append(controls);
      const activity = el("p", "models-preflight-status", state.downloads
        ? `${state.downloads.active} active · ${state.downloads.queue_depth}/${state.downloads.queue_max} queued capacity · ${state.downloads.worker_count} workers`
        : "Download activity is loading.");
      activity.setAttribute("role", "status");
      activity.setAttribute("aria-live", "polite");
      hub.append(activity);
      if (state.hubError) hub.append(el("p", "inline-error", state.hubError));
      const progressErrors = el("div");
      hub.append(progressErrors);
      downloadView = { activity, errors: progressErrors, results: null };
      root.append(hub);

      if (requestedSource) {
        const handoff = el("section", "panel models-filter-panel");
        handoff.append(el("h3", "", "Model required by a workflow"),
          el("p", "creator-field-help", `${requestedSource.repository_id} · ${requestedSource.filename} · revision ${requestedSource.revision}`),
          el("p", "creator-field-help", "Review the model’s repository version, file and size before downloading. When it finishes, return to Workflows to select it."));
        const review = makeButton(el, "Review required file", "button secondary"); review.disabled = state.hubStatus !== "idle";
        review.addEventListener("click", () => reviewDownload([requestedSource.filename], false, requestedSource));
        handoff.append(review); root.append(handoff);
      }

      const direct = el("details", "panel creator-advanced");
      direct.open = Boolean(state.directUrl);
      direct.append(el("summary", "", "Download from a link"),
        el("p", "creator-field-help", "Use a public HTTPS file link. Downloads stay in managed storage. A SHA-256 from the publisher enables verified resume; without it, retries restart the file. Loading and installation are separate steps."));
      const directFields = el("div", "creator-form-grid two");
      for (const [key, label, type, help] of [
        ["directUrl", "Download URL", "url", "Signed links are kept only for this download."],
        ["directFilename", "Save as", "text", "For example: model-Q4_K_M.gguf"],
        ["directMaxMiB", "Size limit (MiB)", "number", "Download stops at this limit. Temporary disk use can reach twice this amount."],
        ["directSha256", "Publisher SHA-256 (optional)", "text", "64 hexadecimal characters."],
        ["directTimeout", "Time limit (seconds)", "number", "1-86400 seconds; default 1 hour."]
      ]) {
        const control = input(el, type, state[key]);
        if (type === "number") { control.min = "1"; control.max = key === "directTimeout" ? "86400" : "262144"; control.step = "1"; }
        else control.maxLength = key === "directUrl" ? 8192 : key === "directSha256" ? 64 : 255;
        control.dataset.focusKey = `models.library.${key}`;
        control.disabled = state.hubStatus !== "idle";
        control.addEventListener("input", () => {
          state[key] = control.value;
          if (state.hubPlan) { state.hubPlan = null; state.hubConfirmed = false; draw();
            panel().querySelector(`[data-focus-key="models.library.${key}"]`)?.focus?.(); }
        });
        directFields.append(field(el, label, control, help));
      }
      const reviewUrl = makeButton(el, "Review link", "button secondary");
      reviewUrl.disabled = state.hubStatus !== "idle";
      reviewUrl.addEventListener("click", reviewDirectUrl);
      direct.append(directFields, reviewUrl);
      root.append(direct);

      if (state.hubResults) {
        const results = el("section", "models-route-grid");
        results.setAttribute("aria-label", "Live Hugging Face search results");
        if (!state.hubResults.models.length) {
          results.append(emptyPanel(el, "No Hub results", "Try a broader model name or another format filter."));
        }
        for (const model of state.hubResults.models) {
          const card = el("article", "panel models-route-card");
          const browse = makeButton(el, "Browse exact files", "button secondary");
          browse.disabled = state.hubStatus !== "idle";
          browse.addEventListener("click", () => browseRepository(model.repository_id));
          card.append(
            el("span", "panel-kicker", model.gated ? "GATED" : "CHECK ACCESS"),
            el("h3", "", model.repository_id),
            stateList(el, [
              ["Downloads", model.downloads.toLocaleString()],
              ["Likes", model.likes.toLocaleString()],
              ["Pipeline", model.pipeline_tag || "Not declared"],
              ["Search source", "Live Hugging Face"]
            ]),
            browse
          );
          results.append(card);
        }
        root.append(results);
      }

      if (state.hubRepository) {
        const repository = el("section", "panel models-runtime-boundary");
        repository.dataset.hubRepository = state.hubRepository.repository_id;
        repository.append(
          el("span", "panel-kicker", "MODEL FILE VERSION"),
          el("h2", "", state.hubRepository.repository_id),
          stateList(el, [
            ["Commit", state.hubRepository.revision],
            ["Files", state.hubRepository.file_count],
            ["Downloads", state.hubRepository.downloads.toLocaleString()],
            ["Gated", state.hubRepository.gated ? "Yes" : "No"],
            ["Architecture", state.hubRepository.architecture || state.hubRepository.gguf_architecture || "Not declared"],
            ["Variant", state.hubRepository.architecture_variant === "mixture_of_experts" ? "MoE (declared)" : state.hubRepository.architecture_variant === "dense" ? "Dense (declared)" : "Not declared"]
          ])
        );
        const revisionInput=input(el,"text",state.hubRevisionRef,{placeholder:"main, a quantization branch, or a commit",maxLength:128});
        revisionInput.disabled=state.hubStatus!=="idle";
        revisionInput.addEventListener("input",()=>{state.hubRevisionRef=revisionInput.value;});
        const browseRevision=makeButton(el,"Browse revision","button secondary");
        browseRevision.disabled=state.hubStatus!=="idle";
        browseRevision.addEventListener("click",()=>browseRepository(state.hubRepository.repository_id,state.hubRevisionRef.trim()||null));
        repository.append(field(el,"Revision (optional)",revisionInput,"Browse the repository to select a version before reviewing the download."),browseRevision);
        const readCard=makeButton(el,state.hubStatus==="reading_card"?"Reading model card...":"Read model card","button secondary");
        readCard.disabled=state.hubStatus!=="idle";
        readCard.addEventListener("click",readModelCard);repository.append(readCard);
        if(state.hubCard){
          const card=el("pre","creator-field-help",state.hubCard.found?state.hubCard.content:"No README.md is present at this revision.");
          card.classList.add("ar-model-card-scroll");
          repository.append(card);
          if(state.hubCard.truncated)repository.append(el("p","creator-field-help","Model card preview is limited to 256 KiB."));
        }
        const filter=input(el,"search",state.hubFileFilter,{placeholder:"e.g. Q4_K_M or mmproj",maxLength:256});
        filter.addEventListener("input",()=>{state.hubFileFilter=filter.value;});
        const filterFiles=makeButton(el,"Filter files","button secondary");
        const applyFilter=()=>{state.hubFilePage=0;draw();};
        filterFiles.addEventListener("click",applyFilter);filter.addEventListener("keydown",event=>{if(event.key==="Enter"){event.preventDefault();applyFilter();}});
        repository.append(field(el,"File name",filter),filterFiles);
        repository.append(checkboxControl(el,state.hubShowOtherFiles,"Show supporting and other files",checked=>{state.hubShowOtherFiles=checked;state.hubFilePage=0;draw();}));
        const weights = state.hubRepository.files.filter((file) => (state.hubShowOtherFiles || file.kind !== "metadata") && file.filename.toLocaleLowerCase().includes(state.hubFileFilter.trim().toLocaleLowerCase()));
        state.hubFilePage=Math.min(state.hubFilePage,Math.max(0,Math.ceil(weights.length/50)-1));
        const fileStart=state.hubFilePage*50;
        const paging=el("div","creator-actions");
        paging.append(el("span","creator-field-help",weights.length?`Files ${fileStart+1}-${Math.min(fileStart+50,weights.length)} of ${weights.length}`:"No matching weight files"));
        for(const [label,delta,disabled]of [["Previous files",-1,state.hubFilePage===0],["Next files",1,fileStart+50>=weights.length]]){
          const button=makeButton(el,label,"button secondary");button.disabled=disabled;button.addEventListener("click",()=>{state.hubFilePage+=delta;draw();});paging.append(button);
        }
        repository.append(paging);
        const fileGrid = el("section", "models-route-grid");
        for (const file of weights.slice(fileStart,fileStart+50)) {
          const card = el("article", "panel models-route-card");
          const review = makeButton(el, "Review download", "button secondary");
          review.disabled = state.hubStatus !== "idle" || file.size_bytes === null;
          review.addEventListener("click", () => reviewDownload([file.filename], false));
          card.append(
            el("span", "panel-kicker", file.kind === "metadata" ? "SUPPORTING / OTHER FILE" : file.kind.toUpperCase()),
            el("h3", "", file.filename),
            stateList(el, [
              ["Size", file.size_bytes === null ? "Unknown" : formatBytes(file.size_bytes)],
              ["Exact LFS SHA-256", file.sha256 || "Computed during download"],
              ["Automatic load", "No"]
            ]),
            review
          );
          fileGrid.append(card);
        }
        if (!weights.length) fileGrid.append(emptyPanel(el, "No matching weight files", "Try another filename filter or show supporting and other files for additional model formats."));
        repository.append(fileGrid);
        if (state.hubRepository.files.length <= 512) {
          const snapshot = makeButton(el, `Review full snapshot (${state.hubRepository.file_count} files)`, "button secondary");
          snapshot.disabled = state.hubStatus !== "idle";
          snapshot.addEventListener("click", () => reviewDownload(state.hubRepository.files.map((file) => file.filename), true));
          repository.append(snapshot);
        }
        root.append(repository);
      }

      if (state.hubPlan) {
        const plan = el("section", "models-preflight");
        plan.append(
          el("span", "panel-kicker", "NO-EFFECT DOWNLOAD REVIEW"),
          el("h3", "", `${state.hubPlan.file_count} exact file${state.hubPlan.file_count === 1 ? "" : "s"}`),
          stateList(el, [
              ["Source", state.hubPlan.repository_id || state.hubPlan.source_origin],
              ["Commit / content identity", state.hubPlan.revision || state.hubPlan.files[0]?.sha256 || "SHA-256 computed on completion"],
            ["Known transfer", formatBytes(state.hubPlan.known_total_bytes)],
            ["Unknown sizes", state.hubPlan.unknown_size_count],
            ["Storage", "One shared cache copy"],
            ["Automatic load / install", "No / No"],
            ["Plan digest", state.hubPlan.plan_sha256]
          ])
        );
        if (state.hubPlan.plan_kind === "direct_url") plan.append(stateList(el, [
          ["Maximum download", formatBytes(state.hubPlan.maximum_bytes)],
          ["Maximum temporary disk use", formatBytes(state.hubPlan.maximum_disk_bytes)],
          ["Time limit", `${state.hubPlan.timeout_seconds} seconds`]
        ]));
        const consent = checkboxControl(el, state.hubConfirmed, "Download the files in this reviewed plan", (checked) => {
          state.hubConfirmed = checked;
          draw();
        });
        const start = makeButton(el, state.hubStatus === "starting" ? "Starting…" : "Start reviewed download", "button primary");
        start.disabled = !state.hubConfirmed || state.hubStatus !== "idle";
        start.addEventListener("click", startDownload);
        const actions = el("div", "creator-actions");
        actions.append(consent, start);
        plan.append(actions);
        root.append(plan);
      }

      const progress = el("div", "creator-workspace-stack");
      downloadView.results = progress;
      root.append(progress);
      drawDownloadProgress();
    }

    function drawDownloadProgress() {
      if (!downloadView?.results) return;
      const { activity, errors, results } = downloadView;
      activity.textContent = state.downloads
        ? `${state.downloads.active} active · ${state.downloads.queue_depth}/${state.downloads.queue_max} queued capacity · ${state.downloads.worker_count} workers`
        : "Download activity is loading.";
      errors.replaceChildren();
      if (state.hubActivityError) errors.append(el("p", "inline-error", state.hubActivityError));
      if (state.hubInventoryError) errors.append(el("p", "inline-error", state.hubInventoryError));
      if (libraryMetrics) libraryMetrics.replaceChildren(
        chip(el, `${state.catalog.models.length} configured`, "info"),
        chip(el, `${state.inventory?.returned ?? 0} downloaded`, "info"),
        chip(el, `${state.downloads?.active ?? 0} downloading`, "info")
      );
      results.replaceChildren();
      renderHubActivity(results);
    }

    async function removeModel(model, apply = false) {
      if (!lifecycle.active || state.hubStatus !== "idle") return;
      const reviewed = state.removal;
      if (apply && (!reviewed || reviewed.model !== model || reviewed.review.blockers.length ||
          (reviewed.review.references.length && !reviewed.also))) return;
      const request = beginHubRequest();
      state.hubStatus = apply ? "removing" : "reviewing";
      state.removal = null;
      state.removalNotice = "";
      state.hubError = null;
      draw();
      try {
        if (!apply) {
          const review = await client.hubRemoveReview(model, request.controller.signal);
          if (lifecycle.current(request.epoch, request.controller)) state.removal = { model, review, also: false };
        } else {
          const result = await client.hubRemove(model, reviewed.review, reviewed.also, request.controller.signal);
          if (!lifecycle.current(request.epoch, request.controller)) return;
          const names = (rows) => rows.map(r => r.kind + " " + r.name).join(", ");
          const words = [result.status === "removed" ? "Removed " + model.filename + "." :
            "Removal incomplete. " + result.error + ". Model file " + (result.model_file_present ? "remains." : "removed."),
            "Freed " + formatBytes(result.model_disk_freed_bytes) + " on the model disk."];
          if (result.status === "removed" && result.files?.length > 1)
            words.push("Removed files: " + result.files.map(file => file.filename).join(", ") + ".");
          if (result.references_removed.length) words.push("Removed references: " + names(result.references_removed) + ".");
          if (result.references_remaining?.length) words.push("Remaining: " + names(result.references_remaining) + ".");
          if (result.references_unverified?.length) words.push("Could not verify: " + names(result.references_unverified) + ".");
          if (result.status === "incomplete" && result.receipt_present) words.push("The download receipt remains.");
          if (result.artifact_manifest_present === false && result.model_file_present)
            words.push("The artifact store still has pending file cleanup.");
          if (result.artifact_leftover) words.push(result.artifact_leftover.path + " (" + formatBytes(result.artifact_leftover.size_bytes) + ").");
          if (result.files_remaining?.length) words.push("Files remaining: " + result.files_remaining.join(", ") + ".");
          if (result.retained_by_other_downloads) words.push("Another download receipt still owns the shared file.");
          if (result.give_back) words.push(result.give_back.words, result.give_back.where);
          if (result.log_error) words.push(result.log_error);
          state.removalNotice = words.join(" ");
        }
      } catch (error) {
        if (lifecycle.current(request.epoch, request.controller)) state.hubError = safeError(error, "Refresh to check model removal.");
      } finally {
        if (lifecycle.current(request.epoch, request.controller)) {
          state.hubStatus = "idle";
          draw();
          if (apply) await refreshDownloads(false);
        }
      }
    }

    function renderHubActivity(root) {
      for (const row of state.inventory?.pending_removals || []) {
        const orphan = row.artifact_leftover;
        root.append(el("p", "", row.filename + " — removal being finished" + (row.error ? ". " + row.error : "") +
          (orphan ? " " + orphan.path + " (" + formatBytes(orphan.size_bytes) + ")" : "")));
      }
      if (state.removalNotice) root.append(el("p", "models-preflight-status", state.removalNotice));
      if (state.removal) {
        const selection = state.removal;
        const { review, model } = selection;
        const panel = el("section", "panel");
        panel.append(el("h3", "", "Remove " + model.filename + "?"),
          el("p", "", (model.repository_id || model.source_origin) + " · " + formatBytes(review.model.size_bytes)));
        for (const file of review.files) panel.append(el("p", "", file.filename + " (" + formatBytes(file.size_bytes) + ")"));
        for (const words of review.advisories || []) panel.append(el("p", "", words));
        for (const ref of review.references) panel.append(el("p", "", ref.kind + " " + ref.name));
        if (review.references.length) panel.append(checkboxControl(el, selection.also,
          "Also remove the listed references", checked => { selection.also = checked; drawDownloadProgress(); }));
        for (const words of review.blockers) panel.append(el("p", "inline-error", words));
        const confirm = makeButton(el, "Confirm removal", "button primary");
        confirm.disabled = review.blockers.length > 0 || (review.references.length > 0 && !selection.also);
        confirm.addEventListener("click", () => removeModel(model, true));
        const cancel = makeButton(el, "Keep model", "button secondary");
        cancel.addEventListener("click", () => { state.removal = null; drawDownloadProgress(); });
        panel.append(confirm, cancel);
        root.append(panel);
      }
      if (state.downloads?.downloads.length) {
        const activityPanel = el("details", "panel creator-advanced");
        activityPanel.open = state.downloads.active > 0;
        activityPanel.append(el("summary", "", `Download activity (${state.downloads.downloads.length})`));
        const grid = el("section", "models-route-grid");
        for (const download of state.downloads.downloads) {
          const card = el("article", "panel models-route-card");
          const expected = download.expected_size;
          const percent = expected && expected > 0 ? Math.min(100, download.bytes_downloaded / expected * 100).toFixed(1) : null;
          card.append(
            el("span", "panel-kicker", download.status.toUpperCase()),
            el("h3", "", download.filename),
            stateList(el, [
              ["Source", download.repository_id || download.source_origin],
              ["Progress", `${formatBytes(download.bytes_downloaded)}${expected ? ` / ${formatBytes(expected)} (${percent}%)` : ""}`],
              ["Digest", download.sha256 || "Pending"],
              ["Private path", "Not exposed"]
            ])
          );
          if (["queued", "downloading"].includes(download.status)) {
            const cancel = makeButton(el, "Cancel", "button secondary");
            cancel.disabled = state.hubStatus !== "idle";
            cancel.addEventListener("click", () => cancelDownload(download.download_id));
            card.append(cancel);
          }
          if (download.status === "complete" && download.binding && (download.kind === "gguf" || download.binding.filename?.endsWith(".ninfer"))) {
            const use = makeButton(el, "Use in Load local", "button primary");
            use.addEventListener("click", () => useHubBinding(download.binding));
            card.append(use);
            if (download.kind === "gguf") card.append(projectorButton(download.binding));
          }
          if (download.error) card.append(el("p", "inline-error", download.error));
          grid.append(card);
        }
        activityPanel.append(grid);
        root.append(activityPanel);
      }

      if (state.inventory?.models.length) {
        const local = el("details", "panel creator-advanced");
        local.append(el("summary", "", `Downloaded local models (${state.inventory.returned}${state.inventory.has_more ? "+" : ""})`));
        const grid = el("section", "models-route-grid");
        for (const entry of groupDownloadedLocalModels(state.inventory.models)) {
          if (entry.kind === "repository") {
            const card = el("article", "panel models-route-card");
            card.append(
              el("h3", "", entry.repository_id),
              stateList(el, [
                ["Source", entry.repository_id],
                ["Commit", entry.revision || "—"],
                ["Files", `${entry.files.length} files`],
                ["Total size", formatBytes(entry.total_size_bytes)],
                ["Storage", "Shared single copy"]
              ])
            );
            const files = el("details", "creator-advanced");
            files.append(el("summary", "", `Files (${entry.files.length})`));
            const list = el("ul", "models-token-list");
            for (const file of entry.files) {
              const row = el("li");
              const remove = makeButton(el, "Remove", "button secondary");
              remove.disabled = state.hubStatus !== "idle";
              remove.addEventListener("click", () => removeModel(file));
              row.append(el("span", "", `${file.filename} · ${formatBytes(file.size_bytes)}`), remove);
              list.append(row);
            }
            files.append(list);
            card.append(files);
            grid.append(card);
            continue;
          }
          const model = entry.model;
          const card = el("article", "panel models-route-card");
          const use = makeButton(el, "Use in Load local", "button primary");
          use.addEventListener("click", () => useHubBinding(model.binding));
          card.append(
            el("h3", "", model.filename),
            stateList(el, [
              ["Source", model.repository_id || model.source_origin],
              ["Commit / artifact", model.revision || model.binding.artifact_id],
              ["Size", formatBytes(model.size_bytes)],
              ["Storage", "Shared single copy"]
            ]),
            ...(model.filename.toLowerCase().endsWith(".gguf") ? [use, projectorButton(model.binding)] : model.filename.endsWith(".ninfer") ? [use] : [])
          );
          const remove = makeButton(el, "Remove", "button secondary");
          remove.disabled = state.hubStatus !== "idle";
          remove.addEventListener("click", () => removeModel(model));
          card.append(remove);
          grid.append(card);
        }
        local.append(grid);
        root.append(local);
      }
    }

    function beginHubRequest() {
      // Foreground Hub work can supersede a full refresh of retained data.
      // Settle its loading state before invalidating the old request epoch.
      if (state.status === "loading") {
        state.status = state.catalog === null ? "idle" : "stale";
        state.stale = state.catalog !== null;
      }
      return lifecycle.begin();
    }

    function searchHub() {
      if (!lifecycle.active || state.hubStatus !== "idle") return Promise.resolve(null);
      const request = beginHubRequest();
      state.hubStatus = "searching";
      state.hubError = null;
      state.hubPlan = null;
      draw();
      return client.hubSearch(state.hubQuery.trim(), state.hubType, state.hubSort, 20, { signal: request.controller.signal }).then((result) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.hubResults = result;
        state.hubRepository = null;
        state.hubStatus = "idle";
        draw();
        return result;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Model Hub search", error);
        state.hubError = safeError(error, "Live Hugging Face search failed.");
        state.hubStatus = "idle";
        draw();
        return null;
      });
    }

    function browseRepository(repositoryId, revision = null) {
      if (!lifecycle.active || state.hubStatus !== "idle") return Promise.resolve(null);
      const request = beginHubRequest();
      state.hubStatus = "browsing";
      state.hubError = null;
      state.hubPlan = null;
      draw();
      state.hubRevisionRef=revision||"";
      return client.hubInfo(repositoryId, { signal: request.controller.signal, revision }).then((result) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.hubRepository = result;
        state.hubCard=null;state.hubFileFilter="";state.hubFilePage=0;
        state.hubStatus = "idle";
        draw();
        panel().querySelector('[data-hub-repository]')?.scrollIntoView?.({ block: "start" });
        return result;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Model Hub repository", error);
        state.hubError = safeError(error, "Repository files could not be read.");
        state.hubStatus = "idle";
        draw();
        return null;
      });
    }

    async function readModelCard() {
      if(!lifecycle.active||state.hubStatus!=="idle"||!state.hubRepository)return;
      const request=beginHubRequest(),repository=state.hubRepository;
      state.hubStatus="reading_card";state.hubError=null;draw();
      try{
        const card=await client.hubModelCard(repository.repository_id,repository.revision,{signal:request.controller.signal});
        if(!lifecycle.current(request.epoch,request.controller))return;
        state.hubCard=card;
      }catch(error){if(lifecycle.current(request.epoch,request.controller))state.hubError=safeError(error,"Model card could not be read.");}
      if(lifecycle.current(request.epoch,request.controller)){state.hubStatus="idle";draw();}
    }

    async function reviewDirectUrl() {
      if (!lifecycle.active || state.hubStatus !== "idle") return;
      let payload;
      try {
        const url = new URL(state.directUrl.trim());
        if (url.protocol !== "https:" || url.username || url.password || url.hash || (url.port && url.port !== "443")) throw new TypeError("Use a public HTTPS file link without user credentials.");
        payload = { url: url.href, filename: inputIdentifier(state.directFilename.trim(), "File name", HF_FILENAME),
          maximum_bytes: inputInteger(state.directMaxMiB, "Size limit MiB", 1, 262144) * 1024 ** 2,
          sha256: state.directSha256.trim() ? inputIdentifier(state.directSha256.trim().toLowerCase(), "Publisher SHA-256", SHA256) : null,
          timeout_seconds: inputInteger(state.directTimeout, "Time limit", 1, 86400) };
      } catch (error) { state.hubError = safeError(error, "Check the download fields."); draw(); return; }
      const request = beginHubRequest();
      state.hubStatus = "reviewing"; state.hubError = null; state.hubPlan = null; state.hubConfirmed = false; draw();
      try {
        const plan = await client.hubUrlReview(payload, { signal: request.controller.signal });
        if (!lifecycle.current(request.epoch, request.controller)) return;
        state.hubPlan = plan;
      } catch (error) {
        if (lifecycle.current(request.epoch, request.controller)) state.hubError = safeError(error, "The link could not be reviewed.");
      }
      if (lifecycle.current(request.epoch, request.controller)) { state.hubStatus = "idle"; draw(); }
    }

    function reviewDownload(filenames, snapshot, source = null) {
      const repository = source || state.hubRepository;
      if (!lifecycle.active || state.hubStatus !== "idle" || !repository) return Promise.resolve(null);
      const request = beginHubRequest();
      state.hubStatus = "reviewing";
      state.hubError = null;
      state.hubPlan = null;
      state.hubConfirmed = false;
      draw();
      return client.hubDownloadReview(repository.repository_id, filenames, snapshot, { signal: request.controller.signal, revision: repository.revision }).then((plan) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.hubPlan = plan;
        state.hubStatus = "idle";
        draw();
        return plan;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Model Hub download review", error);
        state.hubError = safeError(error, "The download review could not be completed. Check the error below and try Review download again.");
        state.hubStatus = "idle";
        draw();
        return null;
      });
    }

    function startDownload() {
      if (!lifecycle.active || state.hubStatus !== "idle" || !state.hubConfirmed || !state.hubPlan) return Promise.resolve(null);
      const request = beginHubRequest();
      const digest = state.hubPlan.plan_sha256;
      state.hubStatus = "starting";
      state.hubError = null;
      draw();
      return client.hubDownloadStart(digest, { signal: request.controller.signal }).then((result) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        if (state.hubPlan?.plan_kind === "direct_url") state.directUrl = "";
        state.hubPlan = null;
        state.hubConfirmed = false;
        state.hubStatus = "idle";
        notify(`Queued ${result.queued} reviewed model file${result.queued === 1 ? "" : "s"}.`);
        return refreshDownloads(false);
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Model Hub download start", error);
        state.hubError = safeError(error, "The reviewed download did not start.");
        state.hubStatus = "idle";
        draw();
        return null;
      });
    }

    function cancelDownload(downloadId) {
      if (!lifecycle.active || state.hubStatus !== "idle") return Promise.resolve(null);
      const request = beginHubRequest();
      state.hubStatus = "cancelling";
      state.hubError = null;
      draw();
      return client.hubDownloadCancel(downloadId, { signal: request.controller.signal }).then(() => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.hubStatus = "idle";
        notify("Download cancelled. The partial file is kept in the cache so it can resume.");
        return refreshDownloads(false);
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Model Hub cancel", error);
        state.hubError = safeError(error, "The download could not be cancelled.");
        state.hubStatus = "idle";
        draw();
        return null;
      });
    }

    async function refreshDownloads(silent, slowRefresh = false) {
      if (!lifecycle.active) return null;
      if (state.hubStatus !== "idle") {
        if (silent) scheduleDownloadRefresh();
        return null;
      }
      // A foreground refresh supersedes older background results too.
      if (!silent) pollLifecycle.begin();
      const owner = silent ? pollLifecycle : lifecycle;
      const request = silent ? owner.begin() : beginHubRequest();
      const current = () => owner.current(request.epoch, request.controller);
      if (!silent) {
        state.hubStatus = "refreshing";
        draw();
      }
      let inventoryChanged = false;
      try {
        const downloads = await client.hubDownloads({ signal: request.controller.signal });
        if (!current()) return null;
        const key = terminalDownloadKey(downloads);
        inventoryChanged = key !== terminalDownloads;
        terminalDownloads = key;
        state.downloads = downloads;
        state.hubActivityError = null;
      } catch (error) {
        if (!current()) return null;
        owner.report("Model Hub activity", error);
        state.hubActivityError = "Download activity could not be refreshed; showing last known progress. "
          + safeError(error, "Try refreshing activity again.");
      }
      // Inventory scans receipts; byte progress alone cannot change availability.
      // A slower refresh also discovers external changes and pruned job history.
      const refreshInventory = !silent || slowRefresh || inventoryChanged
        || Date.now() - inventoryAttemptAt >= inventoryRefreshMs;
      if (refreshInventory) {
        if (!silent) draw();
        else if (state.hubStatus === "idle") drawDownloadProgress();
        inventoryAttemptAt = Date.now();
        try {
          const inventory = await client.hubInventory(200, { signal: request.controller.signal });
          if (!current()) return null;
          state.inventory = inventory;
          state.hubInventoryError = null;
        } catch (error) {
          if (!current()) return null;
          owner.report("Model Hub inventory", error);
          state.hubInventoryError = "Downloaded model inventory could not be refreshed; showing last known files. "
            + safeError(error, "Try refreshing activity again.");
        }
      }
      if (!current()) return null;
      if (!silent) state.hubStatus = "idle";
      if (!silent) draw();
      else if (state.hubStatus === "idle") drawDownloadProgress();
      scheduleDownloadRefresh();
      return { downloads: state.downloads, inventory: state.inventory };
    }

    function projectorButton(binding) {
      const button = makeButton(el, "Use as projector", "button secondary");
      button.addEventListener("click", () => {
        shared.pendingProjectorBinding = {...validateDownloadedBinding(binding)};
        navigate("models", "load");
      });
      return button;
    }

    function useHubBinding(binding) {
      shared.pendingModelBinding = { ...validateDownloadedBinding(binding) };
      notify("Selected the downloaded model for Load local. Loading remains a separate reviewed effect.");
      navigate("models", "load");
    }

    function draw() {
      downloadView = null;
      libraryMetrics = null;
      const root = el("section", "creator-workspace-stack models-runtime-stack");
      root.append(header(
        el,
        "Model library",
        "Use a configured model, or find and download another.",
        [
          { label: state.status === "loading" ? "Reading" : state.status, tone: toneFor(state.status) }
        ]
      ));

      const boundary = el("section", "panel models-runtime-boundary");
      const refresh = makeButton(el, state.status === "loading" ? "Reading..." : "Refresh", "button secondary");
      refresh.disabled = state.status === "loading" || state.hubStatus !== "idle";
      refresh.setAttribute("aria-busy", String(state.status === "loading"));
      refresh.addEventListener("click", () => reload());
      const heading = el("div", "models-summary-heading");
      const copy = el("div");
      copy.append(
        el("h3", "", "Library status"),
        el("p", "", "Downloaded files become usable after loading a model. Manage LM Studio models in the LM Studio tab.")
      );
      heading.append(copy, refresh);
      boundary.append(heading);
      if (state.stale) boundary.append(el("p", "operations-inline-warning", state.status === "loading" ? "Refreshing the last known catalog." : "Showing the last known catalog. Refresh to update it."));
      root.append(boundary);

      if (state.error !== null && state.catalog === null) {
        root.append(errorPanel(el, state.error, reload));
        panel().replaceChildren(root);
        return;
      }
      if (state.availability !== null && !state.availability.available) {
        root.append(emptyPanel(
          el,
          "Model catalog runtime is unavailable",
          `${state.availability.reason} Library will not invoke the unavailable capability or start model work.`
        ));
        panel().replaceChildren(root);
        return;
      }
      if (state.catalog === null || state.presets === null) {
        const loading = emptyPanel(el, "Reading model authorities", "Loading models and saved team setups…");
        loading.setAttribute("aria-busy", "true");
        root.append(loading);
        panel().replaceChildren(root);
        return;
      }
      if (state.error !== null) root.append(el("p", "operations-inline-warning", safeError(state.error, "Catalog refresh failed; the last validated snapshot remains visible.")));

      const metrics = el("div", "creator-truth-row");
      metrics.append(
        chip(el, `${state.catalog.models.length} configured`, "info"),
        chip(el, `${state.inventory?.returned ?? 0} downloaded`, "info"),
        chip(el, `${state.downloads?.active ?? 0} downloading`, "info")
      );
      boundary.append(metrics);
      libraryMetrics = metrics;

      const filterPanel = el("section", "panel models-filter-panel");
      filterPanel.append(el("h2", "", "Your models"));
      const search = input(el, "search", state.query, { placeholder: "Search models" });
      search.dataset.focusKey = "models.library.search";
      search.addEventListener("input", () => {
        state.query = search.value;
        applyFilter(root);
      });
      filterPanel.append(field(el, "Search", search), el("p", "models-filter-result", `${state.catalog.models.length} models available through Rocko`));
      filterPanel.lastElementChild.dataset.modelFilterCount = "1";
      filterPanel.lastElementChild.setAttribute("role", "status");
      filterPanel.lastElementChild.setAttribute("aria-live", "polite");
      root.append(filterPanel);

      if (state.catalog.models.length === 0) {
        root.append(emptyPanel(el, "No models connected yet", "Open Connect AI to use an AI account or hosted service, or Load local to run a downloaded model on this computer."));
      } else {
        const grid = el("section", "models-route-grid");
        grid.setAttribute("aria-label", "Models available through Rocko");
        for (const model of state.catalog.models) {
          const card = el("article", "panel models-route-card");
          card.dataset.modelSearch = [model.display_name || "", model.id, model.served_model, model.route_kind].join("\n").toLocaleLowerCase();
          const cardHeading = el("div", "models-runtime-card-heading");
          const identity = el("div");
          identity.append(
            el("h3", "", model.display_name || model.served_model),
            el("p", "", model.route_kind === "canonical" ? "Uses the default model connection" : model.route_kind === "configured_local" ? "Uses a local model connection" : "Uses a saved AI connection")
          );
          cardHeading.append(identity, chip(el, model.route_kind === "canonical" ? "Default connection" : model.route_kind === "configured_local" ? "Local model" : "Saved connection", model.route_kind === "canonical" ? "info" : "ready"));
          const technical=el("details", "creator-advanced");
          technical.append(el("summary", "", "Technical details"),stateList(el,[
            ["Public model ID",model.id],["Served model",model.served_model],
            ["Route",model.route_ref ?? "Current agent settings"],["Provider",model.provider_id ?? "Connection default"]
          ]));
          card.append(cardHeading,technical);
          grid.append(card);
        }
        root.append(grid);
      }

      renderHub(root);

      const presets = el("details", "panel creator-advanced");
      presets.append(el("summary", "", `Engine preset definitions (${state.presets.preset_count})`));
      const presetGrid = el("section", "models-runtime-grid");
      for (const preset of state.presets.presets) {
        const card = el("article", "panel models-runtime-card");
        card.append(
          el("h3", "", preset.display_name),
          el("p", "", preset.description),
          stateList(el, [
            ["Preset", preset.preset_id],
            ["Qualification", humanize(preset.qualification_state)],
            ["Installation", humanize(preset.installation_state)],
            ["Model binding", "Caller supplied / already local"],
            ["Starts a model", "No"]
          ])
        );
        presetGrid.append(card);
      }
      presets.append(presetGrid);
      root.append(presets);
      panel().replaceChildren(root);
      applyFilter(root);
    }

    function reload() {
      if (!lifecycle.active || state.status === "loading" || state.hubStatus !== "idle") return Promise.resolve(null);
      pollLifecycle.begin();
      if (pollTimer !== null) clearTimeout(pollTimer);
      pollTimer = null;
      const request = lifecycle.begin();
      state.status = "loading";
      state.error = null;
      draw();
      return readModelCatalogAvailability(apiClient, request.controller.signal)
        .then(async (availability) => {
          if (!availability.available) {
            return { availability, catalog: null, presets: null, downloads: null, inventory: null };
          }
          const [catalog, presets, downloads, inventory] = await Promise.all([
            client.catalog({ signal: request.controller.signal }),
            client.presets({ signal: request.controller.signal }),
            client.hubDownloads({ signal: request.controller.signal }),
            client.hubInventory(200, { signal: request.controller.signal })
          ]);
          return { availability, catalog, presets, downloads, inventory };
        }).then(({ availability, catalog, presets, downloads, inventory }) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.availability = availability;
        state.catalog = catalog;
        state.presets = presets;
        state.downloads = downloads;
        state.inventory = inventory;
        state.status = availability.available ? "ready" : "unavailable";
        state.hubActivityError = null;
        state.hubInventoryError = null;
        inventoryAttemptAt = Date.now();
        terminalDownloads = downloads ? terminalDownloadKey(downloads) : "";
        state.hubStatus = "idle";
        state.stale = false;
        draw();
        scheduleDownloadRefresh();
        return { availability, catalog, presets, downloads, inventory };
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models Library", error);
        state.error = error;
        state.status = "error";
        draw();
        return null;
      });
    }

    draw();
    state.status = "idle";
    reload();
    return mountResult(lifecycle, {
      draw,
      reload,
      onSuspend() {
        if (pollTimer !== null) clearTimeout(pollTimer);
        pollTimer = null;
        pollLifecycle.suspend();
        state.hubStatus = "idle";
        credentialLifecycle.suspend();
        resetCredentialUI();
        state.stale = state.catalog !== null;
        state.status = state.catalog === null ? "idle" : "stale";
      },
      onDispose() {
        if (pollTimer !== null) clearTimeout(pollTimer);
        pollTimer = null;
        pollLifecycle.dispose();
        credentialLifecycle.dispose();
        resetCredentialUI();
      },
      onResume() {
        pollLifecycle.resume();
        credentialLifecycle.resume();
        state.status = "idle";
        if (credential.open) void requestCredential("status");
      }
    });
  };
}

function metric(el, label, value, note) {
  const card = el("article", "metric-card");
  card.append(el("span", "", label), el("strong", "", value), el("small", "", note));
  return card;
}

function renderResourceVector(el, title, vector, comparison = null) {
  const section = el("section", "panel models-runtime-card");
  section.append(el("span", "panel-kicker", title));
  if (!vector) {
    section.append(el("p", "creator-empty-copy", "This resource vector is unavailable."));
    return section;
  }
  const entries = [
    ["CPU", `${(vector.cpu_millicores ?? 0)/1000} logical cores`],
    ["RAM", formatBytes(vector.ram_bytes ?? 0)],
    ["Process slots", vector.process_slots ?? 0],
    ["Disk read", `${formatBytes(vector.io_read_bytes_per_second ?? 0)}/s`],
    ["Disk write", `${formatBytes(vector.io_write_bytes_per_second ?? 0)}/s`],
    ["Network receive", `${formatBytes(vector.network_receive_bytes_per_second ?? 0)}/s`],
    ["Network send", `${formatBytes(vector.network_send_bytes_per_second ?? 0)}/s`]
  ];
  if (comparison) {
    entries[0][1] = `${(comparison.cpu_millicores ?? 0)/1000} / ${(vector.cpu_millicores ?? 0)/1000} logical cores reserved`;
    entries[1][1] = `${formatBytes(comparison.ram_bytes ?? 0)} / ${formatBytes(vector.ram_bytes ?? 0)} reserved`;
    entries[2][1] = `${comparison.process_slots ?? 0} / ${vector.process_slots ?? 0} reserved`;
  }
  section.append(stateList(el, entries));
  const devices = Object.keys(vector.vram_bytes_by_device || {}).sort();
  if (devices.length) {
    const list = el("ul", "models-token-list");
    for (const device of devices) {
      const reserved = comparison?.vram_bytes_by_device?.[device] ?? 0;
      list.append(el("li", "", comparison
        ? `${device}: ${formatBytes(reserved)} / ${formatBytes(vector.vram_bytes_by_device[device])} reserved`
        : `${device}: ${formatBytes(vector.vram_bytes_by_device[device])}`));
    }
    section.append(el("h3", "", "Stable GPU capacity"), list);
  } else {
    section.append(el("p", "models-runtime-readonly-note", "No GPU capacity was reported. Refresh resources, check your GPU setup, or choose a CPU-compatible engine."));
  }
  return section;
}

function createCapacityRenderer(context, shared) {
  const { el, panel, client, navigate, makeIdentity, notify, reportError, storage } = context;
  return function renderModelsCapacity() {
    const lifecycle = activeLifecycle(reportError);
    const state = {
      status: "loading",
      value: null,
      teamCatalog: null,
      teamForm: null,
      teamPlan: null,
      reviewedTeamRequest: null,
      teamAdoption: null,
      lookupAdoptionId: shared.lastTeamAdoptionId ?? "",
      teamAction: "idle",
      teamError: null,
      applyConfirmed: false,
      releaseConfirmed: false,
      error: null,
      stale: false
    };

    function selectedTeamSpec() {
      return state.teamCatalog?.team_specs.find(
        (item) => item.team_spec_ref === state.teamForm?.teamSpecRef
      ) ?? null;
    }

    function compatibleTeamRoutes(roleKind) {
      return (state.teamCatalog?.configured_model_routes ?? [])
        .filter((route) => route.supported_roles.includes(roleKind))
        .sort((left, right) => left.route_ref.localeCompare(right.route_ref));
    }

    function resetTeamForm(teamSpecRef = null) {
      const specs = state.teamCatalog?.team_specs ?? [];
      const spec = specs.find((item) => item.team_spec_ref === teamSpecRef) ?? specs[0] ?? null;
      state.teamForm = spec === null ? null : {
        teamSpecRef: spec.team_spec_ref,
        teamName: spec.display_name.slice(0, 64),
        resourceAdmissionClass: "batch",
        roles: spec.roles.map((role) => ({
          roleId: role.role_id,
          count: role.default_count,
          routeRef: compatibleTeamRoutes(role.role_kind)[0]?.route_ref ?? ""
        }))
      };
      state.teamPlan = null;
      state.reviewedTeamRequest = null;
      state.teamAdoption = null;
      state.teamError = null;
      state.applyConfirmed = false;
      state.releaseConfirmed = false;
    }

    function invalidateTeamReview() {
      state.teamPlan = null;
      state.reviewedTeamRequest = null;
      state.teamError = null;
      state.applyConfirmed = false;
    }

    function rememberTeamAdoption(adoptionId) {
      shared.lastTeamAdoptionId = adoptionId;
      state.lookupAdoptionId = adoptionId;
      try {
        storage?.setItem(TEAM_ADOPTION_STORAGE_KEY, adoptionId);
      } catch {
        // Backend status remains authoritative; storage is only a recovery pointer.
      }
    }

    function forgetTeamAdoption(adoptionId) {
      if (shared.lastTeamAdoptionId === adoptionId) shared.lastTeamAdoptionId = null;
      if (state.lookupAdoptionId === adoptionId) state.lookupAdoptionId = "";
      try {
        if (storage?.getItem(TEAM_ADOPTION_STORAGE_KEY) === adoptionId) {
          storage.removeItem(TEAM_ADOPTION_STORAGE_KEY);
        }
      } catch {
        // A failed convenience-store cleanup cannot alter backend ownership truth.
      }
    }

    function buildTeamRequest() {
      const form = state.teamForm;
      if (form === null) throw new TypeError("No inference-team specification is selected");
      return validateTeamRequest({
        team_spec_ref: form.teamSpecRef,
        team_name: form.teamName.trim(),
        resource_admission_class: form.resourceAdmissionClass,
        role_bindings: form.roles.map((role) => ({
          role_id: role.roleId,
          count: role.count,
          route_ref: role.routeRef
        }))
      });
    }

    function renderTeamControls(root) {
      const shell = el("section", "panel models-runtime-boundary");
      shell.dataset.modelTeamAdoption = "1";
      const heading = el("div", "models-summary-heading");
      const copy = el("div");
      copy.append(
        el("span", "panel-kicker", "REVIEWED MODEL TEAM"),
        el("h2", "", "Assign models to a team"),
        el("p", "", "Choose an existing local model connection for each role group. Review changes nothing. Apply creates the team and its agents; it does not download, install or start a model, or change who manages the connection.")
      );
      heading.append(copy);
      shell.append(heading);
      if (state.teamCatalog === null || state.teamForm === null) {
        shell.append(emptyPanel(el, "No reusable team specifications", "No model-team setups are available to configure."));
        root.append(shell);
        return;
      }

      const spec = selectedTeamSpec();
      const form = el("div", "creator-form-grid");
      const specControl = select(el, state.teamForm.teamSpecRef, state.teamCatalog.team_specs.map(
        (item) => [item.team_spec_ref, item.display_name]
      ));
      specControl.dataset.modelTeamSpec = "1";
      specControl.addEventListener("change", () => {
        resetTeamForm(specControl.value);
        draw();
      });
      const nameControl = input(el, "text", state.teamForm.teamName, { placeholder: "Local quality team" });
      nameControl.maxLength = 64;
      nameControl.dataset.modelTeamName = "1";
      nameControl.addEventListener("input", () => {
        state.teamForm.teamName = nameControl.value;
        invalidateTeamReview();
      });
      const admissionControl = select(el, state.teamForm.resourceAdmissionClass, [
        ["batch", "Batch"],
        ["interactive", "Interactive"],
        ["recovery", "Recovery"]
      ]);
      admissionControl.dataset.modelTeamAdmission = "1";
      admissionControl.addEventListener("change", () => {
        state.teamForm.resourceAdmissionClass = admissionControl.value;
        invalidateTeamReview();
        draw();
      });
      form.append(
        field(el, "Team specification", specControl, "Reusable topology; no live team is hidden in the catalog."),
        field(el, "Team name", nameControl, "1-64 letters, numbers, spaces, dots, underscores, or hyphens."),
        field(el, "Admission class", admissionControl, "Used by planning; existing routes remain admitted at dispatch time.")
      );
      shell.append(form);
      const recovery = el("section", "models-runtime-boundary");
      recovery.append(
        el("span", "panel-kicker", "REOPEN A SAVED TEAM"),
        el("p", "models-runtime-readonly-note", "Reopening checks the saved team’s current status. It does not recreate a missing team.")
      );
      const recoveryRow = el("div", "creator-action-row");
      const adoptionControl = input(el, "text", state.lookupAdoptionId, { placeholder: "inference-team-..." });
      adoptionControl.maxLength = 256;
      adoptionControl.dataset.modelTeamAdoptionLookup = "1";
      adoptionControl.addEventListener("input", () => {
        state.lookupAdoptionId = adoptionControl.value.trim();
        state.teamError = null;
        readAdoption.disabled = state.teamAction !== "idle" || !state.lookupAdoptionId;
      });
      const readAdoption = makeButton(el, state.teamAction === "status" ? "Reading..." : "Open saved team", "button secondary");
      readAdoption.dataset.modelTeamAdoptionRead = "1";
      readAdoption.disabled = state.teamAction !== "idle" || !state.lookupAdoptionId;
      readAdoption.addEventListener("click", readTeamLookup);
      recoveryRow.append(
        field(el, "Existing adoption ID", adoptionControl, "Paste the reviewed update confirmation after a restart or page change."),
        readAdoption
      );
      recovery.append(recoveryRow);
      shell.append(recovery);
      if (spec !== null) {
        shell.append(el("p", "models-runtime-readonly-note", spec.description));
        const roles = el("section", "models-route-grid");
        roles.setAttribute("aria-label", "Inference team role bindings");
        for (const role of spec.roles) {
          const formRole = state.teamForm.roles.find((item) => item.roleId === role.role_id);
          const routes = compatibleTeamRoutes(role.role_kind);
          const card = el("article", "panel models-route-card");
          card.dataset.modelTeamRole = role.role_id;
          card.append(
            el("span", "panel-kicker", humanize(role.role_kind)),
            el("h3", "", humanize(role.role_id))
          );
          const countControl = input(el, "number", formRole.count, {
            min: role.min_count,
            max: role.max_count,
            step: 1
          });
          countControl.dataset.modelTeamRoleCount = role.role_id;
          countControl.addEventListener("change", () => {
            try {
              formRole.count = inputInteger(countControl.value, `${role.role_id} count`, role.min_count, role.max_count);
              invalidateTeamReview();
            } catch (error) {
              state.teamError = error;
            }
            draw();
          });
          const routeControl = select(el, formRole.routeRef, [
            ["", routes.length ? "Select an existing route" : "No compatible existing route"],
            ...routes.map((route) => [route.route_ref, `${route.route_ref} · capacity ${route.capacity}`])
          ]);
          routeControl.dataset.modelTeamRoleRoute = role.role_id;
          routeControl.disabled = routes.length === 0;
          routeControl.addEventListener("change", () => {
            formRole.routeRef = routeControl.value;
            invalidateTeamReview();
            draw();
          });
          card.append(
            field(el, "Seats", countControl, `Allowed ${role.min_count}-${role.max_count}; default ${role.default_count}.`),
            field(el, "Existing model route", routeControl, routes.length ? "Only routes declaring this role are offered." : "Load a compatible route first."),
            stateList(el, [
              ["Coordinator", role.coordinator ? "yes" : "no"],
              ["Independent", role.independent ? "yes" : "no"]
            ])
          );
          roles.append(card);
        }
        shell.append(roles);
      }

      if (state.teamError !== null) {
        shell.append(el("p", "operations-inline-warning", safeError(state.teamError, "Inference-team action failed.")));
      }
      const actions = el("div", "creator-action-row");
      const review = makeButton(el, state.teamAction === "planning" ? "Reviewing..." : "Review team adoption", "button primary");
      review.dataset.modelTeamReview = "1";
      review.disabled = state.teamAction !== "idle" || state.teamForm.roles.some((role) => !role.routeRef);
      review.addEventListener("click", reviewTeam);
      actions.append(review);
      shell.append(actions);

      if (state.teamPlan !== null) {
        const plan = state.teamPlan;
        const reviewPanel = el("section", "models-preflight");
        reviewPanel.dataset.modelTeamPlan = "1";
        reviewPanel.append(
          el("span", "panel-kicker", "TEAM REVIEW"),
          el("h3", "", `${humanize(plan.status)} · ${plan.team_name}`),
          stateList(el, [
            ["Plan", plan.plan_id],
            ["Role groups", plan.summary.role_groups],
            ["Seats", plan.summary.seats],
            ["Existing route groups", plan.summary.existing_route_groups],
            ["New route groups", plan.summary.new_route_groups],
            ["Completion authority", humanize(plan.completion_authority_role_id)],
            ["Independent reviewer", plan.reviewer_independence_required ? "required" : "not required"],
            ["Effects executed", "No"]
          ]),
          el("code", "", plan.plan_sha256)
        );
        if (plan.blockers.length) {
          const blockers = el("ul", "models-token-list");
          plan.blockers.forEach((item) => blockers.append(el("li", "", humanize(item))));
          reviewPanel.append(el("h3", "", "Blockers"), blockers);
        }
        if (plan.warnings.length) {
          const warnings = el("details", "creator-advanced");
          warnings.append(el("summary", "", `Planning notes (${plan.warnings.length})`));
          const list = el("ul", "models-token-list");
          plan.warnings.forEach((item) => list.append(el("li", "", item)));
          warnings.append(list);
          reviewPanel.append(warnings);
        }
        if (plan.apply_available) {
          const consent = field(el, "I reviewed this exact team plan", input(el, "checkbox", ""), "Apply creates the logical team and owned capsules; model routes remain separately owned.");
          const checkbox = consent.querySelector("input");
          checkbox.checked = state.applyConfirmed;
          checkbox.dataset.modelTeamApplyConfirm = "1";
          checkbox.addEventListener("change", () => {
            state.applyConfirmed = checkbox.checked;
            draw();
          });
          const apply = makeButton(el, state.teamAction === "applying" ? "Applying..." : "Apply reviewed team", "button primary");
          apply.dataset.modelTeamApply = "1";
          apply.disabled = !state.applyConfirmed || state.teamAction !== "idle";
          apply.addEventListener("click", applyTeam);
          reviewPanel.append(consent, apply);
        } else if (plan.apply_gap) {
          reviewPanel.append(el("p", "operations-inline-warning", plan.apply_gap));
        }
        shell.append(reviewPanel);
      }

      if (state.teamAdoption !== null) {
        const adoption = state.teamAdoption;
        const adopted = el("section", "models-preflight");
        adopted.dataset.modelTeamStatus = "1";
        adopted.append(
          el("span", "panel-kicker", "SAVED MODEL TEAM"),
          el("h3", "", `${adoption.team_name} · ${humanize(adoption.state)}`),
          stateList(el, [
            ["Adoption", adoption.adoption_id],
            ["Logical team", adoption.team_id],
            ["Agents", adoption.capsules.length],
            ["Routes", adoption.routes.length],
            ["Readiness", humanize(adoption.request_readiness_state)],
            ["Drift", adoption.drift.length || "None"],
            ["Owns model routes", adoption.adopted_routes_owned ? "yes" : "no"]
          ])
        );
        const capsuleList = el("ul", "models-token-list");
        adoption.capsules.forEach((capsule) => capsuleList.append(
          el("li", "", `${humanize(capsule.role_id)} #${capsule.seat + 1} → ${capsule.route_ref}`)
        ));
        adopted.append(el("h3", "", "Role capsules"), capsuleList);
        const adoptionActions = el("div", "creator-action-row");
        const refreshStatus = makeButton(el, state.teamAction === "status" ? "Reading..." : "Refresh team status", "button secondary");
        refreshStatus.dataset.modelTeamStatusRefresh = "1";
        refreshStatus.disabled = state.teamAction !== "idle";
        refreshStatus.addEventListener("click", refreshTeam);
        adoptionActions.append(refreshStatus);
        if (adoption.state !== "released") {
          const releaseConsent = field(el, "Release this owned logical team", input(el, "checkbox", ""), "Cancels only capsules owned by this adoption. The shared model route stays loaded.");
          const releaseCheckbox = releaseConsent.querySelector("input");
          releaseCheckbox.checked = state.releaseConfirmed;
          releaseCheckbox.dataset.modelTeamReleaseConfirm = "1";
          releaseCheckbox.addEventListener("change", () => {
            state.releaseConfirmed = releaseCheckbox.checked;
            draw();
          });
          const release = makeButton(el, state.teamAction === "releasing" ? "Releasing..." : "Release adopted team", "button danger");
          release.dataset.modelTeamRelease = "1";
          release.disabled = !state.releaseConfirmed || state.teamAction !== "idle";
          release.addEventListener("click", releaseTeam);
          adopted.append(releaseConsent);
          adoptionActions.append(release);
        }
        adopted.append(adoptionActions);
        shell.append(adopted);
      }
      root.append(shell);
    }

    function draw() {
      const root = el("section", "creator-workspace-stack models-runtime-stack");
      root.append(header(
        el,
        "Model Capacity",
        "See model capacity, reserved memory and waiting work. Review a model in Load local to check whether it will fit.",
        [
          { label: state.status, tone: toneFor(state.status) }
        ]
      ));
      const controls = el("section", "panel models-runtime-boundary");
      const heading = el("div", "models-summary-heading");
      const copy = el("div");
      copy.append(el("span", "panel-kicker", "CAPACITY SNAPSHOT"), el("h2", "", "Resources reserved by Agent Rocko"), el("p", "", "These are scheduler reservations. Open Operations › Observe for live hardware usage. Connection health and unavailable queues are shown as unknown until checked."));
      const refresh = makeButton(el, state.status === "loading" ? "Reading..." : "Refresh capacity", "button secondary");
      refresh.disabled = state.status === "loading" || state.teamAction !== "idle";
      refresh.setAttribute("aria-busy", String(state.status === "loading"));
      refresh.addEventListener("click", reload);
      heading.append(copy, refresh);
      controls.append(heading);
      if (state.stale) controls.append(el("p", "operations-inline-warning", "The retained capacity snapshot became stale while hidden."));
      root.append(controls);
      if (state.error !== null && state.value === null) {
        root.append(errorPanel(el, state.error, reload));
        panel().replaceChildren(root);
        return;
      }
      if (state.value === null) {
        const loading = emptyPanel(el, "Reading capacity", "Loading model and resource information…");
        loading.setAttribute("aria-busy", "true");
        root.append(loading);
        panel().replaceChildren(root);
        return;
      }
      if (state.error !== null) root.append(el("p", "operations-inline-warning", safeError(state.error, "Capacity refresh failed; the last validated snapshot remains visible.")));
      const value = state.value;
      const resources = value.resources;
      const scheduler = value.global_scheduler_waiting;
      const metrics = el("section", "models-base-contract");
      metrics.append(
        metric(el, "Request readiness", ({unknown_route_health:"Not checked",no_request_ready_capacity_observed:"No ready capacity observed",ready_capacity_observed:"Capacity available (reported)"})[value.request_readiness_state] || humanize(value.request_readiness_state), "Reported status; no live test request was sent"),
        metric(el, "Configured models", value.configured_model_route_count, `${value.model_route_status_count} connection statuses checked`),
        metric(el, "Ready workers", value.request_ready_private_worker_count, `${value.private_worker_count_in_page} workers in this view`),
        metric(el, "Reserved capacity", humanize(resources.reservation_pressure?.state), resources.authority_available ? "Reservations compared with Agent Rocko's budget" : "Resource information unavailable")
      );
      root.append(metrics);

      if (resources.authority_available) {
        const vectors = el("section", "models-runtime-grid");
        vectors.append(renderResourceVector(el, "RESOURCE BUDGET", resources.total_resources, resources.reserved_resources));
        const pressure = el("section", "panel models-runtime-card");
        pressure.append(
          el("span", "panel-kicker", "RESERVATION DETAILS"),
          stateList(el, [
            ["State", humanize(resources.reservation_pressure.state)],
            ["Maximum reserved ratio", `${((resources.reservation_pressure.maximum_reserved_ratio_millionths ?? 0) / 10_000).toFixed(1)}%`],
            ["Basis", "Active reservations / configured budget"],
            ["Live usage included", resources.reservation_pressure.live_usage_included ? "yes" : "no"],
            ["Waiting work", humanize(resources.queue_pressure_state)],
            ["Reserved resources", `${resources.active_count}${resources.active_leases_have_more ? "+" : ""}`]
          ])
        );
        vectors.append(pressure);
        root.append(vectors);
      } else {
        root.append(emptyPanel(el, "Resource capacity is unavailable", "Model and worker status is still available. CPU, memory, GPU and queue capacity could not be confirmed."));
      }

      const routeGrid = el("section", "models-route-grid");
      routeGrid.setAttribute("aria-label", "Configured route capacity");
      if (!value.configured_model_routes.length) {
        routeGrid.append(emptyPanel(el, "No configured model routes", "Open Load local to review a downloaded model and its resource needs before loading."));
      }
      const visibleRoutes = value.configured_model_routes.slice(0, FLEET_OVERVIEW_ROWS);
      if (visibleRoutes.length < value.configured_model_route_count) {
        root.append(el("p", "inline-notice", `Showing ${visibleRoutes.length} of ${value.configured_model_route_count} configured models.`));
      }
      for (const route of visibleRoutes) {
        const card = el("article", "panel models-route-card");
        const heading = el("div", "models-runtime-card-heading");
        const identity = el("div");
        identity.append(el("span", "panel-kicker", humanize(route.route_status_kind)), el("h3", "", route.route_ref), el("code", "", route.model));
        heading.append(identity, chip(el, humanize(route.request_readiness_state), toneFor(route.request_readiness_state)));
        card.append(
          heading,
          stateList(el, [
            ["Capacity", route.capacity],
            ["Active", route.active_invocation_count ?? "Not observed"],
            ["Available", route.available_capacity ?? "Not observed"],
            ...(route.effective_available_capacity === undefined ? [] : [
              ["Can start now", route.effective_available_capacity]
            ]),
            ...(route.local_model_admission === undefined ? [] : [
              ["Shared model slots busy", `${route.local_model_admission.active_invocation_count} / ${route.local_model_admission.capacity}`]
            ]),
            ["Queued", route.queued_invocation_count ?? "Not observed"],
            ["Queueing enabled", route.queueing_enabled === null ? "Not observed" : route.queueing_enabled ? "yes" : "no"],
            ["Occupancy", route.occupancy_ratio_millionths === null ? "Not observed" : `${(route.occupancy_ratio_millionths / 10_000).toFixed(1)}%`],
            ["Health", humanize(route.health_state)],
            ["Private endpoint", route.endpoint_included ? "Unsafe response rejected" : "Not included"]
          ])
        );
        routeGrid.append(card);
      }
      root.append(routeGrid);
      renderTeamControls(root);

      const schedulerPanel = el("section", "panel models-runtime-boundary");
      schedulerPanel.append(el("span", "panel-kicker", "QUEUED AND SCHEDULED WORK"));
      if (scheduler.authority_available) {
        schedulerPanel.append(stateList(el, [
          ["Ready, not admitted", scheduler.ready_but_unadmitted_count],
          ["Dependency waiting", scheduler.dependency_waiting_count],
          ["Not yet eligible", scheduler.not_yet_eligible_count],
          ["Failed dependency", scheduler.failed_dependency_count],
          ["Coverage complete", scheduler.coverage_complete ? "yes" : "no"],
          ["Work queue available", scheduler.broker_queue_available ? "yes" : "no"],
          ["Performs admission", scheduler.performs_admission ? "yes" : "no"]
        ]));
      } else {
        schedulerPanel.append(el("p", "creator-empty-copy", `Scheduler projection unavailable: ${humanize(scheduler.reason)}`));
      }
      root.append(schedulerPanel);

      if (shared.lastLoadPlan !== null) {
        const plan = shared.lastLoadPlan;
        const preflight = el("section", "panel models-preflight");
        preflight.append(
          el("span", "panel-kicker", "LAST LOAD REVIEW"),
          el("h3", "", plan.configuration.served_model_id),
          stateList(el, [
            ["Plan", plan.plan_id],
            ["Preset", plan.configuration.preset_ref],
            ["CPU", `${plan.configuration.resource_request.cpu_millicores/1000} logical cores`],
            ["RAM", formatBytes(plan.configuration.resource_request.ram_bytes)],
            ["GPUs", plan.configuration.gpu_uuids.length || "CPU-only"],
            ["Effects executed", "No"]
          ])
        );
        root.append(preflight);
      } else {
        const preflight = emptyPanel(el, "No placement what-if has been reviewed", "To check a proposed setup, open Load local and choose Review settings. The Capacity page shows existing setups.");
        const open = makeButton(el, "Open Load local", "button primary");
        open.addEventListener("click", () => navigate("models", "load"));
        preflight.append(open);
        root.append(preflight);
      }

      if (value.known_incomplete_dimensions.length) {
        const gaps = el("details", "panel creator-advanced");
        gaps.append(el("summary", "", `Known incomplete dimensions (${value.known_incomplete_dimensions.length})`));
        const list = el("ul", "models-token-list");
        value.known_incomplete_dimensions.forEach((item) => list.append(el("li", "", humanize(item))));
        gaps.append(list);
        root.append(gaps);
      }
      panel().replaceChildren(root);
    }

    function reload() {
      if (!lifecycle.active || state.status === "loading" || state.teamAction !== "idle") return Promise.resolve(null);
      const request = lifecycle.begin();
      state.status = "loading";
      state.error = null;
      draw();
      return Promise.all([
        client.status({ signal: request.controller.signal }),
        client.teamCatalog({ signal: request.controller.signal }),
        shared.lastTeamAdoptionId === null
          ? Promise.resolve(null)
          : client.teamStatus(shared.lastTeamAdoptionId, { signal: request.controller.signal })
            .catch((error) => ({ recoveryError: error }))
      ]).then(([value, teamCatalog, recovered]) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.value = value;
        state.teamCatalog = teamCatalog;
        if (state.teamForm === null) resetTeamForm();
        if (recovered?.recoveryError) state.teamError = recovered.recoveryError;
        else if (recovered !== null) state.teamAdoption = recovered;
        state.status = "ready";
        state.stale = false;
        draw();
        return value;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models Capacity", error);
        state.error = error;
        state.status = "error";
        draw();
        return null;
      });
    }

    function reviewTeam() {
      if (!lifecycle.active || state.teamAction !== "idle") return Promise.resolve(null);
      let reviewedRequest;
      try {
        reviewedRequest = buildTeamRequest();
      } catch (error) {
        state.teamError = error;
        draw();
        return Promise.resolve(null);
      }
      const request = lifecycle.begin();
      state.teamAction = "planning";
      state.teamError = null;
      state.teamPlan = null;
      state.reviewedTeamRequest = null;
      state.applyConfirmed = false;
      draw();
      return client.teamPlan(reviewedRequest, { signal: request.controller.signal }).then((plan) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.teamPlan = plan;
        state.reviewedTeamRequest = reviewedRequest;
        state.teamAction = "idle";
        draw();
        return plan;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models inference-team review", error);
        state.teamError = error;
        state.teamAction = "idle";
        draw();
        return null;
      });
    }

    function applyTeam() {
      if (
        !lifecycle.active || state.teamAction !== "idle" || !state.applyConfirmed ||
        state.teamPlan?.apply_available !== true || state.reviewedTeamRequest === null
      ) return Promise.resolve(null);
      const request = lifecycle.begin();
      state.teamAction = "applying";
      state.teamError = null;
      draw();
      return client.teamApply(
        state.reviewedTeamRequest,
        state.teamPlan.plan_sha256,
        uniqueIdentity("team-apply", makeIdentity),
        { signal: request.controller.signal }
      ).then((adoption) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.teamAdoption = adoption;
        rememberTeamAdoption(adoption.adoption_id);
        state.teamAction = "idle";
        state.releaseConfirmed = false;
        notify(`Adopted ${adoption.team_name} with ${adoption.capsules.length} owned role capsules.`);
        draw();
        return adoption;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models inference-team apply", error);
        state.teamError = error;
        state.teamAction = "idle";
        draw();
        return null;
      });
    }

    function refreshTeam() {
      if (!lifecycle.active || state.teamAction !== "idle" || state.teamAdoption === null) return Promise.resolve(null);
      const request = lifecycle.begin();
      const adoptionId = state.teamAdoption.adoption_id;
      state.teamAction = "status";
      state.teamError = null;
      draw();
      return client.teamStatus(adoptionId, { signal: request.controller.signal }).then((adoption) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.teamAdoption = adoption;
        state.teamAction = "idle";
        draw();
        return adoption;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models inference-team status", error);
        state.teamError = error;
        state.teamAction = "idle";
        draw();
        return null;
      });
    }

    function releaseTeam() {
      if (
        !lifecycle.active || state.teamAction !== "idle" || !state.releaseConfirmed ||
        state.teamAdoption === null || state.teamAdoption.state === "released"
      ) return Promise.resolve(null);
      const request = lifecycle.begin();
      const adoptionId = state.teamAdoption.adoption_id;
      state.teamAction = "releasing";
      state.teamError = null;
      draw();
      return client.teamRelease(
        adoptionId,
        uniqueIdentity("team-release", makeIdentity),
        { signal: request.controller.signal }
      ).then((adoption) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.teamAdoption = adoption;
        state.teamAction = "idle";
        state.releaseConfirmed = false;
        forgetTeamAdoption(adoption.adoption_id);
        notify(`Released ${adoption.team_name}; its shared model routes remain separately managed.`);
        draw();
        return adoption;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models inference-team release", error);
        state.teamError = error;
        state.teamAction = "idle";
        draw();
        return null;
      });
    }

    function readTeamLookup() {
      if (!lifecycle.active || state.teamAction !== "idle") return Promise.resolve(null);
      let adoptionId;
      try {
        adoptionId = inputIdentifier(state.lookupAdoptionId, "adoption_id", ROUTE_REF);
      } catch (error) {
        state.teamError = error;
        draw();
        return Promise.resolve(null);
      }
      const request = lifecycle.begin();
      state.teamAction = "status";
      state.teamError = null;
      draw();
      return client.teamStatus(adoptionId, { signal: request.controller.signal }).then((adoption) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.teamAdoption = adoption;
        state.teamAction = "idle";
        rememberTeamAdoption(adoption.adoption_id);
        draw();
        return adoption;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Recover this model team", error);
        state.teamError = error;
        state.teamAction = "idle";
        draw();
        return null;
      });
    }

    draw();
    state.status = "idle";
    reload();
    return mountResult(lifecycle, {
      draw,
      reload,
      onSuspend() { state.stale = state.value !== null; state.status = state.value === null ? "idle" : "stale"; },
      onResume() { state.status = "idle"; }
    });
  };
}

function engineOffer(offer) {
  const kind = String(offer.kind || "");
  return kind.includes("engine") || kind.includes("model") || kind.includes("pack") || kind.includes("cli");
}

function createEnginesRenderer(context) {
  const { el, panel, client, componentsClient, navigate, reportError } = context;
  return function renderModelsEngines() {
    const lifecycle = activeLifecycle(reportError);
    const state = { status: "loading", presets: null, components: null, error: null, query: "", stale: false };

    function draw() {
      const root = el("section", "creator-workspace-stack models-runtime-stack");
      root.append(header(
        el,
        "Inference Engines & Optional Runtimes",
        "Find local inference engines, creative runtimes and AI account tools. Review and install what you need; load models from the Load tab.",
        [
          { label: state.status, tone: toneFor(state.status) },
          { label: "Optional installs", tone: "ready" },
          { label: "On demand", tone: "ready" }
        ]
      ));
      const boundary = el("section", "panel models-runtime-boundary");
      const heading = el("div", "models-summary-heading");
      const copy = el("div");
      copy.append(el("span", "panel-kicker", "ENGINE LIFECYCLE"), el("h2", "", "Choose the runtime you need"), el("p", "", "This page reads qualification and installed state. It does not start an engine, load weights, contact a provider, or run an update check."));
      const refresh = makeButton(el, state.status === "loading" ? "Reading..." : "Refresh engines", "button secondary");
      refresh.disabled = state.status === "loading";
      refresh.addEventListener("click", reload);
      const install = makeButton(el, "Install or update", "button primary");
      install.addEventListener("click", () => navigate("models", "install"));
      heading.append(copy, refresh, install);
      boundary.append(heading);
      if (state.stale) boundary.append(el("p", "operations-inline-warning", "Retained engine state became stale while hidden."));
      root.append(boundary);
      if (state.error !== null && (state.presets === null || state.components === null)) {
        root.append(errorPanel(el, state.error, reload));
        panel().replaceChildren(root);
        return;
      }
      if (state.presets === null || state.components === null) {
        const loading = emptyPanel(el, "Reading engine authorities", "Loading saved setups and optional components…");
        loading.setAttribute("aria-busy", "true");
        root.append(loading);
        panel().replaceChildren(root);
        return;
      }
      if (state.error !== null) root.append(el("p", "operations-inline-warning", safeError(state.error, "Engine refresh failed; retained validated state remains visible.")));
      const offers = state.components.offers.filter(engineOffer);
      const installed = offers.filter((offer) => offer.installed_status === "installed").length;
      const qualified = offers.filter((offer) => offer.target.qualification_status === "qualified").length;
      const metrics = el("section", "models-base-contract");
      metrics.append(
        metric(el, "Engine/runtime offers", offers.length, `${installed} installed`),
        metric(el, "Catalog qualified", qualified, `${offers.length - qualified} pending or unsupported`),
        metric(el, "Local inference presets", state.presets.preset_count, "Available load configurations"),
        metric(el, "Installation", "You choose", "Nothing starts automatically")
      );
      root.append(metrics);
      const filters = el("section", "panel models-filter-panel");
      filters.append(el("span", "panel-kicker", "FILTER ENGINES"), el("h2", "", "Search all optional runtime families"));
      const search = input(el, "search", state.query, { placeholder: "Engine, model pack, capability, or component ID" });
      search.addEventListener("input", () => {
        state.query = search.value;
        const query = state.query.trim().toLocaleLowerCase();
        let shown = 0;
        for (const card of root.querySelectorAll("[data-engine-search]")) {
          const matches = !query || String(card.dataset.engineSearch).includes(query);
          card.hidden = !matches;
          if (matches) shown += 1;
        }
        const count = root.querySelector("[data-engine-count]");
        if (count) count.textContent = `${shown} of ${offers.length} runtime offers shown`;
      });
      const count = el("p", "models-filter-result", `${offers.length} of ${offers.length} runtime offers shown`);
      count.dataset.engineCount = "1";
      count.setAttribute("role", "status");
      count.setAttribute("aria-live", "polite");
      filters.append(field(el, "Search", search), count);
      root.append(filters);
      const grid = el("section", "models-runtime-grid");
      for (const offer of offers) {
        const card = el("article", "panel models-runtime-card");
        card.dataset.engineSearch = [offer.id, offer.display_name, offer.kind, offer.description, ...(offer.capabilities || [])].join("\n").toLocaleLowerCase();
        const cardHeading = el("div", "models-runtime-card-heading");
        const identity = el("div");
        identity.append(el("span", "panel-kicker", humanize(offer.kind)), el("h3", "", offer.display_name));
        cardHeading.append(identity, chip(el, humanize(offer.installed_status), toneFor(offer.installed_status)));
        const details = el("details", "models-runtime-details");
        details.append(el("summary", "", "Version, compatibility and capabilities"), el("code", "", offer.id), stateList(el, [
            ["Catalog qualification", humanize(offer.target.qualification_status)],
            ["Catalog version", offer.target.version ?? "Not pinned"],
            ["Catalog revision", offer.target.ref ?? "Not pinned"],
            ["Install method", humanize(offer.install_method)],
            ["Environment", humanize(offer.compatibility.environment)],
            ["Starts automatically", offer.starts_automatically ? "Unsafe response rejected" : "No"],
            ["Expensive", offer.expensive ? "yes / confirmation required" : "no"]
          ])
        );
        if (state.presets.presets.some(preset => preset.qualification_blockers.includes(
          "component:" + offer.id + ":installed_target_changed"))) {
          card.append(el("p", "operations-inline-warning", "The installed runtime or its dependencies differ from this catalog target. Catalog qualification does not establish load readiness for the installed version. Review the blocker in Load."));
        }
        card.append(cardHeading, el("p", "", offer.description),
          el("p", "creator-help", `Catalog qualification: ${humanize(offer.target.qualification_status)}`));
        const caps = el("div", "creator-chip-row");
        (offer.capabilities || []).slice(0, 12).forEach((capability) => caps.append(chip(el, capability)));
        details.append(caps); card.append(details);
        grid.append(card);
      }
      root.append(grid);
      const action = el("section", "panel models-runtime-boundary");
      action.append(el("span", "panel-kicker", "OPTIONAL INSTALLATION"), el("h2", "", "Review before installing"), el("p", "", "Open Install to review requirements, download size, build time and licensing before installing an engine."));
      const open = makeButton(el, "Open Install", "button primary");
      open.addEventListener("click", () => navigate("models", "install"));
      action.append(open);
      root.append(action);
      panel().replaceChildren(root);
    }

    function reload() {
      if (!lifecycle.active || state.status === "loading") return Promise.resolve(null);
      const request = lifecycle.begin();
      state.status = "loading";
      state.error = null;
      draw();
      return Promise.all([
        client.presets({ signal: request.controller.signal }),
        componentsClient.firstRun({ signal: request.controller.signal })
      ]).then(([presets, components]) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        if (!Array.isArray(components.offers) || components.offers.length > MAX_COMPONENTS) invalid("component catalog offers exceed their UI bound");
        state.presets = presets;
        state.components = components;
        state.status = "ready";
        state.stale = false;
        draw();
        return { presets, components };
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models Engines", error);
        state.error = error;
        state.status = "error";
        draw();
        return null;
      });
    }

    draw();
    state.status = "idle";
    reload();
    return mountResult(lifecycle, {
      draw,
      reload,
      onSuspend() { state.stale = state.presets !== null; state.status = state.presets === null ? "idle" : "stale"; },
      onResume() { state.status = "idle"; }
    });
  };
}

function enginePrecisionLabel(value) {
  return ({auto:"Detect automatically",bfloat16:"BF16 (16-bit)",half:"FP16 (half alias)",float16:"FP16 (16-bit)",float:"FP32 (float alias)",float32:"FP32 (32-bit)",
    fp8:"FP8 (8-bit)",fp8_e4m3:"FP8 E4M3",fp8_e5m2:"FP8 E5M2"})[value] || value || "Engine default";
}
function engineQuantizationLabel(value) {
  return ({awq:"AWQ",awq_marlin:"AWQ with Marlin",gptq:"GPTQ",gptq_marlin:"GPTQ with Marlin",fp8:"FP8 (8-bit)",bitsandbytes:"BitsAndBytes",'compressed-tensors':"Compressed tensors",gguf:"GGUF",nvfp4:"NVFP4 (compatible GPU required)",mxfp4:"MXFP4 (compatible GPU required)"})[value] || value?.replaceAll("_"," ") || "Detect from model (recommended)";
}

function defaultLlamaBatch(presetId) {
  return PRESET_RUNTIME[presetId]?.gpuPolicy === "forbidden" ? "256" : "2048";
}

function defaultLoadForm() {
  return {
    presetId: "local.llama-cpp-stock",
    instanceId: "model-1",
    servedModelId: "model-1",
    port: "18500",
    repositoryId: "",
    revision: "",
    artifactId: "",
    bindingKind: "product_artifact",
    hubFilename: "",
    hubSha256: "",
    projectorKind: "none", projectorArtifactId: "", projectorRepositoryId: "",
    projectorRevision: "", projectorFilename: "", projectorSha256: "",
    roles: new Set(["worker"]),
    capacity: "1",
    contextTokens: "32768",
    cpuMillicores: "2000",
    ramMib: "8192",
    processSlots: "1",
    ioReadMib: "0",
    ioWriteMib: "0",
    networkReceiveMib: "0",
    networkSendMib: "0",
    gpuReservations: "",
    kvTailTokens: "1024", speculation: "none", expertCacheSlots: "8",
    exlChunk: "512", exlGpuReserve: "2048", ninferChunk: "256", ninferHostKv: "256",
    companionFilename: "", companionSha256: "", strataDraftRepository: "", strataDraftRevision: "", strataDraftFilename: "", strataDraftSha256: "",
    strataReserve: "2048", strataPrefill: "0", strataSpeculation: "4", strataEffort: "medium", strataBudget: "1024", strataPleIo: "direct",
    tqReserve:"2048", tqPrefill:"256", tqGemm:"2048", tqGraph:"32", tqPromptCache:true, tqReasoning:"off", tqBudget:"512", tqMaxOutput:"4096",
    tqDraftEnabled:false, tqDraftRepository:"", tqDraftRevision:"", tqDraftFilename:"", tqDraftSha256:"",
    tqVocabularyRepository:"", tqVocabularyRevision:"", tqVocabularyFilename:"", tqVocabularySha256:"", magnitudeTimeout:"900",
    sglangDtype: "bfloat16", sglangQuantization: "", sglangKvDtype: "auto",
    sglangToolParser: "", sglangReasoningParser: "", sglangAttentionBackend: "",
    sglangLinearAttentionBackend: "", sglangChunkedPrefill: "2048", sglangMaxTotalTokens: "", sglangWatchdogSeconds: "",
    sglangGpuUtilization: "8000",
    vllmDtype: "bfloat16",
    vllmQuantization: "",
    vllmKvDtype: "",
    vllmToolParser: "",
    vllmReasoningParser: "",
    dflashEnabled: false, dflashTokens: "8", draftRepositoryId: "", draftRevision: "", wslPinMemory: false,
    vllmMmProcessor: "",
    vllmImageLimit: "",
    vllmAudioLimit: "",
    vllmVideoLimit: "",
    trustRemoteCode: false,
    trustReviewSha: "",
    enforceEager: false,
    prefixCaching: true,
    gpuUtilizationBasisPoints: "9000",
    llamaKvDtype: "",
    llamaKvDtypeV: "",
    vbrCodec: "",
    vbrEntry: "",
    vbrVramMib: "1024",
    vbrFloor: "4.125",
    vbrReclaimFloor: "8.125",
    vbrResetFraction: "0.25",
    llamaThreads: "",
    llamaBatchSize: "256",
    llamaBatchAutomatic: true,
    llamaUbatchSize: "",
    flashAttention: "auto",
    mmap: true,
    mlock: false,
    splitMode: "layer",
    mainGpuUuid: "",
    toolTemplate: false,
    reasoning: "auto",
    reasoningBudget: "",
    reasoningEffort: "",
    gpuLayers: "0",
    tensorSplit: ""
  };
}

function buildLaunchConfiguration(form, allowWslPinMemory) {
  const runtime = PRESET_RUNTIME[form.presetId];
  if (!runtime) throw new TypeError("Choose a supported local inference preset");
  if (!/^\d+$/.test(form.cpuMillicores) || Number(form.cpuMillicores) < 1) throw new TypeError("CPU cores reserved must be positive, in increments of 0.001 core.");
  const gpu = parseGpuReservations(form.gpuReservations);
  // The Python launch contract canonicalizes roles lexicographically before
  // returning the reviewed configuration. Send that same canonical order so
  // the plan identity comparison is exact for multi-role routes.
  const roles = ROLE_KINDS.filter((role) => form.roles.has(role)).sort();
  const modelBinding = ["vllm", "sglang", "exllamav3"].includes(runtime.engine)
    ? {
        kind: "huggingface_snapshot",
        repository_id: inputIdentifier(form.repositoryId.trim(), "Hugging Face repository", HF_REPOSITORY_ID),
        revision: inputText(form.revision.trim(), "Hugging Face revision", 40)
      }
    : form.bindingKind === "huggingface_file"
      ? validateHubBinding({
          kind: "huggingface_file",
          repository_id: inputIdentifier(form.repositoryId.trim(), "Hugging Face repository", HF_REPOSITORY_ID),
          revision: inputText(form.revision.trim(), "Hugging Face revision", 40),
          filename: inputIdentifier(form.hubFilename.trim(), "Hugging Face filename", HF_FILENAME),
          sha256: inputIdentifier(form.hubSha256.trim(), "Hugging Face file SHA-256", SHA256)
        })
      : {
          kind: "product_artifact",
          artifact_id: inputIdentifier(form.artifactId.trim(), "GGUF artifact identity", ARTIFACT_ID)
        };
  const engineOptions = runtime.engine === "tqllm" ? {
      kv_cache_dtype:"q8", gpu_reserve_mib:inputInteger(form.tqReserve,"GPU free reserve",512,1048576),
      prefill_chunk:inputInteger(form.tqPrefill,"Prefill chunk",128,2048), gemm_rows:inputInteger(form.tqGemm,"GEMM rows",256,8192),
      graph_cache:inputInteger(form.tqGraph,"Graph cache",0,128), prompt_caching:Number(form.capacity)===1 && form.tqPromptCache,
      reasoning:form.tqReasoning, reasoning_budget:inputInteger(form.tqBudget,"Reasoning token budget",0,32768),
      max_output_tokens:inputInteger(form.tqMaxOutput,"Engine reply ceiling",1,32768)
    } : runtime.engine === "magnitude" ? {load_timeout_seconds:inputInteger(form.magnitudeTimeout,"Model load deadline",30,1800)}
    : form.presetId === "local.strata-qwen36" ? {
      gpu_reserve_mib:inputInteger(form.strataReserve,"GPU free reserve MiB",512,131072),
      prefill_tokens:inputInteger(form.strataPrefill,"Prefill tokens",0,4096),
      speculation_tokens:inputInteger(form.strataSpeculation,"Embedded MTP tokens",0,4),
      reasoning_effort:form.strataEffort,reasoning_budget:inputInteger(form.strataBudget,"Reasoning token budget",0,32768)
    } : runtime.engine === "strata" ? {
      kv_cache_dtype: "int8", gpu_reserve_mib: inputInteger(form.strataReserve,"GPU free reserve MiB",512,131072),
      prefill_tokens: inputInteger(form.strataPrefill,"Prefill tokens",0,8192),
      ...(form.strataPleIo === "mmap" ? {ple_io:"mmap"} : {}),
      speculation_tokens: inputInteger(form.strataSpeculation,"MTP speculation tokens",0,4),
      reasoning_effort: form.strataEffort, reasoning_budget: inputInteger(form.strataBudget,"Reasoning token budget",0,32768)
    } : runtime.engine === "exllamav3" ? {
      kv_cache_dtype: "Q8", chunk_size: inputInteger(form.exlChunk, "Chunk size", 128, 8192),
      gpu_reserve_mib: inputInteger(form.exlGpuReserve, "GPU free reserve MiB", 256, 32768)
    } : runtime.engine === "ninfer" ? {
      kv_cache_dtype: "int8", greedy: true, prefill_chunk: inputInteger(form.ninferChunk, "Prefill chunk", 128, 256),
      host_kv_mib: inputInteger(form.ninferHostKv, "Host KV MiB", 64, 4096)
    } : runtime.runtimeBuild === "hyperqwen" ? {
      dtype: "bfloat16", quantization: null, kv_cache_dtype: "bfloat16", tool_parser: "qwen3_coder", reasoning_parser: "qwen3",
      trust_remote_code: false, trust_remote_code_review_sha256: null, enforce_eager: true, prefix_caching: true,
      gpu_memory_utilization_basis_points: inputInteger(form.gpuUtilizationBasisPoints, "GPU utilization basis points", 1, 9500)
    } : runtime.engine === "sglang"
    ? {
        dtype: form.sglangDtype, quantization: form.sglangQuantization || null,
        kv_cache_dtype: form.sglangKvDtype, tool_parser: form.sglangToolParser.trim() || null,
        reasoning_parser: form.sglangReasoningParser.trim() || null,
        attention_backend: form.sglangAttentionBackend.trim() || null,
        linear_attention_backend: form.sglangLinearAttentionBackend.trim() || null,
        prefix_caching: form.prefixCaching, enforce_eager: form.enforceEager,
        gpu_memory_utilization_basis_points: inputInteger(form.sglangGpuUtilization, "GPU utilization basis points", 1, 9500),
        chunked_prefill_size: inputInteger(form.sglangChunkedPrefill, "Chunked prefill size", 128, 131072),
        max_total_tokens: form.sglangMaxTotalTokens.trim() ? inputInteger(form.sglangMaxTotalTokens, "Shared token pool limit", 512, 2_097_152 * 64) : null,
        ...(form.sglangWatchdogSeconds.trim() ? { watchdog_timeout_seconds: inputInteger(form.sglangWatchdogSeconds, "SGLang watchdog seconds", 30, 1800) } : {})
      }
    : runtime.engine === "vllm" ? {
        ...vllmMultimodalForm(form),
        dtype: form.vllmDtype,
        quantization: form.vllmQuantization || null,
        kv_cache_dtype: form.vllmKvDtype || null,
        tool_parser: form.vllmToolParser.trim() || null,
        ...(form.vllmReasoningParser.trim() ? { reasoning_parser: form.vllmReasoningParser.trim() } : {}),
        ...(form.dflashEnabled ? { dflash_tokens: inputInteger(form.dflashTokens, "DFlash tokens", 1, 16),
          ...(allowWslPinMemory && form.wslPinMemory ? { wsl_pin_memory: true } : {}) } : {}),
        trust_remote_code: form.trustRemoteCode,
        trust_remote_code_review_sha256: form.trustRemoteCode ? form.trustReviewSha.trim() : null,
        enforce_eager: form.enforceEager,
        prefix_caching: form.prefixCaching,
        gpu_memory_utilization_basis_points: inputInteger(form.gpuUtilizationBasisPoints, "GPU utilization basis points", 1, 9500)
      }
    : {
        kv_cache_dtype: form.llamaKvDtype || null,
        ...([form.llamaKvDtype, form.llamaKvDtypeV].some(value => ["sjkvarn4", "kvarn4", "kvarn5"].includes(value))
          ? { kv_tail_tokens: inputInteger(form.kvTailTokens, "Exact KV tail", 128, 131072) } : {}),
        ...(form.presetId === "local.llama-cpp-stock-next" ? { speculation: form.speculation } : {}),
        ...(runtime.runtimeBuild === "expert-cache" ? { cpu_expert_cache: inputInteger(form.expertCacheSlots, "Expert cache slots", 1, 256) } : {}),
        ...(form.llamaKvDtypeV ? { kv_cache_dtype_v: form.llamaKvDtypeV } : {}),
        ...([form.llamaKvDtype, form.llamaKvDtypeV].includes("vbr") ? { buun_vbr: {
          ...(form.vbrCodec ? { codec: form.vbrCodec } : {}),
          ...(form.vbrEntry ? { entry: form.vbrEntry } : {}),
          vram_mib: inputInteger(form.vbrVramMib, "VBR memory MiB", 64, 1_048_576),
          floor_bpv: form.vbrFloor.trim() === "" ? NaN : Number(form.vbrFloor),
          reclaim_floor_bpv: form.vbrReclaimFloor.trim() === "" ? NaN : Number(form.vbrReclaimFloor),
          reset_keep_fraction: form.vbrResetFraction.trim() === "" ? NaN : Number(form.vbrResetFraction)
        } } : {}),
        threads: form.llamaThreads.trim() === "" ? null : inputInteger(form.llamaThreads, "llama.cpp threads", 1, 4_096),
        batch_size: inputInteger(form.llamaBatchSize, "llama.cpp batch size", 1, 2_097_152),
        ...(form.llamaUbatchSize.trim() ? { ubatch_size: inputInteger(form.llamaUbatchSize, "Physical batch size", 1, Number(form.llamaBatchSize)) } : {}),
        ...(form.flashAttention !== "auto" ? { flash_attention: form.flashAttention } : {}),
        ...(!form.mmap ? { mmap: false } : {}),
        ...(form.mlock ? { mlock: true } : {}),
        ...(form.splitMode !== "layer" ? { split_mode: form.splitMode } : {}),
        ...(form.mainGpuUuid ? { main_gpu_uuid: form.mainGpuUuid } : {}),
        tool_template: form.toolTemplate,
        reasoning: form.reasoning,
        ...(form.reasoningEffort ? { reasoning_effort: form.reasoningEffort } : {}),
        reasoning_budget: form.reasoningBudget === "" ? null : inputInteger(form.reasoningBudget, "reasoning budget", -1, 2_097_152),
        gpu_layers: form.gpuLayers === "all" ? "all" : inputInteger(form.gpuLayers, "GPU layers", 0, 1_000_000),
        tensor_split: parseTensorSplit(form.tensorSplit)
      };
  return validateLaunchConfiguration({
    schema_version: "1.0.0",
    instance_id: form.instanceId.trim(),
    preset_ref: form.presetId,
    engine: runtime.engine,
    runtime_build: runtime.runtimeBuild,
    port: inputInteger(form.port, "private port", PRIVATE_PORT_MIN, PRIVATE_PORT_MAX),
    served_model_id: runtime.engine === "magnitude" ? `hf:${modelBinding.repository_id}/${modelBinding.filename}` : form.servedModelId.trim(),
    model_binding: modelBinding,
    ...(runtime.engine === "tqllm" && form.tqDraftEnabled ? {
      draft_model_binding:validateHubBinding({kind:"huggingface_file",repository_id:form.tqDraftRepository.trim(),revision:form.tqDraftRevision.trim(),filename:form.tqDraftFilename.trim(),sha256:form.tqDraftSha256.trim()},"tqLLM draft"),
      companion_model_binding:validateHubBinding({kind:"huggingface_file",repository_id:form.tqVocabularyRepository.trim(),revision:form.tqVocabularyRevision.trim(),filename:form.tqVocabularyFilename.trim(),sha256:form.tqVocabularySha256.trim()},"tqLLM vocabulary")
    } : {}),
    ...(runtime.engine === "strata" && form.presetId !== "local.strata-qwen36" ? {companion_model_binding: validateHubBinding({kind:"huggingface_file",
      repository_id:form.repositoryId.trim(), revision:form.revision.trim(), filename:form.companionFilename.trim(), sha256:form.companionSha256.trim()}, "Strata second shard"),
      ...(engineOptions.speculation_tokens ? {draft_model_binding:validateHubBinding({kind:"huggingface_file",
        repository_id:form.strataDraftRepository.trim(), revision:form.strataDraftRevision.trim(), filename:form.strataDraftFilename.trim(), sha256:form.strataDraftSha256.trim()}, "Strata MTP draft")} : {})} : {}),
    ...(runtime.engine === "vllm" && runtime.runtimeBuild !== "hyperqwen" && form.dflashEnabled ? { draft_model_binding: {
      kind: "huggingface_snapshot", repository_id: form.draftRepositoryId.trim(), revision: form.draftRevision.trim()
    } } : {}),
    ...(runtime.engine === "llama_cpp" && form.projectorKind !== "none" ? {projector_binding:
      form.projectorKind === "product_artifact"
        ? {kind:"product_artifact", artifact_id:inputIdentifier(form.projectorArtifactId.trim(), "Projector artifact identity", ARTIFACT_ID)}
        : validateHubBinding({kind:"huggingface_file", repository_id:form.projectorRepositoryId.trim(),
          revision:form.projectorRevision.trim(), filename:form.projectorFilename.trim(), sha256:form.projectorSha256.trim()}, "Projector Hub binding")
    } : {}),
    supported_roles: roles,
    capacity: inputInteger(form.capacity, "capacity", 1, 64),
    context_tokens: inputInteger(form.contextTokens, "context tokens", 512, 2_097_152),
    resource_request: {
      cpu_millicores: inputInteger(form.cpuMillicores, "CPU millicores", 1, Number.MAX_SAFE_INTEGER),
      ram_bytes: mibToBytes(form.ramMib, "RAM MiB", { allowZero: false }),
      process_slots: inputInteger(form.processSlots, "process slots", 1, Number.MAX_SAFE_INTEGER),
      io_read_bytes_per_second: mibToBytes(form.ioReadMib, "disk read MiB/s"),
      io_write_bytes_per_second: mibToBytes(form.ioWriteMib, "disk write MiB/s"),
      vram_bytes_by_device: gpu.vramBytesByDevice,
      network_receive_bytes_per_second: mibToBytes(form.networkReceiveMib, "network receive MiB/s"),
      network_send_bytes_per_second: mibToBytes(form.networkSendMib, "network send MiB/s"),
      provider_slots_by_provider: {}
    },
    gpu_uuids: gpu.gpuUuids,
    engine_options: engineOptions
  });
}

function loadFormFromConfiguration(raw) {
  const configuration = {...raw, preset_ref:String(raw.preset_ref).replace(/@1\.0\.0$/u, "")};
  validateLaunchConfiguration(configuration);
  const form = defaultLoadForm(), options = configuration.engine_options, resources = configuration.resource_request;
  for (const [field,key] of Object.entries({instanceId:"instance_id",servedModelId:"served_model_id",port:"port",capacity:"capacity",contextTokens:"context_tokens",presetId:"preset_ref"})) form[field]=String(configuration[key]);
  form.roles=new Set(configuration.supported_roles);
  const binding=configuration.model_binding;
  form.bindingKind=binding.kind; form.artifactId=binding.artifact_id??"";
  form.repositoryId=binding.repository_id??""; form.revision=binding.revision??"";
  form.hubFilename=binding.filename??""; form.hubSha256=binding.sha256??"";
  const draft=configuration.draft_model_binding;
  if (configuration.engine === "tqllm" && draft) {
    form.tqDraftEnabled=true;
    for (const [prefix,binding] of [["tqDraft",draft],["tqVocabulary",configuration.companion_model_binding]]) {
      for (const [suffix,key] of [["Repository","repository_id"],["Revision","revision"],["Filename","filename"],["Sha256","sha256"]]) form[prefix+suffix]=binding[key];
    }
  } else if (configuration.engine === "strata" && configuration.preset_ref !== "local.strata-qwen36") {
    form.companionFilename=configuration.companion_model_binding.filename; form.companionSha256=configuration.companion_model_binding.sha256;
    if (draft) {
      form.strataDraftRepository=draft.repository_id; form.strataDraftRevision=draft.revision;
      form.strataDraftFilename=draft.filename; form.strataDraftSha256=draft.sha256;
    }
  } else if (draft) {
    form.dflashEnabled=true; form.draftRepositoryId=draft.repository_id; form.draftRevision=draft.revision;
    form.dflashTokens=String(options.dflash_tokens); form.wslPinMemory=options.wsl_pin_memory ?? false;
  }
  const projector=configuration.projector_binding;
  if (projector) {
    form.projectorKind=projector.kind; form.projectorArtifactId=projector.artifact_id??"";
    form.projectorRepositoryId=projector.repository_id??""; form.projectorRevision=projector.revision??"";
    form.projectorFilename=projector.filename??""; form.projectorSha256=projector.sha256??"";
  }
  form.cpuMillicores=String(resources.cpu_millicores); form.processSlots=String(resources.process_slots);
  const mib = value => {
    if (value % MIB) throw new TypeError("This saved setup uses byte-level reservations. Ask Rocko to use the saved configuration, or save whole-MiB reservations to edit them in this form.");
    return String(value/MIB);
  };
  for (const [field,key] of Object.entries({ramMib:"ram_bytes",ioReadMib:"io_read_bytes_per_second",ioWriteMib:"io_write_bytes_per_second",networkReceiveMib:"network_receive_bytes_per_second",networkSendMib:"network_send_bytes_per_second"})) form[field]=mib(resources[key]);
  form.gpuReservations=configuration.gpu_uuids.map(gpu=>`${gpu}=${mib(resources.vram_bytes_by_device[gpu])}`).join("\n");
  if (configuration.engine === "strata") form.strataPleIo = options.ple_io ?? "direct";
  const map = configuration.engine === "tqllm" ? {tqReserve:"gpu_reserve_mib",tqPrefill:"prefill_chunk",tqGemm:"gemm_rows",tqGraph:"graph_cache",tqReasoning:"reasoning",tqBudget:"reasoning_budget",tqMaxOutput:"max_output_tokens"}
    : configuration.engine === "magnitude" ? {magnitudeTimeout:"load_timeout_seconds"}
    : configuration.engine === "strata" ? {strataReserve:"gpu_reserve_mib", strataPrefill:"prefill_tokens", strataSpeculation:"speculation_tokens", strataEffort:"reasoning_effort", strataBudget:"reasoning_budget", strataPleIo:"ple_io"}
    : configuration.engine === "exllamav3" ? {exlChunk:"chunk_size",exlGpuReserve:"gpu_reserve_mib"}
    : configuration.engine === "ninfer" ? {ninferChunk:"prefill_chunk",ninferHostKv:"host_kv_mib"}
    : configuration.engine === "sglang" ? {
    sglangDtype:"dtype", sglangQuantization:"quantization", sglangKvDtype:"kv_cache_dtype", sglangToolParser:"tool_parser", sglangReasoningParser:"reasoning_parser", sglangAttentionBackend:"attention_backend", sglangLinearAttentionBackend:"linear_attention_backend", sglangChunkedPrefill:"chunked_prefill_size", sglangMaxTotalTokens:"max_total_tokens", sglangWatchdogSeconds:"watchdog_timeout_seconds", sglangGpuUtilization:"gpu_memory_utilization_basis_points"
  } : configuration.engine === "vllm" ? {
    vllmDtype:"dtype",vllmQuantization:"quantization",vllmKvDtype:"kv_cache_dtype",vllmToolParser:"tool_parser",vllmReasoningParser:"reasoning_parser",trustReviewSha:"trust_remote_code_review_sha256",gpuUtilizationBasisPoints:"gpu_memory_utilization_basis_points"
  } : {
    llamaKvDtype:"kv_cache_dtype",llamaKvDtypeV:"kv_cache_dtype_v",llamaThreads:"threads",llamaBatchSize:"batch_size",llamaUbatchSize:"ubatch_size",flashAttention:"flash_attention",splitMode:"split_mode",mainGpuUuid:"main_gpu_uuid",reasoning:"reasoning",reasoningBudget:"reasoning_budget",reasoningEffort:"reasoning_effort",gpuLayers:"gpu_layers"
  };
  for (const [field,key] of Object.entries(map)) if (Object.hasOwn(options,key)) form[field]=options[key] == null ? "" : String(options[key]);
  if (configuration.engine === "llama_cpp" && Object.hasOwn(options,"batch_size")) form.llamaBatchAutomatic = false;
  for (const [field,key] of Object.entries({trustRemoteCode:"trust_remote_code",enforceEager:"enforce_eager",prefixCaching:"prefix_caching",mmap:"mmap",mlock:"mlock",toolTemplate:"tool_template"})) if (Object.hasOwn(options,key)) form[field]=options[key];
  if (configuration.engine === "tqllm") form.tqPromptCache=options.prompt_caching;
  form.tensorSplit=(options.tensor_split??[]).join(",");
  form.kvTailTokens = String(options.kv_tail_tokens ?? 1024);
  form.speculation = options.speculation ?? "none";
  form.expertCacheSlots = String(options.cpu_expert_cache ?? 8);
  if (options.buun_vbr) { form.vbrCodec = options.buun_vbr.codec ?? ""; form.vbrEntry = options.buun_vbr.entry ?? ""; }
  if (options.buun_vbr) for (const [field,key] of Object.entries({vbrVramMib:"vram_mib",vbrFloor:"floor_bpv",vbrReclaimFloor:"reclaim_floor_bpv",vbrResetFraction:"reset_keep_fraction"})) form[field]=String(options.buun_vbr[key]);
  for (const [field,key] of [["vllmImageLimit","image"],["vllmAudioLimit","audio"],["vllmVideoLimit","video"]]) form[field]=options.limit_mm_per_prompt?.[key] == null ? "" : String(options.limit_mm_per_prompt[key]);
  form.vllmMmProcessor=options.mm_processor_kwargs ? JSON.stringify(options.mm_processor_kwargs) : "";
  return form;
}

function checkboxControl(el, checked, label, onChange) {
  const shell = el("label", "creator-field");
  const row = el("span", "creator-truth-row");
  const control = el("input", "creator-checkbox");
  control.type = "checkbox";
  control.checked = checked;
  control.addEventListener("change", () => onChange(control.checked));
  row.append(control, el("span", "creator-field-label", label));
  shell.append(row);
  return shell;
}

function createLoadRenderer(context, shared) {
  const { el, panel, client, applicationClient, makeIdentity, notify, reportError } = context;
  return function renderModelsLoad() {
    const lifecycle = activeLifecycle(reportError);
    const linuxHost = () => applicationClient.hostPlatform?.() === "linux";
    let onDemandPanel = null;
    const initialForm = shared.loadDraft ? {...shared.loadDraft, roles:new Set(shared.loadDraft.roles)} : defaultLoadForm();
    if (shared.pendingModelBinding) {
      const binding = validateDownloadedBinding(shared.pendingModelBinding);
      initialForm.presetId = "local.llama-cpp-stock";
      initialForm.bindingKind = binding.kind;
      if (binding.kind === "product_artifact") {
        initialForm.artifactId = binding.artifact_id;
      } else {
      initialForm.repositoryId = binding.repository_id;
      initialForm.revision = binding.revision;
      initialForm.hubFilename = binding.filename;
      initialForm.hubSha256 = binding.sha256;
      if (binding.filename.endsWith(".ninfer")) initialForm.presetId = "local.ninfer-3090";
      if (binding.repository_id===STRATA_RECIPE.repositoryId && binding.revision===STRATA_RECIPE.revision &&
          binding.filename===STRATA_RECIPE.hubFilename && binding.sha256===STRATA_RECIPE.hubSha256) {
        Object.assign(initialForm,STRATA_RECIPE,{presetId:"local.strata",bindingKind:"huggingface_file"});
      }
      const baseName = binding.filename.split("/").pop().replace(/\.(gguf|ninfer)$/iu, "");
      const portable = baseName.toLocaleLowerCase().replace(/[^a-z0-9._-]+/gu, "-").replace(/^-+|-+$/gu, "").slice(0, 95);
      if (portable) {
        initialForm.instanceId = portable;
        initialForm.servedModelId = `${binding.repository_id}/${portable}`.slice(0, 128);
      }
      }
      shared.pendingModelBinding = null;
    }
    if (shared.pendingProjectorBinding) {
      const binding = validateDownloadedBinding(shared.pendingProjectorBinding);
      if (PRESET_RUNTIME[initialForm.presetId]?.engine !== "llama_cpp") initialForm.presetId = "local.llama-cpp-stock";
      initialForm.projectorKind = binding.kind;
      if (binding.kind === "product_artifact") {
        initialForm.projectorArtifactId = binding.artifact_id;
      } else {
      initialForm.projectorRepositoryId = binding.repository_id;
      initialForm.projectorRevision = binding.revision;
      initialForm.projectorFilename = binding.filename;
      initialForm.projectorSha256 = binding.sha256;
      }
      shared.pendingProjectorBinding = null;
    }
    if (initialForm.llamaBatchAutomatic === true) initialForm.llamaBatchSize = defaultLlamaBatch(initialForm.presetId);
    const state = {
      readStatus: "loading",
      actionStatus: "idle",
      presets: null,
      fleet: null,
      gpuNames: new Map(),
      error: null,
      formError: null,
      plan: null,
      receipt: null,
      confirmed: false,
      stale: false,
      outcomeUnknown: false,
      savedSetups: null, savedName: "", savedStatus: "", savedOpen: false,
      openLoadDetails: new Set(),
      form: initialForm
    };

    function loadDetails(key, label) {
      const disclosure = el("details", "creator-advanced");
      disclosure.dataset.loadDisclosure = key;
      disclosure.open = state.openLoadDetails.has(key);
      disclosure.append(el("summary", "", label));
      disclosure.addEventListener("toggle", () => {
        if (disclosure.open) state.openLoadDetails.add(key);
        else state.openLoadDetails.delete(key);
      });
      return disclosure;
    }

    function invalidatePlan() {
      state.plan = null;
      state.confirmed = false;
      state.receipt = null;
      state.formError = null;
      const status = panel().querySelector("[data-model-load-plan-state]");
      if (status) status.textContent = "Configuration changed. Review a fresh no-effect plan before loading.";
      const effect = panel().querySelector("[data-model-load-effect]");
      if (effect) effect.disabled = true;
      const confirm = panel().querySelector("[data-model-load-confirm]");
      if (confirm) confirm.checked = false;
    }

    function bindText(control, key) {
      control.addEventListener("input", () => {
        state.form[key] = control.value;
        invalidatePlan();
      });
      return control;
    }

    function bindSelect(control, key, { redraw = false } = {}) {
      control.addEventListener("change", () => {
        state.form[key] = control.value;
        if (key === "reasoning" && control.value === "off") state.form.reasoningEffort = "";
        if (key === "llamaBatchSize") state.form.llamaBatchAutomatic = false;
        invalidatePlan();
        if (redraw) draw();
      });
      return control;
    }

    function bindPresetSelect(control) {
      control.addEventListener("change", () => {
        state.form.presetId = control.value;
        if (control.value !== "local.llama-cpp-stock-next") state.form.reasoningEffort = "";
        const runtime = PRESET_RUNTIME[control.value];
        if (state.form.llamaBatchAutomatic === true) state.form.llamaBatchSize = defaultLlamaBatch(control.value);
        if (["ninfer", "strata", "tqllm", "magnitude"].includes(runtime?.engine)) state.form.bindingKind = "huggingface_file";
        if (state.form.presetId === "local.strata-qwen36") Object.assign(state.form,{strataSpeculation:"0",strataEffort:"none",strataBudget:"0"});
        if (runtime?.runtimeBuild !== "buun") {
          const allowed = llamaCacheTypes(runtime?.runtimeBuild);
          if (!allowed.includes(state.form.llamaKvDtype)) state.form.llamaKvDtype = "";
          if (!allowed.includes(state.form.llamaKvDtypeV)) state.form.llamaKvDtypeV = "";
        }
        if (runtime?.gpuPolicy === "forbidden") {
          state.form.gpuReservations = "";
          state.form.gpuLayers = "0";
          state.form.tensorSplit = "";
          state.form.splitMode = "layer";
          state.form.mainGpuUuid = "";
        }
        invalidatePlan();
        draw();
      });
      return control;
    }

    function selectedRuntime() {
      return PRESET_RUNTIME[state.form.presetId] || PRESET_RUNTIME["local.llama-cpp-stock"];
    }

    async function savedSetupsAction(action) {
      if (!lifecycle.active || state.readStatus !== "ready" || state.actionStatus !== "idle" || state.outcomeUnknown) return;
      const name=state.savedName.trim(), existing=state.savedSetups?.find(row=>row.name===name);
      let configuration;
      try { if(action==="save") configuration=buildLaunchConfiguration(state.form, !linuxHost()); }
      catch(error){state.savedStatus=safeError(error,"Setup is invalid.");draw();return;}
      const request=lifecycle.begin(); state.actionStatus="saving";state.savedOpen=true;state.savedStatus="Working...";draw();
      try {
        if(action==="save") await client.saveLoadPreset(name,configuration,existing?.configuration_sha256??null,{signal:request.controller.signal});
        if(action==="delete") {
          if(!existing) throw new TypeError("Choose a saved setup first.");
          await client.deleteLoadPreset(name,existing.configuration_sha256,{signal:request.controller.signal});
        }
        const presets=await client.loadPresets({signal:request.controller.signal});
        if(!lifecycle.current(request.epoch,request.controller))return;
        state.savedSetups=presets;state.savedStatus=action==="save"?"Setup saved. Loading still needs a fresh review.":action==="delete"?"Saved setup removed. Loaded models are unchanged.":`${presets.length} saved setups.`;
      } catch(error) {
        if(!lifecycle.current(request.epoch,request.controller))return;
        state.savedStatus=safeError(error,"Saved setups are unavailable. Refresh to check the outcome.");
      } finally {if(lifecycle.current(request.epoch,request.controller)){state.actionStatus="idle";draw();}}
    }

    function renderSavedSetups(container) {
      const details=el("details","panel creator-advanced");details.open=state.savedOpen;
      details.append(el("summary","","Saved load setups"),el("p","creator-field-help","Save the model, context, GPU and cache settings. Applying a setup fills the form without starting the model. Model files are managed separately."));
      details.addEventListener("toggle",()=>{state.savedOpen=details.open;});
      const actions=el("div","creator-actions"), refresh=makeButton(el,"Show saved setups","button secondary");
      refresh.addEventListener("click",()=>savedSetupsAction("list"));actions.append(refresh);
      if(state.savedSetups){
        const choice=select(el,state.savedName,state.savedSetups.map(row=>[row.name,row.name]));
        choice.addEventListener("change",()=>{state.savedName=choice.value;draw();});
        details.append(field(el,"Saved setup",choice));
        const apply=makeButton(el,"Apply setup","button secondary");
        apply.disabled=!state.savedSetups.some(row=>row.name===state.savedName);
        apply.addEventListener("click",()=>{
          if(state.actionStatus!=="idle"||state.outcomeUnknown)return;
          try{
            const row=state.savedSetups.find(row=>row.name===state.savedName);
            const form=loadFormFromConfiguration(row.configuration);
            if(!state.presets.presets.some(preset=>preset.preset_id===form.presetId))throw new TypeError("This setup's engine preset is unavailable in the current catalog.");
            state.form=form;invalidatePlan();state.savedStatus="Setup applied. Review its current resources before loading.";
          }catch(error){state.savedStatus=safeError(error,"Cannot apply setup.");}
          draw();
        });actions.append(apply);
        const remove=makeButton(el,"Delete saved setup","button secondary");remove.disabled=apply.disabled;
        remove.addEventListener("click",()=>savedSetupsAction("delete"));actions.append(remove);
      }
      const name=input(el,"text",state.savedName,{placeholder:"e.g. Qwen - 16K, two slots",maxLength:64});
      name.addEventListener("input",()=>{state.savedName=name.value;});
      details.append(field(el,"Setup name",name));
      const save=makeButton(el,"Save current setup","button secondary");save.addEventListener("click",()=>savedSetupsAction("save"));actions.append(save);
      details.append(actions,el("p","creator-field-help",state.savedStatus));
      setControlsDisabled(details,state.readStatus!=="ready"||state.actionStatus!=="idle"||state.outcomeUnknown);
      container.append(details);
      onDemandPanel ||= createOnDemandSetup({invoke: (path, options) => applicationClient.invoke(path, options), makeIdentity,
        documentRef: {createElement: tag => el(tag)}, getRecipe: () => ({backend: "local", configuration: buildLaunchConfiguration(state.form, !linuxHost())})});
      container.append(onDemandPanel);
    }

    function renderCoreFields(container) {
      const runtime = selectedRuntime();
      const grid = el("div", "creator-form-grid two");
      const presetOptions = (state.presets?.presets || []).map((preset) => [preset.preset_id, `${preset.display_name} - ${humanize(preset.qualification_state)} / ${humanize(preset.installation_state)}`]);
      grid.append(
        field(el, "Engine preset", bindPresetSelect(select(el, state.form.presetId, presetOptions)), "Install and check an engine before reviewing a model load."),
        field(el, "Requests at once", bindText(input(el, "number", state.form.capacity, { min: 1, max: ["ninfer", "magnitude"].includes(runtime.engine) ? 2 : 64 }), "capacity"), "Each extra request needs context memory. Requests beyond the loaded capacity are refused rather than queued here."),
        field(el, ["llama_cpp", "tqllm"].includes(runtime.engine) ? "Shared context tokens" : "Context tokens per request", bindText(input(el, "number", state.form.contextTokens, { min: runtime.engine === "ninfer" ? 2048 : 512, max: runtime.engine === "ninfer" ? 16384 : 2_097_152 }), "contextTokens"), ["llama_cpp", "tqllm"].includes(runtime.engine)
          ? "Shared across concurrent slots. For example, 16,384 tokens with 4 slots gives each request 4,096 tokens for instructions, tools and replies. Allow at least 512 tokens per slot."
          : "Maximum context for each request, including instructions, tools and replies. More concurrent slots require additional memory.")
      );
      container.append(grid);
      const identity = loadDetails("identity", "Advanced: model identity and internal port");
      const identities = el("div", "creator-form-grid two");
      identities.append(
        field(el, "Instance ID", bindText(input(el, "text", state.form.instanceId, { placeholder: "model-1" }), "instanceId"), "Unique name for this load; Agent Rocko creates its model route from this value."),
        field(el, "Served model ID", bindText(input(el, "text", state.form.servedModelId, { placeholder: "org/model-or-alias" }), "servedModelId"), "Model name exposed to clients. Filled from Model Library when available."),
        field(el, "Private worker port", bindText(input(el, "number", state.form.port, { min: PRIVATE_PORT_MIN, max: PRIVATE_PORT_MAX }), "port"), `Internal only, ${PRIVATE_PORT_MIN}–${PRIVATE_PORT_MAX}. Other apps connect through Agent Rocko's gateway.`));
      identity.append(identities);container.append(identity);
      const binding = el("section", "models-detail-section");
      binding.append(el("h3", "", ["vllm", "sglang", "exllamav3"].includes(runtime.engine) ? "Already-local Hugging Face snapshot" : runtime.engine === "ninfer" ? "Already-local NInfer model" : "Already-local GGUF artifact"));
      const bindingGrid = el("div", "creator-form-grid two");
      if (["vllm", "sglang", "exllamav3"].includes(runtime.engine)) {
        bindingGrid.append(
          field(el, "Repository ID", bindText(input(el, "text", state.form.repositoryId, { placeholder: "Organization/Model" }), "repositoryId"), "Must resolve from the managed local snapshot cache."),
          field(el, "Exact commit revision", bindText(input(el, "text", state.form.revision, { placeholder: "40 lowercase hex characters" }), "revision"), "Branches and moving tags are intentionally rejected.")
        );
      } else {
        bindingGrid.append(field(
          el,
          runtime.engine === "ninfer" ? "NInfer source" : "GGUF source",
          bindSelect(select(el, state.form.bindingKind, [
            ...(["ninfer", "strata", "tqllm", "magnitude"].includes(runtime.engine) ? [] : [["product_artifact", "Agent Rocko product artifact"]]),
            ["huggingface_file", "Downloaded shared Hub file"]
          ]), "bindingKind", { redraw: true }),
          "Both sources are immutable and already local; neither causes a download during load."
        ));
        if (state.form.bindingKind === "huggingface_file") {
          bindingGrid.append(
            field(el, "Repository ID", bindText(input(el, "text", state.form.repositoryId, { placeholder: "Organization/Model-GGUF" }), "repositoryId")),
            field(el, "Exact commit revision", bindText(input(el, "text", state.form.revision, { placeholder: "40 lowercase hex characters" }), "revision")),
            field(el, "Repository filename", bindText(input(el, "text", state.form.hubFilename, { placeholder: runtime.engine === "ninfer" ? "model.ninfer" : "Model-Q4_K_M.gguf" }), "hubFilename")),
            field(el, "Verified file SHA-256", bindText(input(el, "text", state.form.hubSha256, { placeholder: "64 lowercase hex characters" }), "hubSha256"), "Filled automatically when selected from Model Library.")
          );
        } else {
          bindingGrid.append(field(el, "GGUF artifact identity", bindText(input(el, "text", state.form.artifactId, { placeholder: `sha256:${"0".repeat(64)}` }), "artifactId"), "Immutable Agent Rocko artifact; paths and URLs are not accepted."));
        }
      }
      if (state.form.presetId === "local.strata-qwen36") {
        binding.append(el("p","creator-field-help","Choose one complete Qwen3.6-35B-A3B GGUF from an MTP repository. The draft is embedded in that file. No second shard, weight conversion or additional model copy is needed. Download from Model Library first; loading is offline."));
      } else if (runtime.engine === "strata") {
        bindingGrid.append(
          field(el,"Second shard filename",bindText(input(el,"text",state.form.companionFilename),"companionFilename")),
          field(el,"Second shard SHA-256",bindText(input(el,"text",state.form.companionSha256),"companionSha256")));
        const recipe=makeButton(el,"Use tested Strata model recipe","button secondary");
        recipe.addEventListener("click",()=>{Object.assign(state.form,STRATA_RECIPE,{bindingKind:"huggingface_file"});invalidatePlan();draw();});
        const find=(label,source)=>{const b=makeButton(el,label,"button secondary");b.addEventListener("click",()=>{shared.loadDraft={...state.form,roles:new Set(state.form.roles)};shared.pendingHubQuery=source.repository_id;shared.pendingHubSource=source;context.navigate("models","library");});return b;};
        binding.append(el("p","creator-field-help","Tested recipe: official Qwen3.8 Flash-Next GSQ/RCO IQ2_XS (two shards, about 68 GB) plus an optional 889 MB MTP draft. Download all selected files from Model Library first. Load never downloads. Use an SSD for disk-backed experts; USB HDDs can be extremely slow. Recipe fills identities only and preserves your resource limits."),recipe,
          find("Find Strata shard 1",{repository_id:STRATA_RECIPE.repositoryId,revision:STRATA_RECIPE.revision,filename:STRATA_RECIPE.hubFilename}),
          find("Find Strata shard 2",{repository_id:STRATA_RECIPE.repositoryId,revision:STRATA_RECIPE.revision,filename:STRATA_RECIPE.companionFilename}),
          find("Find Strata MTP draft",{repository_id:STRATA_RECIPE.strataDraftRepository,revision:STRATA_RECIPE.strataDraftRevision,filename:STRATA_RECIPE.strataDraftFilename}));
        if (Number(state.form.strataSpeculation)>0) {
          for (const [label,key] of [["MTP draft repository","strataDraftRepository"],["MTP draft commit","strataDraftRevision"],["MTP draft filename","strataDraftFilename"],["MTP draft SHA-256","strataDraftSha256"]]) {
            bindingGrid.append(field(el,label,bindText(input(el,"text",state.form[key]),key)));
          }
        }
      }
      binding.append(bindingGrid);
      if (runtime.engine === "llama_cpp") {
        const projector = el("details", "creator-advanced");
        projector.open = state.form.projectorKind !== "none";
        projector.append(el("summary", "", "Vision projector"),
          el("p", "creator-field-help", "Choose the projector published for your model. Download it from Model Library first, then use its projector button. Agent Rocko verifies both files and requires the loaded runtime to report vision support. Reserve memory for the projector as well as the model."));
        const fields = el("div", "creator-form-grid two");
        fields.append(field(el, "Projector source", bindSelect(select(el, state.form.projectorKind,
          [["none","None (text only)"],["product_artifact","Agent Rocko artifact"],["huggingface_file","Downloaded Hub file"]]), "projectorKind", {redraw:true})));
        if (state.form.projectorKind === "product_artifact") fields.append(field(el, "Projector artifact identity", bindText(input(el,"text",state.form.projectorArtifactId,{placeholder:"sha256:..."}),"projectorArtifactId")));
        if (state.form.projectorKind === "huggingface_file") {
          for (const [label,key,placeholder] of [["Projector repository","projectorRepositoryId","Organization/Model-GGUF"],
            ["Projector commit","projectorRevision","40-character commit SHA"],["Projector filename","projectorFilename","mmproj-F16.gguf"],
            ["Projector SHA-256","projectorSha256","64-character verified digest"]]) {
            fields.append(field(el,label,bindText(input(el,"text",state.form[key],{placeholder}),key)));
          }
        }
        projector.append(fields); binding.append(projector);
      }
      container.append(binding);
    }

    function renderRoles(container) {
      const section = el("section", "models-detail-section");
      section.append(el("h3", "", "Eligible orchestration roles"), el("p", "creator-field-help", "Choose at least one role. This does not create an agent or team."));
      const row = el("div", "creator-chip-row");
      for (const role of ROLE_KINDS) {
        const label = el("label", "status-chip");
        const control = el("input", "creator-checkbox");
        control.type = "checkbox";
        control.checked = state.form.roles.has(role);
        control.addEventListener("change", () => {
          if (control.checked) state.form.roles.add(role);
          else state.form.roles.delete(role);
          invalidatePlan();
        });
        label.append(control, el("span", "", humanize(role)));
        row.append(label);
      }
      section.append(row);
      container.append(section);
    }

    function renderResourceFields(container) {
      const runtime = selectedRuntime();
      const details = el("details", "creator-advanced");
      details.open = true;
      details.append(el("summary", "", "Resources and GPU placement"));
      const grid = el("div", "creator-form-grid two");
      const cores = input(el, "number", String(Number(state.form.cpuMillicores) / 1000), { min: 0.001, step: 0.001 });
      cores.addEventListener("input", () => {
        const parts = /^(\d+)(?:\.(\d{1,3}))?$/.exec(cores.value);
        state.form.cpuMillicores = parts ? String(BigInt(parts[1])*1000n+BigInt((parts[2]||"").padEnd(3,"0"))) : "";
        invalidatePlan();
      });
      grid.append(
        field(el, "CPU cores reserved", cores, "One core means one logical CPU. Fractional cores are allowed; 0.5 reserves half a core in Agent Rocko's scheduler."),
        field(el, "RAM MiB", bindText(input(el, "number", state.form.ramMib, { min: 1 }), "ramMib"), "1024 MiB = 1 GiB. Include model working memory and any CPU offload.")
      );
      details.append(grid);
      const limits = loadDetails("resources", "Advanced resource reservations");
      const advancedGrid = el("div", "creator-form-grid two");advancedGrid.append(
        field(el, "Process slots", bindText(input(el, "number", state.form.processSlots, { min: 1 }), "processSlots")),
        field(el, "Disk read MiB/s", bindText(input(el, "number", state.form.ioReadMib, { min: 0 }), "ioReadMib")),
        field(el, "Disk write MiB/s", bindText(input(el, "number", state.form.ioWriteMib, { min: 0 }), "ioWriteMib")),
        field(el, "Network receive MiB/s", bindText(input(el, "number", state.form.networkReceiveMib, { min: 0 }), "networkReceiveMib")),
        field(el, "Network send MiB/s", bindText(input(el, "number", state.form.networkSendMib, { min: 0 }), "networkSendMib"))
      );
      limits.append(el("p", "creator-field-help", "Reserve child processes and transfer capacity so other work cannot starve this model. The load plan checks these against current capacity."),advancedGrid);details.append(limits);
      if (["strata","tqllm","magnitude"].includes(runtime.engine)) {
        const profile = makeButton(el, state.form.presetId === "local.strata-qwen36" ? "Use starting resource profile" : runtime.engine === "strata" ? "Use tested resource profile" : "Use minimum startup slots", "button secondary");
        const requiredMib = runtime.engine === "strata" ? 22528 : 0;
        const devices = Object.entries(state.fleet?.resources?.total_resources?.vram_bytes_by_device || {});
        const selected = (() => {try {return parseGpuReservations(state.form.gpuReservations).gpuUuids;} catch {return [];} })();
        const chosen = devices.filter(([,bytes]) => bytes >= requiredMib*MIB)
          .sort(([a,x],[b,y]) => Number(selected.includes(b))-Number(selected.includes(a)) || y-x)[0];
        profile.disabled = runtime.engine === "strata" && !chosen;
        profile.addEventListener("click", () => {
          if (runtime.engine === "strata") Object.assign(state.form,{cpuMillicores:state.form.presetId === "local.strata-qwen36" ? "5000" : "4000",ramMib:state.form.presetId === "local.strata-qwen36" ? "49152" : "28672",processSlots:"4",capacity:"1",contextTokens:"16384",gpuReservations:`${chosen[0]}=22528`});
          else state.form.processSlots = String(Math.max(2,Number(state.form.processSlots)||0));
          invalidatePlan();draw();
        });
        details.append(profile,el("p","creator-field-help",runtime.engine === "strata"
          ? state.form.presetId === "local.strata-qwen36" ? "Conservative starting profile: 16K context, one request, 5 CPU cores, 48 GiB RAM and 22 GiB VRAM. The measured Q4 load kept mapped weights beside a resident expert copy. This profile may exceed Agent Rocko's available budget; review refuses before loading. Larger files need more RAM. The expert pool follows physical cores." : chosen ? "For the tested Strata recipe: 16K context, one request, 4 CPU cores, 28 GiB RAM and 22 GiB VRAM on one card. Fills the form only; review checks current availability. Other models may need more."
            : "The tested Strata profile needs a GPU with at least 22 GiB in Agent Rocko's budget. You can still enter a different model's requirements manually."
          : "The engine needs at least two supervised process slots. This changes only that reservation; set RAM, GPU and context for your model."));
      }
      const gpu = textarea(el, state.form.gpuReservations, 4, "GPU-...=6144\nGPU-...=6144");
      bindText(gpu, "gpuReservations");
      const gpuControls = [];
      gpu.addEventListener("change", () => {
        let current;
        try { current = parseGpuReservations(state.form.gpuReservations); }
        catch { current = null; }
        error.hidden = current !== null;
        gpu.setAttribute("aria-invalid", current === null ? "true" : "false");
        if (current === null) advanced.open = true;
        for (const {device, toggle, memory} of gpuControls) {
          const amount = current?.vramBytesByDevice[device];
          toggle.checked = Boolean(amount);
          toggle.disabled = current === null;
          memory.disabled = !amount || current === null;
          if (amount) memory.value = String(amount / MIB);
        }
        const main = panel().querySelector("[data-model-main-gpu]");
        if (main) {
          const ids = current?.gpuUuids ?? [];
          const choices = [["", "First selected GPU (default)"], ...ids.map((id, index) => [id, `Selected GPU ${index + 1}: ${id}`])];
          if (state.form.mainGpuUuid && !ids.includes(state.form.mainGpuUuid)) choices.push([state.form.mainGpuUuid, `Unavailable selection: ${state.form.mainGpuUuid}`]);
          const replacement = select(el, state.form.mainGpuUuid, choices);
          main.replaceChildren(...replacement.children);
          main.value = state.form.mainGpuUuid;
        }
        // A manual-field blur must not replace the Review button before click.
      });
      gpu.disabled = runtime.gpuPolicy === "forbidden";
      const engineName = runtime.runtimeBuild === "hyperqwen" ? "HyperQwen"
        : runtime.engine === "tqllm" ? "tqLLM"
        : runtime.engine === "magnitude" ? "Magnitude"
        : runtime.engine === "strata" ? "Strata"
        : runtime.engine === "exllamav3" ? "ExLlamaV3"
        : runtime.engine === "ninfer" ? "NInfer"
        : runtime.engine === "sglang" ? "SGLang"
        : runtime.engine === "vllm" ? "vLLM"
        : "llama.cpp";
      const devices = Object.entries(state.fleet?.resources?.total_resources?.vram_bytes_by_device || {});
      const knownDevices = devices
        .map(([device, bytes]) => `${device} (${formatBytes(bytes)} total)`).join("; ");
      const gpuHelp = runtime.gpuPolicy === "forbidden"
        ? "Unavailable for this qualified CPU-only runtime. A separately qualified GPU build will appear as its own engine preset."
        : knownDevices
          ? `Observed budget devices: ${knownDevices}`
          : runtime.gpuPolicy === "optional"
            ? "No GPU identities were present in the current resource budget. Leave this blank to run on CPU, or enter a stable GPU reservation if a GPU becomes available."
            : `No GPU identities were present in the current resource budget. ${engineName} requires an explicit stable GPU reservation.`;
      let selected;
      try { selected = parseGpuReservations(state.form.gpuReservations); }
      catch { selected = null; }
      if (devices.length && runtime.gpuPolicy !== "forbidden") {
        const placement = el("div", "creator-form-grid two");
        devices.forEach(([device, bytes], index) => {
          const card = el("section", "models-detail-section");
          const name = `${state.gpuNames.get(device) || `GPU ${index + 1}`} (${formatBytes(bytes)})`;
          const amount = selected?.vramBytesByDevice[device];
          const memory = input(el, "number", amount ? amount / MIB : Math.min(4096, Math.floor(bytes / MIB)), { min: 1, max: Math.floor(bytes / MIB) });
          const update = (enabled) => {
            const current = parseGpuReservations(state.form.gpuReservations);
            const entries = current.gpuUuids.filter((id) => enabled || id !== device);
            if (enabled && !entries.includes(device)) entries.push(device);
            state.form.gpuReservations = entries.map((id) => `${id}=${id === device ? memory.value : current.vramBytesByDevice[id] / MIB}`).join("\n");
            gpu.value = state.form.gpuReservations;
            state.form.tensorSplit = "";
            if (!entries.includes(state.form.mainGpuUuid)) state.form.mainGpuUuid = "";
            invalidatePlan();
          };
          const toggle = checkboxControl(el, Boolean(amount), `Use ${name}`, (enabled) => { update(enabled); draw(); });
          toggle.querySelector("input").disabled = selected === null;
          gpuControls.push({device, toggle: toggle.querySelector("input"), memory});
          memory.disabled = !amount || selected === null;
          memory.addEventListener("change", () => {
            // Keep incomplete edits visible and invalid instead of loading the old amount.
            update(true);
            try { parseGpuReservations(state.form.gpuReservations); }
            catch { draw(); return; }
            // A blur/change precedes the next button click. Replacing that
            // button here swallows the click; update dependent text in place.
            const split = panel().querySelector("[data-model-tensor-split]");
            if (split) split.value = state.form.tensorSplit;
          });
          memory.addEventListener("input", () => invalidatePlan());
          const reserved = state.fleet?.resources?.reserved_resources?.vram_bytes_by_device?.[device] || 0;
          card.append(toggle, field(el, `${state.gpuNames.get(device) || `GPU ${index + 1}`} memory (MiB)`, memory,
            `${formatBytes(reserved)} reserved by Agent Rocko. Include weights, KV cache and working memory. 4096 MiB = 4 GiB; the initial value is not a model-size estimate.`),
            el("small", "creator-field-help", "Memory budget for this card."));
          card.title = `Agent Rocko GPU ID: ${device}`;
          placement.append(card);
        });
        details.append(el("h3", "", "GPU placement"),
          el("p", "creator-field-help", "Choose one GPU per model, or select several to split a model. Reservations share Agent Rocko's budget; they do not measure live free VRAM or impose a runtime memory cap."), placement);
      }
      if (!devices.length && runtime.gpuPolicy === "optional") {
        details.append(
          el("p", "creator-field-help", "No GPU detected in the current resource budget. CPU fallback is available automatically—leave manual GPU reservations blank to run on CPU.")
        );
      }
      const advanced = el("details", "creator-advanced");
      advanced.open = selected === null || (!devices.length && runtime.gpuPolicy === "required") || runtime.gpuPolicy === "forbidden";
      advanced.append(el("summary", "", "Manual GPU reservations (advanced)"));
      const error = el("p", "creator-field-help", "Correct the GPU reservations below. Each line needs a GPU ID and a positive whole number of MiB, for example GPU-ID=4096.");
      error.setAttribute("role", "alert");
      error.hidden = selected !== null || runtime.gpuPolicy === "forbidden";
      gpu.setAttribute("aria-invalid", error.hidden ? "false" : "true");
      advanced.append(error);
      advanced.append(field(el, "Stable GPU reservations (one GPU-ID=MiB per line)", gpu, gpuHelp));
      details.append(advanced);
      container.append(details);
    }

    function renderEngineFields(container) {
      const runtime = selectedRuntime();
      const details = el("details", "creator-advanced");
      details.open = true;
      details.append(el("summary", "", `${runtime.runtimeBuild === "hyperqwen" ? "HyperQwen" : runtime.engine === "tqllm" ? "tqLLM" : runtime.engine === "magnitude" ? "Magnitude" : runtime.engine === "strata" ? "Strata" : runtime.engine === "exllamav3" ? "ExLlamaV3" : runtime.engine === "ninfer" ? "NInfer" : runtime.engine === "sglang" ? "SGLang" : runtime.engine === "vllm" ? "vLLM" : "llama.cpp"} engine controls`));
      const grid = el("div", "creator-form-grid two");
      if (runtime.engine === "tqllm") {
        grid.append(el("p","creator-muted","Qwen GGUF on one NVIDIA RTX 30-series GPU. Context is shared across slots. Persistent prompt caching is single-slot only. Reserve at least two process slots; selecting this preset keeps your resource limits. Agent Rocko rejects native fit changes rather than silently reducing your configuration."),
          field(el,"GPU memory left free (MiB)",bindText(input(el,"number",state.form.tqReserve,{min:512,max:1048576}),"tqReserve"),"Headroom kept free by the engine, separately from Agent Rocko's GPU reservation."),
          field(el,"Prompt chunk (tokens)",bindText(input(el,"number",state.form.tqPrefill,{min:128,max:2048,step:128}),"tqPrefill"),"Prompt tokens processed at once. Use a multiple of 128; smaller chunks reduce peak memory."),
          field(el,"Matrix batch rows",bindText(input(el,"number",state.form.tqGemm,{min:256,max:8192,step:128}),"tqGemm"),"Advanced: rows per matrix batch, in multiples of 128."),
          field(el,"Cached GPU graphs",bindText(input(el,"number",state.form.tqGraph,{min:0,max:128}),"tqGraph"),"Maximum graph-cache entries; 0 disables the cache."),
          checkboxControl(el,Number(state.form.capacity)===1 && state.form.tqPromptCache,"Persistent prompt cache (one slot only)",value=>{state.form.tqPromptCache=value;invalidatePlan();}),
          field(el,"Thinking",bindSelect(select(el,state.form.tqReasoning,[["off","Off"],["on","On"]]),"tqReasoning")),
          field(el,"Reasoning token budget",bindText(input(el,"number",state.form.tqBudget,{min:0,max:32768}),"tqBudget")),
          field(el,"Engine reply ceiling",bindText(input(el,"number",state.form.tqMaxOutput,{min:1,max:32768}),"tqMaxOutput")),
          checkboxControl(el,state.form.tqDraftEnabled,"Use a downloaded DFlash2 draft and vocabulary",value=>{state.form.tqDraftEnabled=value;invalidatePlan();draw();}));
        if (state.form.tqDraftEnabled) {
          const recipe=el("button","creator-button","Use tested Qwen draft identities");
          recipe.type="button";recipe.addEventListener("click",()=>{
            Object.assign(state.form,{tqDraftRepository:"YTan2000/Qwen3.8-27B-TQ",tqDraftRevision:"4a74bae323adaab36d40d4b8e49b5a1b02a6faf6",tqDraftFilename:"drafters/Qwen3.8-27B-DFlash2-TQ3.gguf",tqDraftSha256:"7f12a657b8c039f6748eb665c650fd0de47284cd8975847fa4e6757cf77a07bd",
              tqVocabularyRepository:"YTan2000/Qwen3.8-27B-TQ",tqVocabularyRevision:"4a74bae323adaab36d40d4b8e49b5a1b02a6faf6",tqVocabularyFilename:"mtp-vocab/atx_65536.txt",tqVocabularySha256:"8405ff0f8970da24b72d68c9e61fa4309fdcf3719ecc1d7626f0ae8bd2a8e326"});invalidatePlan();draw();});
          grid.append(recipe,el("p","creator-muted","These identities apply to the tested Qwen3.8-27B pair. Files must already be downloaded through Model Library; loading never downloads them."));
          for (const [prefix,label] of [["tqDraft","Draft"],["tqVocabulary","Vocabulary"]]) for (const [suffix,title] of [["Repository","repository"],["Revision","exact commit"],["Filename","filename"],["Sha256","SHA-256"]]) {
            grid.append(field(el,`${label} ${title}`,bindText(input(el,"text",state.form[prefix+suffix]),prefix+suffix)));
          }
        }
      } else if (runtime.engine === "magnitude") {
        grid.append(el("p","creator-muted","Released native engine, without its desktop or background updater. Select one verified GGUF Hub file, one GPU, at least two process slots and up to two concurrent requests. The model ID is assigned from that file. Agent Rocko checks the actual load plan against your VRAM reservation before admission. Initial inventory may read the whole file."),
          field(el,"Model load deadline (seconds)",bindText(input(el,"number",state.form.magnitudeTimeout,{min:30,max:1800}),"magnitudeTimeout")));
      } else if (state.form.presetId === "local.strata-qwen36") {
        grid.append(el("p","creator-muted","Single-file hybrid CPU/GPU model using the installed Strata engine. Upstream's whole-PC guideline is distinct from this initial conservative reservation: twice the file size plus 4 GiB for mapped weights, resident experts and working memory. Linux's reclaimable file pages may still consume Windows memory under WSL. Initial hardware support: Linux AVX2, NVIDIA RTX 30 series, driver 580+. One request per instance until concurrency is qualified. Start with MTP off; enabling it uses the draft inside the same GGUF."),
          field(el,"GPU free reserve MiB",bindText(input(el,"number",state.form.strataReserve,{min:512,max:131072}),"strataReserve")),
          field(el,"Prefill tokens (0 = auto)",bindText(input(el,"number",state.form.strataPrefill,{min:0,max:4096,step:128}),"strataPrefill")),
          field(el,"Embedded MTP tokens",bindSelect(select(el,state.form.strataSpeculation,[0,1,2,3,4].map(n=>[String(n),n ? String(n) : "Off"])) ,"strataSpeculation")),
          field(el,"Reasoning effort",bindSelect(select(el,state.form.strataEffort,[["none","Off"],["low","Low"],["medium","Medium"],["high","High"]]),"strataEffort")),
          field(el,"Reasoning token budget",bindText(input(el,"number",state.form.strataBudget,{min:0,max:32768}),"strataBudget")));
      } else if (runtime.engine === "strata") {
        grid.append(el("p","creator-muted","Linux x86_64 AVX2, NVIDIA sm86 (RTX 30 series), driver 580+. One sequence; int8 KV, quality-preserving route tail. The tested profile is 16K context, 28 GiB RAM, 22 GiB VRAM, 4 logical CPUs and at least 4 process slots. Higher context and other models need qualification. Preparation needs 7 GiB free on the model volume and reuses verified derived files. Selecting this engine preserves your limits."),
          field(el,"GPU free reserve MiB",bindText(input(el,"number",state.form.strataReserve,{min:512,max:131072}),"strataReserve")),
          field(el,"Prefill tokens (0 = auto)",bindText(input(el,"number",state.form.strataPrefill,{min:0,max:8192,step:128}),"strataPrefill")),
          field(el,"Table reading",bindSelect(select(el,state.form.strataPleIo ?? "direct",[["direct","Direct reads"],["mmap","System cache (try for slow storage)"]]),"strataPleIo")),
          field(el,"MTP speculation tokens",bindSelect(select(el,state.form.strataSpeculation,[0,1,2,3,4].map(n=>[String(n),String(n)])),"strataSpeculation",{redraw:true})),
          field(el,"Strata reasoning effort",bindSelect(select(el,state.form.strataEffort,[["none","Off"],["low","Low"],["medium","Medium"],["high","High"]]),"strataEffort")),
          field(el,"Reasoning token budget",bindText(input(el,"number",state.form.strataBudget,{min:0,max:32768}),"strataBudget")));
      } else if (runtime.engine === "exllamav3") {
        grid.append(
          el("p", "creator-muted", "ExL3 weights only, with Q8 cache on one GPU. The passing trial configured two 16K slots and exercised about 6K prompt tokens per request; reserve memory for weights, cache and working space. First load can take several minutes."),
          field(el, "Chunk size", bindText(input(el, "number", state.form.exlChunk, {min:128,max:8192,step:128}), "exlChunk")),
          field(el, "GPU free reserve MiB", bindText(input(el, "number", state.form.exlGpuReserve, {min:256,max:32768}), "exlGpuReserve"), "Memory left free by the engine; this is separate from Agent Rocko's allocation reservation.")
        );
      } else if (runtime.engine === "ninfer") {
        grid.append(
          el("p", "creator-muted", "Qualified Qwen3.8-27B RTX 3090 NInfer file only, with int8 cache and greedy output. At most two 16K slots, prefill up to 256, and at least 20 GiB reserved VRAM plus 8 GiB working RAM and host cache. The trial exercised about 6K prompt tokens per request. With 256 MiB host cache, reserve at least 8448 MiB RAM. Adjust context and reservations before review; selecting this preset preserves your entered limits. Deeper compressed-cache settings are not qualified."),
          field(el, "Prefill chunk", bindText(input(el, "number", state.form.ninferChunk, {min:128,max:256,step:128}), "ninferChunk")),
          field(el, "Host KV MiB", bindText(input(el, "number", state.form.ninferHostKv, {min:64,max:4096}), "ninferHostKv"))
        );
      } else if (runtime.runtimeBuild === "hyperqwen") {
        grid.append(
          el("p", "creator-muted", "HyperQwen uses its tested eager/BF16 cache profile with one GPU and native Qwen parsers. Loading prepares a private derived copy of compatible Qwen W4A16 weights; allow extra disk and RAM. Source downloads stay unchanged. Graph and FP8 modes are not qualified."),
          field(el, "GPU memory utilization (basis points)", bindText(input(el, "number", state.form.gpuUtilizationBasisPoints, {min:1,max:9500}), "gpuUtilizationBasisPoints"), "9000 = 90% of the whole GPU. The load plan checks this against your reservation.")
        );
      } else if (runtime.engine === "sglang") {
        grid.append(
          field(el, "Weight precision", bindSelect(select(el, state.form.sglangDtype, VLLM_DTYPES.map(value => [value, enginePrecisionLabel(value)])), "sglangDtype")),
          field(el, "Weight quantization", bindSelect(select(el, state.form.sglangQuantization, SGLANG_QUANTIZATIONS.map(value => [value, engineQuantizationLabel(value)])), "sglangQuantization")),
          field(el, "Cache precision", bindSelect(select(el, state.form.sglangKvDtype, SGLANG_KV_DTYPES.map(value => [value, enginePrecisionLabel(value)])), "sglangKvDtype"), "Cache formats need compatible GPU kernels and model attention. A listed format may not work on every model or GPU."),
          ...[["Tool parser", "sglangToolParser"], ["Reasoning parser", "sglangReasoningParser"], ["Attention backend", "sglangAttentionBackend"], ["Linear attention backend", "sglangLinearAttentionBackend"]].map(([label, key]) => field(el, label, bindText(input(el, "text", state.form[key], { placeholder: "Engine default" }), key))),
          field(el, "Chunked prefill size", bindText(input(el, "number", state.form.sglangChunkedPrefill, { min:128, max:131072, step:128 }), "sglangChunkedPrefill"), "Prompt chunk size; smaller chunks reduce temporary memory. Must be a multiple of 128."),
          field(el, "SGLang watchdog seconds", bindText(input(el, "number", state.form.sglangWatchdogSeconds, { min:30, max:1800, placeholder:"Engine default" }), "sglangWatchdogSeconds"), "Optional scheduler and warmup time limit. The first load may take several minutes to compile GPU code. Cancellation and resource limits still apply. Leave blank for the engine default."),
          field(el, "Shared token pool limit", bindText(input(el, "number", state.form.sglangMaxTotalTokens, { min:512, max:134217728, placeholder:"Automatic" }), "sglangMaxTotalTokens"), "Optional total token pool cap across requests. It does not multiply the memory available or guarantee that every slot can fill its context."),
          field(el, "GPU utilization basis points", bindText(input(el, "number", state.form.sglangGpuUtilization, { min:1, max:9500 }), "sglangGpuUtilization"), "8000 means 80% of each whole GPU. The load review refuses values exceeding your VRAM reservations."),
          checkboxControl(el, state.form.prefixCaching, "Reuse cached prefixes", value => {state.form.prefixCaching=value; invalidatePlan();}),
          checkboxControl(el, state.form.enforceEager, "Disable CUDA graphs", value => {state.form.enforceEager=value; invalidatePlan();})
        );
      } else if (runtime.engine === "vllm") {
        grid.append(
          field(el, "Weight precision", bindSelect(select(el, state.form.vllmDtype, VLLM_DTYPES.map((value) => [value, enginePrecisionLabel(value)])), "vllmDtype")),
          field(el, "Weight quantization", bindSelect(select(el, state.form.vllmQuantization, VLLM_QUANTIZATIONS.map((value) => [value, engineQuantizationLabel(value)])), "vllmQuantization")),
          field(el, "Cache precision", bindSelect(select(el, state.form.vllmKvDtype, VLLM_KV_DTYPES.map((value) => [value, enginePrecisionLabel(value)])), "vllmKvDtype"), "TurboQuant is experimental: Agent Rocko has not qualified its tool-answer quality or its combination with prefix caching. Hybrid/recurrent models are not qualified for this path. FP8 and NVFP4 need compatible GPU kernels and model attention; NVFP4 is not supported on Ampere GPUs. Use auto or float16 for the proven path. Cache compression does not quantize model weights."),
          field(el, "Tool parser", bindText(input(el, "text", state.form.vllmToolParser, { placeholder: "Optional safe parser name" }), "vllmToolParser")),
          field(el, "Reasoning parser", bindText(input(el, "text", state.form.vllmReasoningParser, { placeholder: "For example, qwen3" }), "vllmReasoningParser"), "Use a parser supported by the selected engine and model to separate reasoning from the final answer. Blank preserves the engine default."),
          ...[["Images per prompt", "vllmImageLimit"], ["Audio inputs per prompt", "vllmAudioLimit"], ["Videos per prompt", "vllmVideoLimit"]].map(([label, key]) =>
            field(el, label, bindText(input(el, "number", state.form[key], { min: 0, max: 64, placeholder: "Engine default" }), key), "Blank: engine default. 0: disabled. Lower limits reduce memory; model support required.")),
          field(el, "Media processor options", bindText(textarea(el, state.form.vllmMmProcessor, 3, '{"max_pixels":200704}'), "vllmMmProcessor"), 'Optional model-specific JSON, up to 8 KiB. Examples: {"max_pixels":200704} for Qwen vision or {"num_crops":4} for Phi vision. Leave blank for the model default. Unsupported model fields are rejected by vLLM.'),
          field(el, "GPU memory utilization (basis points)", bindText(input(el, "number", state.form.gpuUtilizationBasisPoints, { min: 1, max: 9500 }), "gpuUtilizationBasisPoints"), "9000 = 90% of each whole GPU. The load plan refuses if that allocation exceeds its VRAM reservation. Lower utilization or increase the reservation; leave room for other workloads."),
          checkboxControl(el, state.form.enforceEager, "Enforce eager execution", (value) => { state.form.enforceEager = value; invalidatePlan(); }),
          checkboxControl(el, state.form.prefixCaching, "Enable prefix caching", (value) => { state.form.prefixCaching = value; invalidatePlan(); }),
          checkboxControl(el, state.form.trustRemoteCode, "Trust reviewed remote code", (value) => { state.form.trustRemoteCode = value; invalidatePlan(); draw(); })
        );
        grid.append(checkboxControl(el, state.form.dflashEnabled, "Enable experimental DFlash", (value) => {
          state.form.dflashEnabled = value; invalidatePlan(); draw();
        }));
        if (state.form.dflashEnabled) {
          grid.append(
            field(el, "Draft repository ID", bindText(input(el, "text", state.form.draftRepositoryId, { placeholder: "owner/compatible-draft" }), "draftRepositoryId"), "Download a compatible native DFlash draft through Model Library first. Agent Rocko uses existing local files only; this does not enable remote code."),
            field(el, "Selected commit", bindText(input(el, "text", state.form.draftRevision, { placeholder: "40-character commit SHA" }), "draftRevision")),
            field(el, "DFlash tokens", bindText(input(el, "number", state.form.dflashTokens, { min: 1, max: 16 }), "dflashTokens"), "Uses the native V2 runner. Reserve RAM and VRAM for target, draft and working memory. More speculative tokens do not guarantee higher throughput."),
            ...(linuxHost() ? [] : [
              checkboxControl(el, state.form.wslPinMemory, "Allow WSL pinned memory for DFlash", (value) => { state.form.wslPinMemory = value; invalidatePlan(); }),
              el("p", "creator-muted", "On WSL, DFlash requires this explicit pinned-memory opt-in and compatible CUDA/UVA support. Pinned memory uses host RAM. The load plan verifies both snapshots and their combined size; it cannot prove arbitrary pairs compatible.")
            ])
          );
        }
        if (state.form.trustRemoteCode) {
          grid.append(field(el, "Remote-code review SHA-256", bindText(input(el, "text", state.form.trustReviewSha, { placeholder: "64 lowercase hex characters" }), "trustReviewSha"), "Required proof of one exact review; this is not a repository revision."));
        }
      } else {
        const gpuLayers = input(el, "text", state.form.gpuLayers, { placeholder: "0 or all" });
        const tensorSplit = input(el, "text", state.form.tensorSplit, { placeholder: "50,50" });
        tensorSplit.dataset.modelTensorSplit = "1";
        if (runtime.gpuPolicy === "forbidden") {
          gpuLayers.disabled = true;
          tensorSplit.disabled = true;
        }
        const buun = runtime.runtimeBuild === "buun";
        const cacheTypes = llamaCacheTypes(runtime.runtimeBuild);
        const offloadMode = state.form.gpuLayers === "all" ? "all" : state.form.gpuLayers === "0" ? "0" : "custom";
        const offload = select(el, offloadMode, [["0", "CPU only"], ["all", "All layers on GPU"], ["custom", "Choose layer count"]]);
        offload.addEventListener("change", () => {
          state.form.gpuLayers = offload.value === "custom" ? "1" : offload.value;
          invalidatePlan(); draw();
        });
        grid.append(
          field(el, "Cache precision", bindSelect(select(el, state.form.llamaKvDtype, cacheTypes.map((value) => [value, BUUN_KV_LABELS[value] || value || (buun ? "F16 (default)" : "Engine default")])), "llamaKvDtype", { redraw: true }), "Sets both keys and values unless Value cache is overridden. Lower precision saves memory. Qualified Buun TurboQuant 4 supports two GPUs in Layer mode; other TurboQuant, TCQ and VBR paths require one GPU."),
          field(el, "Value cache", bindSelect(select(el, state.form.llamaKvDtypeV, cacheTypes.map((value) => [value, BUUN_KV_LABELS[value] || value || "Same as keys"])), "llamaKvDtypeV", { redraw: true })),
          field(el, "Threads", bindText(input(el, "number", state.form.llamaThreads, { min: 1, max: 4096, placeholder: "Auto" }), "llamaThreads"), "Leave blank to follow the reviewed CPU reservation for both generation and prefill; an explicit value is kept."),
          field(el, "Batch size", bindSelect(select(el, state.form.llamaBatchSize, LLAMA_BATCH_SIZES.map((value) => [value, value])), "llamaBatchSize"), runtime.gpuPolicy === "forbidden" || state.form.gpuLayers === "0"
            ? "CPU recommended: 256. Your selected value is kept. Smaller batches provide more frequent progress and cancellation checks; large batches can delay stopping."
            : "Prompt-evaluation batch size. Larger batches can improve throughput; smaller values reduce peak memory."),
          field(el, "Physical batch size", bindText(input(el, "number", state.form.llamaUbatchSize, { min: 1, max: Number(state.form.llamaBatchSize), placeholder: "Engine default (512)" }), "llamaUbatchSize"), "Prompt chunks evaluated together. Must not exceed Batch size; smaller chunks reduce peak compute memory."),
          field(el, "Flash Attention", bindSelect(select(el, state.form.flashAttention, [["auto", "Auto"], ["on", "On"], ["off", "Off"]]), "flashAttention"), "Auto follows the engine for F16 and enables attention for quantized cache. Quantized cache cannot use Off."),
          checkboxControl(el, state.form.mmap, "Memory map model", value => { state.form.mmap = value; invalidatePlan(); }),
          checkboxControl(el, state.form.mlock, "Lock model pages in RAM", value => { state.form.mlock = value; invalidatePlan(); }),
          el("p", "creator-field-help", "Memory mapping is enabled by default for faster loading. Disabling it, or locking model pages, requires reserving RAM above the full model size plus working memory. Locking also requires sufficient inherited OS allowance; Agent Rocko does not raise limits."),
          runtime.gpuPolicy === "forbidden"
            ? field(el, "GPU layers", bindText(gpuLayers, "gpuLayers"), "Fixed at 0 by the qualified stock CPU runtime.")
            : field(el, "GPU offload", offload, "Choose CPU, all GPU layers, or a specific count. Reserve GPU memory in Resources and GPU placement."),
          checkboxControl(el, state.form.toolTemplate, "Enable tool template", (value) => { state.form.toolTemplate = value; if (!value) { state.form.reasoning = "auto"; state.form.reasoningBudget = ""; state.form.reasoningEffort = ""; } invalidatePlan(); draw(); })
        );
        if (runtime.gpuPolicy !== "forbidden" && offloadMode === "custom") {
          grid.append(field(el, "GPU layers", bindText(gpuLayers, "gpuLayers"), "Number of model layers to place on the selected GPU(s); remaining layers use CPU memory."));
        }
        if (runtime.gpuPolicy !== "forbidden") {
          const splitMode = select(el, state.form.splitMode, [["layer", "Layer (default)"], ["row", "Row"], ["none", "None (one GPU)"]]);
          splitMode.addEventListener("change", () => {
            state.form.splitMode = splitMode.value;
            if (splitMode.value === "layer") state.form.mainGpuUuid = "";
            invalidatePlan(); draw();
          });
          grid.append(field(el, "GPU split mode", splitMode, "Layer spreads layers and KV cache. Row spreads weights and places KV/intermediate buffers on Main GPU. None requires one selected GPU. Experimental tensor mode is unavailable."));
          if (state.form.splitMode !== "layer") {
            let ids = [];
            try { ids = parseGpuReservations(state.form.gpuReservations).gpuUuids; } catch { /* Keep invalid placement visible for review. */ }
            const choices = [["", "First selected GPU (default)"], ...ids.map((id, index) => [id, `Selected GPU ${index + 1}: ${id}`])];
            if (state.form.mainGpuUuid && !ids.includes(state.form.mainGpuUuid)) choices.push([state.form.mainGpuUuid, `Unavailable selection: ${state.form.mainGpuUuid}`]);
            const main = bindSelect(select(el, state.form.mainGpuUuid, choices), "mainGpuUuid");
            main.dataset.modelMainGpu = "";
            grid.append(field(el, "Main GPU", main, "Uses the selected stable GPU identity, even when host GPU numbers change. Reserve enough VRAM for this device's KV cache and intermediate buffers."));
          }
        }
        if (NATIVE_OPTION_BUILDS.includes(runtime.runtimeBuild)) grid.append(el("p", "hint", "Optional pinned runtime. Current workload evidence is limited to one RTX 3090; model, cache and concurrency results are shown in the preset description. Other hardware is not qualified by these trials."));
        if ([state.form.llamaKvDtype, state.form.llamaKvDtypeV].some(value => ["sjkvarn4", "kvarn4", "kvarn5"].includes(value))) {
          grid.append(field(el, "Exact KV tail (tokens)", bindText(input(el, "number", state.form.kvTailTokens, { min:128, max:131072, step:128 }), "kvTailTokens"), "Recent tokens retained before compression. The tested value is 1024; it must fit inside each slot. llamAmpere uses the same fixed tail and maximum, without automatic growth."));
        }
        if (state.form.presetId === "local.llama-cpp-stock-next") grid.append(field(el, "Speculative decoding", bindSelect(select(el, state.form.speculation, [["none", "Off"], ["mtp", "MTP (model must contain an MTP head)"], ["prompt_lookup", "Prompt lookup"]]), "speculation"), "MTP uses up to 3 draft tokens and extra VRAM. Prompt lookup uses 8-token matches and up to 32 drafts. Both passed bounded trials; speed depends on the task. DFlash's mixed-result profile is not included."));
        if (runtime.runtimeBuild === "expert-cache") grid.append(field(el, "GPU expert cache slots per layer", bindText(input(el, "number", state.form.expertCacheSlots, { min:1, max:256, step:1 }), "expertCacheSlots"), "Slots, not GiB. The tested value is 8, with 4 inserts per step. Experts remain in host RAM; reserve more than the full model size plus working memory. This unmerged proposal saves VRAM but was slow on a two-core allowance."));
        if (runtime.runtimeBuild === "rotor") grid.append(el("p", "hint", "Rotor's TurboQuant, planar and iso caches are experimental and model-dependent. A successful load does not establish answer quality; validate your model before using it for agents."));
        if (buun && [state.form.llamaKvDtype, state.form.llamaKvDtypeV].includes("vbr")) {
          grid.append(
            field(el, "VBR codec", bindSelect(select(el, state.form.vbrCodec, [["", "Engine default"], ["auto", "Auto"], ["turbo", "Turbo"], ["classic", "Classic (supported models only)"]]), "vbrCodec", { redraw: true }), "The selected runtime and model must support the codec. Classic uses the Q8/Q4 ladder; Turbo uses TurboQuant/TCQ tiers."),
            field(el, "VBR entry tier", bindSelect(select(el, state.form.vbrEntry, [["", "F16 (default)"], ...["f16", "turbo8", "turbo4", "turbo3_tcq", "turbo2_tcq", "turbo1_tcq", "q8_0", "q4_0"].map(value => [value, value])]), "vbrEntry"), "Lower entry precision can save bandwidth at a quality cost. Q8/Q4 require Classic; validate quality on the intended workload."),
            field(el, "VBR memory (MiB)", bindText(input(el, "number", state.form.vbrVramMib, { min: 64, max: 1_048_576, step: 1 }), "vbrVramMib"), "KV cache budget on the selected GPU. 1024 MiB = 1 GiB. The GPU reservation must also cover model weights and compute; this is not a cap on total GPU use."),
            field(el, "VBR quality floor", bindText(input(el, "number", state.form.vbrFloor, { min: 1.25, max: 16, step: "any" }), "vbrFloor"), "Minimum aggregate bits per value: 4.125 is the Turbo 4 floor; 1.25 is the lowest tier. Higher values preserve more detail and use more memory."),
            field(el, "VBR reclaim threshold", bindText(input(el, "number", state.form.vbrReclaimFloor, { min: 0, max: 16, step: "any" }), "vbrReclaimFloor"), "Bits per value below which idle slots are reclaimed. 8.125 is the runtime default; 0 disables reclaim; 16 reclaims before reducing precision."),
            field(el, "VBR prefix reuse threshold", bindText(input(el, "number", state.form.vbrResetFraction, { min: 0, max: 1, step: "any" }), "vbrResetFraction"), "When a degraded cache would reuse less than this fraction of the next prompt, reset and rebuild it at full precision. 0.25 means 25%; 0 disables reset. Context shifting is disabled for VBR.")
          );
        }
        if (state.form.toolTemplate) {
          grid.append(
            field(el, "Reasoning mode", bindSelect(select(el, state.form.reasoning, [["auto", "Auto"], ["off", "Off"], ["on", "On"]]), "reasoning", { redraw: true })),
            field(el, "Reasoning budget", bindText(input(el, "number", state.form.reasoningBudget, { min: -1, max: 2_097_152, placeholder: "Optional" }), "reasoningBudget"), "Hard thinking-token cap, separate from native effort: -1 is unrestricted, 0 ends thinking immediately. The overall reply limit still applies.")
          );
        }
        if (state.form.toolTemplate && state.form.reasoning !== "off" && state.form.presetId === "local.llama-cpp-stock-next") {
          grid.append(field(el, "Native reasoning effort", bindSelect(select(el, state.form.reasoningEffort, [["", "Model default"], ["minimal", "Minimal"], ["low", "Low"], ["medium", "Medium"], ["high", "High"], ["xhigh", "Extra high"], ["max", "Maximum"]]), "reasoningEffort"), "Template-defined level, not a token cap. Choose a level supported by your model; unsupported levels can fail. Model default preserves its behavior. Lower effort may require more retries."));
        }
        if (state.form.toolTemplate && state.form.reasoning !== "off" && state.form.presetId !== "local.llama-cpp-stock-next") grid.append(el("p","creator-field-help","Native reasoning levels are currently qualified only on the stock-next build. Reasoning mode and token budget remain available here."));
        grid.append(field(el, "Tensor split", bindText(tensorSplit, "tensorSplit"), runtime.gpuPolicy === "forbidden" ? "Unavailable for the qualified stock CPU runtime." : "Multi-GPU only; one positive integer per selected stable GPU."));
        if (runtime.gpuPolicy !== "forbidden") {
          let selected;
          try { selected = parseGpuReservations(state.form.gpuReservations); } catch { selected = null; }
          if (selected?.gpuUuids.length > 1) {
            const actions = el("div", "creator-actions");
            for (const [label, weighted] of [["Split evenly", false], ["Split by reserved memory", true]]) {
              const button = makeButton(el, label, "button");
              button.addEventListener("click", () => {
                state.form.tensorSplit = selected.gpuUuids.map((id) => weighted ? selected.vramBytesByDevice[id] / MIB : 1).join(",");
                invalidatePlan(); draw();
              });
              actions.append(button);
            }
            grid.append(actions, el("p", "creator-field-help", `GPU split order: ${selected.gpuUuids.join(", ")}. Weights are relative shares, not VRAM limits. Use standard cache types such as F16 or Q8_0, or qualified Buun TurboQuant 4 on exactly two GPUs in Layer mode. Other TurboQuant, TCQ and VBR paths require one GPU.`));
          }
        }
      }
      details.append(grid);
      const gap = el("p", "models-runtime-readonly-note", runtime.engine === "sglang"
        ? "Only the supported SGLang settings shown here can be used. Remote code, raw flags and arbitrary paths are unavailable."
        : runtime.engine === "vllm"
        ? "Only the supported vLLM settings shown here can be used. Raw command flags and unknown load settings are unavailable."
        : ["strata", "exllamav3", "ninfer", "tqllm", "magnitude"].includes(runtime.engine)
        ? "Only the supported settings shown here can be used. The model format and memory reservation are checked before loading. Raw flags are unavailable."
        : "Only the supported llama.cpp settings shown here can be used. Raw flags and file paths are unavailable.");
      details.append(gap);
      container.append(details);
    }

    function renderPlan(container) {
      const section = el("section", "models-preflight");
      section.append(el("span", "panel-kicker", "LOAD REVIEW"), el("h3", "", "Choose the runtime, model and effects before loading."));
      const review = makeButton(el, state.actionStatus === "planning" ? "Verifying runtime and model..." : "Review load", "button primary");
      review.disabled = state.actionStatus !== "idle" || state.readStatus !== "ready" || state.outcomeUnknown;
      review.setAttribute("aria-busy", String(state.actionStatus === "planning"));
      review.addEventListener("click", reviewPlan);
      section.append(review);
      const status = el("p", "models-preflight-status", state.actionStatus === "planning"
        ? "Checking the installed runtime and local model. The first check reads the full model and may take several minutes; the model has not started."
        : state.plan === null
        ? "Review first. Nothing is downloaded, reserved or started until you confirm."
        : `Plan ${state.plan.plan_id} is review-ready and executed no effects.`);
      status.dataset.modelLoadPlanState = "1";
      status.setAttribute("role", "status");
      status.setAttribute("aria-live", "polite");
      section.append(status);
      if (state.formError) section.append(el("p", "inline-error", state.formError));
      if (state.plan !== null) {
        const runtime = state.plan.runtime;
        const model = state.plan.model;
        section.append(
          stateList(el, [
            ["Runtime", `${runtime.engine} / ${runtime.runtime_build}`],
            ["Runtime version", runtime.version_ref],
            ["Model size", formatBytes(model.size_bytes)],
            ...(model.companion ? [
              [state.plan.configuration.engine === "tqllm" ? "Vocabulary" : "Second shard", model.companion.binding.filename],
              [state.plan.configuration.engine === "tqllm" ? "Vocabulary size" : "Second shard size", formatBytes(model.companion.size_bytes)],
              ...(!model.draft ? [["Combined model files", formatBytes(model.total_size_bytes)]] : [])
            ] : []),
            ...(model.draft ? [
              [state.plan.configuration.engine === "tqllm" ? "DFlash2 draft" : model.companion ? "MTP draft" : "Draft snapshot", `${model.draft.binding.repository_id}@${model.draft.binding.revision}`],
              ["Draft size", formatBytes(model.draft.size_bytes)],
              ["Combined model files", formatBytes(model.total_size_bytes)],
              ["Speculation", state.plan.configuration.engine === "tqllm" ? "DFlash2 / native default" : model.companion ? `MTP / ${state.plan.configuration.engine_options.speculation_tokens} tokens` : `DFlash / ${state.plan.configuration.engine_options.dflash_tokens} tokens / V2 runner`],
              ...(linuxHost() ? [] : [["WSL pinned memory", state.plan.configuration.engine_options.wsl_pin_memory ? "Requested" : "Not requested"]])
            ] : []),
            ...(model.projector ? [["Projector size", formatBytes(model.projector.size_bytes)], ["Vision check", "Required after runtime load"]] : []),
            ["Private listener", `${state.plan.loopback_endpoint.host}:${state.plan.loopback_endpoint.port}`],
            ["Automatic download", state.plan.automatic_download ? "Unsafe plan rejected" : "No"],
            ["Automatic install", state.plan.automatic_install ? "Unsafe plan rejected" : "No"],
            ["Shell command", state.plan.shell ? "Unsafe plan rejected" : "No"],
            ["Plan digest", state.plan.plan_sha256]
          ])
        );
        if (state.plan.resource_advice) {
          const advice = state.plan.resource_advice;
          const details = el("details", "models-resource-advice");
          details.append(el("summary", "", "Memory and concurrency planning"));
          details.append(el("p", "", `${advice.sequence_capacity} concurrent sequences; planned budget ${advice.request_context_tokens.toLocaleString()} tokens per request, subject to runtime readback. CPU thread setting ${advice.cpu_thread_budget}. Peak memory is not established by file size.`));
          for (const note of advice.notes) details.append(el("p", "", note));
          section.append(details);
        }
        for (const warning of state.plan.qualification_warnings || []) {
          section.append(el("p", "operations-inline-warning", warning));
        }
        const effects = el("ul", "models-token-list");
        state.plan.effects.forEach((effect) => effects.append(el("li", "", humanize(effect))));
        section.append(el("h3", "", "Confirmed effect sequence"), effects);
        const consent = checkboxControl(el, state.confirmed, "I reviewed this exact plan and want to load the model route", (value) => {
          state.confirmed = value;
          const effect = panel().querySelector("[data-model-load-effect]");
          if (effect) effect.disabled = !value || state.actionStatus !== "idle" || state.readStatus !== "ready" || state.outcomeUnknown;
        });
        consent.querySelector("input").dataset.modelLoadConfirm = "1";
        const load = makeButton(el, state.actionStatus === "loading" ? "Loading reviewed route..." : "Load reviewed route", "button primary");
        load.dataset.modelLoadEffect = "1";
        load.disabled = !state.confirmed || state.actionStatus !== "idle" || state.readStatus !== "ready" || state.outcomeUnknown;
        load.setAttribute("aria-busy", String(state.actionStatus === "loading"));
        load.addEventListener("click", loadReviewed);
        const actions = el("div", "creator-actions");
        actions.append(consent, load);
        section.append(actions);
      }
      if (state.receipt !== null) section.append(jsonPanel(el, "LOAD RECEIPT", state.receipt));
      if (state.outcomeUnknown) section.append(el("p", "operations-inline-warning", "The load result is not confirmed. Refresh load status before reviewing or submitting another load."));
      container.append(section);
    }

    function draw() {
      const root = el("section", "creator-workspace-stack models-install-stack");
      const runtime = selectedRuntime();
      const chosenPreset = state.presets?.presets?.find((preset) => preset.preset_id === state.form.presetId) || null;
      root.append(header(
        el,
        "Load local models",
        "Choose a model on this computer, review its memory and GPU placement, then load it.",
        [
          { label: state.readStatus, tone: toneFor(state.readStatus) },
          { label: runtime.runtimeBuild === "hyperqwen" ? "HyperQwen" : runtime.engine === "tqllm" ? "tqLLM" : runtime.engine === "magnitude" ? "Magnitude" : runtime.engine === "strata" ? "Strata" : runtime.engine === "exllamav3" ? "ExLlamaV3" : runtime.engine === "ninfer" ? "NInfer" : runtime.engine === "sglang" ? "SGLang" : runtime.engine === "vllm" ? "vLLM" : "llama.cpp", tone: "info" },
          { label: chosenPreset ? humanize(chosenPreset.qualification_state) : "Awaiting catalog", tone: toneFor(chosenPreset?.qualification_state) }
        ]
      ));
      const accountHelp = el("section", "panel models-runtime-boundary");
      accountHelp.append(el("p", "", "Using Codex, Grok, Claude, Antigravity or a hosted API? Choose your chat model in Connect AI. This page loads local model files into memory."));
      const connect = makeButton(el, "Connect an account or API", "button secondary");
      connect.addEventListener("click", () => context.navigate("models", "connect"));
      accountHelp.append(connect); root.append(accountHelp);
      const boundary = el("section", "panel models-runtime-boundary");
      const heading = el("div", "models-summary-heading");
      const copy = el("div");
      copy.append(el("span", "panel-kicker", "MODEL LOADING"), el("h2", "", "Review before loading"), el("p", "", "Review checks the model and available resources. Nothing downloads or starts until you confirm the load."));
      const refresh = makeButton(el, state.readStatus === "loading" ? "Reading..." : "Refresh load status", "button secondary");
      refresh.disabled = state.readStatus === "loading" || state.actionStatus !== "idle";
      refresh.addEventListener("click", reload);
      heading.append(copy, refresh);
      boundary.append(heading);
      if (state.stale) boundary.append(el("p", "operations-inline-warning", "The load status may have changed while this page was hidden."));
      root.append(boundary);
      if (state.error !== null && state.presets === null) {
        root.append(errorPanel(el, state.error, reload));
        panel().replaceChildren(root);
        return;
      }
      if (state.presets === null || state.fleet === null) {
        const loading = emptyPanel(el, "Reading load authorities", "Waiting for one preset catalog and one no-effect fleet/resource snapshot.");
        loading.setAttribute("aria-busy", "true");
        root.append(loading);
        panel().replaceChildren(root);
        return;
      }
      if (state.error !== null) root.append(el("p", "operations-inline-warning", safeError(state.error, "Placement refresh failed; retained validated truth remains visible.")));
      renderSavedSetups(root);
      const layout = el("section", "creator-editor-layout");
      const formPanel = el("article", "panel creator-form-panel");
      formPanel.append(el("span", "panel-kicker", "LOAD SETTINGS"), el("h2", "", "Choose a model, its role and resources"));
      renderCoreFields(formPanel);
      renderRoles(formPanel);
      renderResourceFields(formPanel);
      renderEngineFields(formPanel);
      setControlsDisabled(formPanel, state.readStatus !== "ready" || state.actionStatus !== "idle" || state.outcomeUnknown);
      const inspector = el("aside", "panel creator-inspector");
      const engineNotes=el("details","models-runtime-details");
      engineNotes.append(el("summary","","Engine technical notes"),el("p","",chosenPreset?.description || "The selected engine is not in the current catalog."));
      inspector.append(
        el("span", "panel-kicker", "AVAILABLE RESOURCES"),
        el("h2", "", chosenPreset?.display_name || state.form.presetId),
        engineNotes,
        stateList(el, [
          ["Engine checks", humanize(chosenPreset?.qualification_state)],
          ["Installation", humanize(chosenPreset?.installation_state)],
          ["Model binding", chosenPreset?.model_binding ? humanize(chosenPreset.model_binding) : "Unavailable"],
          ["Current routes", state.fleet.configured_model_route_count],
          ["Resource manager", state.fleet.resources.authority_available ? "Available" : "Unavailable"],
          ["Private endpoint in UI", "No"]
        ])
      );
      if (chosenPreset?.qualification_blockers?.length) {
        const blockers = el("ul", "models-token-list");
        chosenPreset.qualification_blockers.forEach((item) => blockers.append(el("li", "", humanize(item))));
        inspector.append(el("h3", "", "Qualification blockers"), blockers);
      }
      layout.append(formPanel, inspector);
      root.append(layout);
      renderPlan(root);
      panel().replaceChildren(root);
    }

    function reload() {
      if (!lifecycle.active || state.readStatus === "loading" || state.actionStatus !== "idle") return Promise.resolve(null);
      const request = lifecycle.begin();
      state.readStatus = "loading";
      state.error = null;
      state.formError = null;
      state.plan = null;
      state.confirmed = false;
      draw();
      return Promise.all([
        client.presets({ signal: request.controller.signal }),
        client.status({ signal: request.controller.signal }),
        applicationClient.invoke("/resources?action=hardware",{readOnly:true,timeoutMs:5000,signal:request.controller.signal})
          .then(value => readSetupHardware(value).gpu.devices || []).catch(() => []),
        applicationClient.readHostPlatform?.()
      ]).then(([presets, fleet, devices]) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.presets = presets;
        state.fleet = fleet;
        state.gpuNames = new Map(devices.map(device => [device.id,device.name]));
        if (!presets.presets.some((preset) => preset.preset_id === state.form.presetId)) {
          state.form.presetId = presets.presets.find((preset) =>
            preset.qualification_state === "qualified" && preset.installation_state === "installed"
          )?.preset_id || presets.presets[0]?.preset_id || state.form.presetId;
          if (state.form.llamaBatchAutomatic === true) state.form.llamaBatchSize = defaultLlamaBatch(state.form.presetId);
          // Catalog refresh changes the next form, not the completed load.
          const completedReceipt = state.receipt;
          invalidatePlan();
          state.receipt = completedReceipt;
        }
        state.readStatus = "ready";
        state.stale = false;
        state.outcomeUnknown = false;
        draw();
        return { presets, fleet };
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models Load local", error);
        state.error = error;
        state.readStatus = "error";
        draw();
        return null;
      });
    }

    function reviewPlan() {
      if (!lifecycle.active || state.readStatus !== "ready" || state.actionStatus !== "idle" || state.outcomeUnknown) return Promise.resolve(null);
      let configuration;
      try {
        configuration = buildLaunchConfiguration(state.form, !linuxHost());
      } catch (error) {
        state.formError = safeError(error, "Launch configuration is invalid.");
        state.plan = null;
        state.confirmed = false;
        draw();
        return Promise.resolve(null);
      }
      const request = lifecycle.begin();
      state.formError = null;
      state.plan = null;
      state.confirmed = false;
      state.receipt = null;
      state.actionStatus = "planning";
      draw();
      return client.loadPlan(configuration, { signal: request.controller.signal }).then((plan) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.plan = plan;
        shared.lastLoadPlan = plan;
        state.actionStatus = "idle";
        draw();
        return plan;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models load preflight", error);
        state.formError = safeError(error, "The no-effect load preflight failed.");
        state.actionStatus = "idle";
        draw();
        return null;
      });
    }

    function loadReviewed() {
      if (!lifecycle.active || state.readStatus !== "ready" || state.actionStatus !== "idle" || state.outcomeUnknown || !state.confirmed || state.plan === null) return Promise.resolve(null);
      let configuration;
      try {
        configuration = buildLaunchConfiguration(state.form, !linuxHost());
        if (canonicalJson(configuration) !== canonicalJson(state.plan.configuration)) {
          throw new TypeError("Configuration changed after review; run a fresh preflight");
        }
      } catch (error) {
        state.formError = safeError(error, "Reviewed load configuration is invalid.");
        invalidatePlan();
        draw();
        return Promise.resolve(null);
      }
      const plan = state.plan;
      let idempotencyKey;
      try {
        idempotencyKey = uniqueIdentity("model-load", makeIdentity);
      } catch (error) {
        state.formError = safeError(error, "A bounded model-load identity could not be created.");
        draw();
        return Promise.resolve(null);
      }
      const request = lifecycle.begin();
      state.actionStatus = "loading";
      state.formError = null;
      state.outcomeUnknown = false;
      draw();
      return client.load(configuration, plan.plan_sha256, idempotencyKey, { signal: request.controller.signal }).then((receipt) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.receipt = receipt;
        state.actionStatus = "idle";
        state.confirmed = false;
        notify(`Loaded ${receipt.route.route_ref} behind Agent Rocko's unified ingress.`);
        draw();
        // A terminal load stays successful even if the subsequent read fails.
        return reload().then(() => receipt);
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) {
          if (error?.name === "AbortError") state.outcomeUnknown = true;
          return null;
        }
        lifecycle.report("Models reviewed load", error);
        if (error?.status === 409 && error?.code === "models.fleet.load_preflight_deferred") {
          invalidatePlan();
          state.outcomeUnknown = false;
          state.formError = `${error.message} No load was started. Review again when resources are available.`;
          state.actionStatus = "idle";
          draw();
          return null;
        }
        state.outcomeUnknown = true;
        state.confirmed = false;
        state.formError = `${safeError(error, "Model load failed.")} The load result is unknown. Refresh load status before reviewing or submitting another load.`;
        state.actionStatus = "idle";
        draw();
        return null;
      });
    }

    draw();
    state.readStatus = "idle";
    reload();
    return mountResult(lifecycle, {
      draw,
      reload,
      onDispose() { shared.loadDraft = {...state.form, roles:new Set(state.form.roles)}; },
      onSuspend() {
        if (state.actionStatus === "loading") state.outcomeUnknown = true;
        state.stale = state.presets !== null;
        state.readStatus = state.presets === null ? "idle" : "stale";
        state.actionStatus = "idle";
        state.confirmed = false;
        state.plan = null;
      },
      onResume() { state.readStatus = "idle"; }
    });
  };
}

function releaseReady(route) {
  return (
    route.active_invocation_count === 0 &&
    !["starting", "stopping", "stopped"].includes(route.state)
  );
}

function createLoadedRenderer(context) {
  const { el, panel, client, makeIdentity, notify, reportError, navigate } = context;
  return function renderModelsLoadedLifecycle() {
    const lifecycle = activeLifecycle(reportError);
    const state = {
      status: "loading",
      value: null,
      error: null,
      selectedId: null,
      review: null,
      confirmed: false,
      actionStatus: "idle",
      receipt: null,
      stale: false,
      outcomeUnknown: false
    };

    function selectRoute(instanceId) {
      if (state.selectedId === instanceId || state.actionStatus !== "idle") return;
      state.selectedId = instanceId;
      state.review = null;
      state.confirmed = false;
      state.receipt = null;
      draw();
    }

    function draw() {
      const root = el("section", "creator-workspace-stack models-runtime-stack");
      root.append(header(
        el,
        "Loaded Models",
        "See local models available to agents, their context limits and current activity.",
        [
          { label: state.status, tone: toneFor(state.status) },
          { label: "Private endpoints hidden", tone: "ready" },
          { label: "Manual refresh", tone: "ready" }
        ]
      ));
      const boundary = el("section", "panel models-runtime-boundary");
      const heading = el("div", "models-summary-heading");
      const copy = el("div");
      copy.append(el("h2", "", "Local model pool"), el("p", "", "Refresh to see availability. Manage LM Studio models in their tab; review distro models here before unloading."));
      const refresh = makeButton(el, state.status === "loading" ? "Reading..." : "Refresh loaded routes", "button secondary");
      refresh.disabled = state.status === "loading" || state.actionStatus !== "idle";
      refresh.addEventListener("click", reload);
      heading.append(copy, refresh);
      boundary.append(heading);
      if (state.stale) boundary.append(el("p", "operations-inline-warning", "The retained route inventory became stale while hidden."));
      root.append(boundary);
      if (state.error !== null && state.value === null) {
        root.append(errorPanel(el, state.error, reload));
        panel().replaceChildren(root);
        return;
      }
      if (state.value === null) {
        const loading = emptyPanel(el, "Reading loaded routes", "Loading model connection status…");
        loading.setAttribute("aria-busy", "true");
        root.append(loading);
        panel().replaceChildren(root);
        return;
      }
      if (state.error !== null) root.append(el("p", "operations-inline-warning", safeError(state.error, "Route refresh failed; retained validated state remains visible.")));
      const routes = state.value.routes;
      const lmRoutes = state.value.lmstudio_routes ?? [];
      const allRoutes = [...routes, ...lmRoutes];
      const live = allRoutes.filter((route) => route.published).length;
      const metrics = el("section", "models-base-contract");
      metrics.append(
        metric(el, "Model records", allRoutes.length, `${live} available to agents`),
        metric(el, "Active requests", allRoutes.reduce((total, route) => total + route.active_invocation_count, 0), "Current work across local models"),
        metric(el, "Queued requests", routes.reduce((total, route) => total + route.queued_invocation_count, 0), "Local routes reject rather than hide a queue"),
        metric(el, "Private listeners", "Hidden", "Reachable only through Agent Rocko ingress")
      );
      root.append(metrics);
      if (lmRoutes.length) {
        const models = el("section", "creator-workspace-stack");
        models.setAttribute("aria-label", "LM Studio models in the pool");
        for (const route of lmRoutes) {
          const card = el("article", "panel");
          card.append(el("span", "panel-kicker", "LM STUDIO"), el("h3", "", route.display_name));
          card.append(stateList(el, [
            ["Status", humanize(route.state)],
            ["Agent availability", route.published ? (route.available_capacity ? "Ready" : "Busy") : "Not available"],
            ["Context tokens", route.context_tokens ?? "Awaiting load"],
            ["Active requests", route.active_invocation_count],
            ["Available slots", `${route.available_capacity} / ${route.capacity}`],
            ["Route", route.route_ref]
          ]));
          const manage = makeButton(el, "Manage in LM Studio", "button secondary");
          manage.addEventListener("click", () => navigate("models", "lmstudio"));
          card.append(manage);
          models.append(card);
        }
        root.append(models);
      }
      if (!routes.length) {
        if (!lmRoutes.length) root.append(emptyPanel(el, "No local models loaded", "Load a downloaded model from Load or LM Studio, then return here to see its availability."));
        panel().replaceChildren(root);
        return;
      }
      const layout = el("section", "models-install-layout");
      const listPanel = el("article", "panel models-catalog-panel");
      listPanel.append(el("span", "panel-kicker", "MODEL CONNECTIONS"), el("h2", "", "Select one owned instance"));
      const list = el("div", "models-component-list");
      list.setAttribute("role", "listbox");
      for (const route of routes) {
        const row = el("button", "models-component-row");
        row.type = "button";
        row.setAttribute("role", "option");
        row.setAttribute("aria-selected", String(route.instance_id === state.selectedId));
        row.addEventListener("click", () => selectRoute(route.instance_id));
        const identity = el("span", "models-component-copy");
        identity.append(el("strong", "", route.served_model_id), el("code", "", route.route_ref), el("small", "", `${humanize(route.engine)} / generation ${route.worker_generation ?? "not assigned"}`));
        const status = el("span", "models-component-state");
        const admission = route.resource_admission;
        status.append(chip(el, humanize(route.state), toneFor(route.state)), el("small", "",
          admission?.reduced ? `${admission.available}/${admission.limit} can start - recovering headroom`
            : `${route.available_capacity}/${route.capacity} available`));
        row.append(identity, status);
        list.append(row);
      }
      listPanel.append(list);
      const selected = routes.find((route) => route.instance_id === state.selectedId) || null;
      const inspector = el("article", "panel models-install-detail");
      if (selected === null) {
        inspector.append(el("span", "panel-kicker", "CONNECTION DETAILS"), el("h2", "", "Select a route"), el("p", "", "Selection reads no additional status until you explicitly review release readiness."));
      } else {
        const cardHeading = el("div", "models-detail-heading");
        const identity = el("div");
        identity.append(el("span", "panel-kicker", "SELECTED INSTANCE"), el("h2", "", selected.served_model_id), el("code", "models-component-id", selected.route_ref));
        cardHeading.append(identity, chip(el, humanize(selected.state), toneFor(selected.state)));
        if (selected.failure_code === "model.resource_lease_unavailable") {
          inspector.append(el("p", "operations-inline-warning", "This model's resource reservation expired or could not be verified. It cannot accept work. Review release readiness, release this route, then load it again."));
        }
        inspector.append(
          cardHeading,
          stateList(el, [
            ["Instance", selected.instance_id],
            ["Engine", `${selected.engine} / ${selected.runtime_build}`],
            ["Published", selected.published ? "yes" : "no"],
            ["Capacity", selected.capacity],
            ["Active / available", `${selected.active_invocation_count} / ${selected.available_capacity}`],
            [["llama_cpp", "tqllm"].includes(selected.engine) ? "Shared context" : "Context per request", (["llama_cpp", "tqllm"].includes(selected.engine) ? selected.context_tokens : (selected.request_context_tokens ?? selected.context_tokens)).toLocaleString()],
            ...(["llama_cpp", "tqllm"].includes(selected.engine) ? [
              ["Budget per request", selected.request_context_tokens?.toLocaleString() ?? "Awaiting runtime"],
              ...(selected.engine === "llama_cpp" ? [["Runtime-reported slot context (may share the KV pool)", selected.context_readback?.runtime_slot_context_tokens?.toLocaleString() ?? "Awaiting runtime"]] : []),
            ] : []),
            ["GPUs", selected.gpu_uuids.length ? selected.gpu_uuids.join(", ") : "CPU-only"],
            ["Cleanup state", selected.failure_code ?? "No failure recorded"],
            ["Private endpoint", selected.private_endpoint_exposed ? "Unsafe response rejected" : "Not exposed"]
          ])
        );
        const review = makeButton(el, state.actionStatus === "reviewing" ? "Reviewing..." : "Review release readiness", "button secondary");
        review.disabled = state.actionStatus !== "idle" || state.status !== "ready" || state.outcomeUnknown;
        review.setAttribute("aria-busy", String(state.actionStatus === "reviewing"));
        review.addEventListener("click", () => reviewRelease(selected.instance_id));
        inspector.append(review);
        if (state.review?.instance_id === selected.instance_id) {
          const exact = state.review;
          const eligible = releaseReady(exact);
          const panelState = el("section", "models-preflight");
          panelState.append(
            el("span", "panel-kicker", "NO-EFFECT STATUS REVIEW"),
            el("h3", "", eligible ? "Route can be submitted for release" : "Route is not presently release-ready"),
            el("p", "", "This status read is not digest-bound. The transactional release authority rechecks exact ownership, state, and every capacity permit and fails closed if anything changed."),
            stateList(el, [
              ["State", humanize(exact.state)],
              ["Active invocations", exact.active_invocation_count],
              ["Available capacity", exact.available_capacity],
              ...(exact.resource_admission ? [["Resource admission",
                `${exact.resource_admission.available} can start; current limit ${exact.resource_admission.limit} of ${exact.capacity}.`]] : []),
              ["Worker generation", exact.worker_generation ?? "Unavailable"],
              ["Cleanup verified", exact.state === "stopped" ? "Stopped already" : "Revalidated by release transaction"],
              ["Review performs effects", "No"]
            ])
          );
          if (eligible) {
            const release = makeButton(el, state.actionStatus === "releasing" ? "Releasing..." : "Release route", "button primary");
            const consent = checkboxControl(el, state.confirmed, "Release this model connection", (value) => {
              state.confirmed = value;
              release.disabled = !value || state.actionStatus !== "idle" || state.status !== "ready" || state.outcomeUnknown;
            });
            release.disabled = !state.confirmed || state.actionStatus !== "idle" || state.status !== "ready" || state.outcomeUnknown;
            release.setAttribute("aria-busy", String(state.actionStatus === "releasing"));
            release.addEventListener("click", () => releaseRoute(exact));
            const actions = el("div", "creator-actions");
            actions.append(consent, release);
            panelState.append(actions);
          } else {
            panelState.append(el("p", "operations-inline-warning", exact.active_invocation_count > 0
              ? "Finish or cancel active requests before releasing this connection. This page will not force-stop them."
              : `Release is disabled while the route is ${humanize(exact.state)}.`));
          }
          inspector.append(panelState);
        }
        if (state.receipt !== null) inspector.append(jsonPanel(el, "RELEASE RECEIPT", state.receipt));
        if (state.outcomeUnknown) inspector.append(el("p", "operations-inline-warning", "The release request did not return a validated terminal receipt. Its outcome is not inferred; refresh loaded routes before reviewing or submitting another release."));
      }
      layout.append(listPanel, inspector);
      root.append(layout);
      panel().replaceChildren(root);
    }

    function reload() {
      if (!lifecycle.active || state.status === "loading" || state.actionStatus !== "idle") return Promise.resolve(null);
      const request = lifecycle.begin();
      state.status = "loading";
      state.error = null;
      state.review = null;
      state.confirmed = false;
      draw();
      return client.routes({ signal: request.controller.signal }).then((value) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.value = value;
        if (!value.routes.some((route) => route.instance_id === state.selectedId)) state.selectedId = value.routes[0]?.instance_id ?? null;
        state.status = "ready";
        state.stale = false;
        state.outcomeUnknown = false;
        draw();
        return value;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models Loaded", error);
        state.error = error;
        state.status = "error";
        draw();
        return null;
      });
    }

    function reviewRelease(instanceId) {
      if (!lifecycle.active || state.status !== "ready" || state.actionStatus !== "idle" || state.outcomeUnknown) return Promise.resolve(null);
      const request = lifecycle.begin();
      state.actionStatus = "reviewing";
      state.review = null;
      state.confirmed = false;
      state.receipt = null;
      draw();
      return client.routeStatus(instanceId, { signal: request.controller.signal }).then((route) => {
        if (!lifecycle.current(request.epoch, request.controller) || state.selectedId !== instanceId) return null;
        state.review = route;
        state.actionStatus = "idle";
        draw();
        return route;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models release preflight", error);
        state.error = error;
        state.actionStatus = "idle";
        draw();
        return null;
      });
    }

    function releaseRoute(reviewed) {
      if (!lifecycle.active || state.status !== "ready" || state.actionStatus !== "idle" || state.outcomeUnknown || !state.confirmed || !releaseReady(reviewed)) return Promise.resolve(null);
      let idempotencyKey;
      try {
        idempotencyKey = uniqueIdentity("model-release", makeIdentity);
      } catch (error) {
        state.error = error;
        draw();
        return Promise.resolve(null);
      }
      const request = lifecycle.begin();
      state.actionStatus = "releasing";
      state.outcomeUnknown = false;
      draw();
      return client.release(reviewed.instance_id, idempotencyKey, { signal: request.controller.signal }).then((receipt) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.receipt = receipt;
        state.actionStatus = "idle";
        state.review = null;
        state.confirmed = false;
        notify(`Released ${receipt.route.route_ref}; owned process and resource cleanup completed.`);
        return reload().then(() => receipt);
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) {
          if (error?.name === "AbortError") state.outcomeUnknown = true;
          return null;
        }
        lifecycle.report("Models route release", error);
        state.outcomeUnknown = true;
        state.confirmed = false;
        state.error = new ModelWorkspaceError(
          "The release request did not return a validated terminal receipt. Its outcome is unknown; refresh loaded routes before reviewing or submitting another release.",
          "models.ui_release_outcome_unknown",
          error
        );
        state.actionStatus = "idle";
        draw();
        return null;
      });
    }

    draw();
    state.status = "idle";
    reload();
    return mountResult(lifecycle, {
      draw,
      reload,
      onSuspend() {
        if (state.actionStatus === "releasing") state.outcomeUnknown = true;
        state.stale = state.value !== null;
        state.status = state.value === null ? "idle" : "stale";
        state.actionStatus = "idle";
        state.review = null;
        state.confirmed = false;
      },
      onResume() { state.status = "idle"; }
    });
  };
}

function parseJsonArray(value, name, maximumBytes) {
  const text = inputText(String(value ?? ""), name, maximumBytes, { allowEmpty: true }).trim();
  if (!text) return [];
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (cause) {
    throw new TypeError(`${name} must be valid JSON`, { cause });
  }
  if (!Array.isArray(parsed)) throw new TypeError(`${name} must be a JSON array`);
  boundedJson(parsed, name, maximumBytes);
  return parsed;
}

function buildPlaygroundRequest(state, model, makeIdentity) {
  if (!model) throw new TypeError("Choose one callable model identifier");
  let messages;
  if (state.rawMessages) {
    messages = parseJsonArray(state.messagesJson, "messages JSON", 768 * 1024);
  } else {
    const prompt = inputText(state.prompt, "prompt", MAX_MESSAGE_CHARS);
    messages = [];
    const system = inputText(state.systemPrompt, "system prompt", MAX_MESSAGE_CHARS, { allowEmpty: true }).trim();
    if (system) messages.push({ role: "system", content: system });
    messages.push({ role: "user", content: prompt });
  }
  const tools = parseJsonArray(state.toolsJson, "tools JSON", MAX_TOOLS_BYTES);
  const request = {
    action: "invoke",
    session_id: inputIdentifier(state.sessionId.trim(), "session_id", ROUTE_REF),
    request_id: uniqueIdentity("playground", makeIdentity),
    messages,
    max_output_tokens: inputInteger(state.maxOutputTokens, "max output tokens", 1, 32_768),
    temperature: inputNumber(state.temperature, "temperature", 0, 2),
    require_json_object: state.requireJson,
    tools,
    stream: false
  };
  if (model.provider_id === "agent-rocko-local") {
    if (state.topP.trim()) request.top_p = inputNumber(state.topP, "top_p", 0, 1);
    if (state.topK.trim()) request.top_k = inputInteger(state.topK, "top_k", 0, 1000);
    if (state.minP.trim()) request.min_p = inputNumber(state.minP, "min_p", 0, 1);
  }
  if (["configured_local", "configured"].includes(model.route_kind)) request.route_ref = model.route_ref;
  return validateInferenceRequest(request);
}

function createPlaygroundRenderer(context) {
  const { el, panel, client, apiClient, makeIdentity, notify, reportError } = context;
  return function renderModelsPlayground() {
    const lifecycle = activeLifecycle(reportError);
    const state = {
      status: "loading",
      catalog: null,
      availability: null,
      error: null,
      selectedModelId: null,
      systemPrompt: "",
      prompt: "",
      sessionId: "models-playground",
      maxOutputTokens: "2048",
      temperature: "0.2",
      topP: "",
      topK: "",
      minP: "",
      requireJson: false,
      rawMessages: false,
      messagesJson: "[\n  {\n    \"role\": \"user\",\n    \"content\": \"Return READY.\"\n  }\n]",
      toolsJson: "[]",
      preview: null,
      confirmed: false,
      actionStatus: "idle",
      result: null,
      formError: null,
      stale: false,
      outcomeUnknown: false
    };

    function selectedModel() {
      return state.catalog?.models.find((model) => model.id === state.selectedModelId) || null;
    }

    function invalidatePreview() {
      state.preview = null;
      state.confirmed = false;
      state.result = null;
      state.formError = null;
      const status = panel().querySelector("[data-playground-preview-state]");
      if (status) status.textContent = "Settings changed. Review them again before running.";
      const effect = panel().querySelector("[data-playground-run]");
      if (effect) effect.disabled = true;
    }

    function bindText(control, key) {
      control.addEventListener("input", () => {
        state[key] = control.value;
        invalidatePreview();
      });
      return control;
    }

    function draw() {
      const root = el("section", "creator-workspace-stack models-runtime-stack");
      const model = selectedModel();
      root.append(header(
        el,
        "Direct Model Playground",
        "Try a model directly. These requests are separate from Chat.",
        [
          { label: state.status, tone: toneFor(state.status) },

        ]
      ));
      const boundary = el("section", "panel models-runtime-boundary");
      const heading = el("div", "models-summary-heading");
      const copy = el("div");
      copy.append(el("span", "panel-kicker", "TRY A MODEL"), el("h2", "", "Write a prompt, review it, then run"), el("p", "", "Review checks your settings without calling the model. Run sends one request and waits for the complete response. Use Chat for a continuing conversation."));
      const refresh = makeButton(el, state.status === "loading" ? "Reading..." : "Refresh models", "button secondary");
      refresh.disabled = state.status === "loading" || state.actionStatus !== "idle" || state.outcomeUnknown;
      refresh.addEventListener("click", reload);
      heading.append(copy, refresh);
      boundary.append(heading);
      if (state.stale) boundary.append(el("p", "operations-inline-warning", "The saved model list may be out of date. Refresh models before sending a request."));
      root.append(boundary);
      if (state.error !== null && state.catalog === null) {
        root.append(errorPanel(el, state.error, reload));
        panel().replaceChildren(root);
        return;
      }
      if (state.availability !== null && !state.availability.available) {
        root.append(emptyPanel(
          el,
          "Direct model catalog is unavailable",
          `${state.availability.reason} Playground will not invoke the unavailable capability or start a model to make itself available.`
        ));
        panel().replaceChildren(root);
        return;
      }
      if (state.catalog === null) {
        const loading = emptyPanel(el, "Reading callable models", "Loading the list of available models. This does not run a model.");
        loading.setAttribute("aria-busy", "true");
        root.append(loading);
        panel().replaceChildren(root);
        return;
      }
      if (state.error !== null) root.append(el("p", "operations-inline-warning", safeError(state.error, "Model catalog refresh failed; retained validated state remains visible.")));
      if (!state.catalog.models.length) {
        root.append(emptyPanel(el, "No callable model route is configured", "The Playground does not load a model to make itself available. Configure a canonical provider or use Load local for an already-local model."));
        panel().replaceChildren(root);
        return;
      }
      const layout = el("section", "creator-editor-layout");
      const formPanel = el("article", "panel creator-form-panel");
      formPanel.append(el("span", "panel-kicker", "REQUEST"), el("h2", "", "Your request"));
      const modelLabel = item => (item.display_name || item.served_model) + (item.reasoning_effort ? ` · ${humanize(item.reasoning_effort)} reasoning` : "");
      const modelSelect = select(el, state.selectedModelId, state.catalog.models.map((item) => {
        const title=modelLabel(item), duplicate=state.catalog.models.filter(other=>other.route_kind!=="canonical"&&modelLabel(other)===title).length>1;
        return [item.id,item.route_kind === "canonical" ? `Default model (${title})` : duplicate ? `${title} · ${item.id}` : title];
      }));
      modelSelect.addEventListener("change", () => {
        state.selectedModelId = modelSelect.value;
        invalidatePreview();
        draw();
      });
      formPanel.append(field(el, "Model", modelSelect, model?.route_kind === "canonical" ? "Uses the app’s default model connection." : "Uses this saved model connection."));
      const simpleMessages = el("div");
      simpleMessages.hidden = state.rawMessages;
      simpleMessages.append(
        field(el, "System instruction", bindText(textarea(el, state.systemPrompt, 3, "Optional system instruction"), "systemPrompt")),
        field(el, "Prompt", bindText(textarea(el, state.prompt, 8, "Send this model a message…"), "prompt"))
      );
      formPanel.append(simpleMessages);
      const grid = el("div", "creator-form-grid two");
      grid.append(
        field(el, "Maximum output tokens", bindText(input(el, "number", state.maxOutputTokens, { min: 1, max: 32_768 }), "maxOutputTokens")),
        field(el, "Temperature", bindText(input(el, "number", state.temperature, { min: 0, max: 2, step: 0.1 }), "temperature")),
        checkboxControl(el, state.requireJson, "Require a JSON object", (value) => { state.requireJson = value; invalidatePreview(); })
      );
      formPanel.append(grid);
      if (model?.provider_id === "agent-rocko-local") {
        const sampling = el("details", "creator-advanced");
        sampling.append(el("summary", "", "Local sampling"));
        const samplingGrid = el("div", "creator-form-grid two");
        samplingGrid.append(
          field(el, "Top-P", bindText(input(el, "number", state.topP, { min: 0, max: 1, step: "any", placeholder: "Engine default" }), "topP"), "Probability mass to keep; greater than 0 through 1. Blank uses the engine default."),
          field(el, "Top-K", bindText(input(el, "number", state.topK, { min: 0, max: 1000, step: 1, placeholder: "Engine default" }), "topK"), "Number of likely tokens to consider; 0 disables this filter. Blank uses the engine default."),
          field(el, "Min-P", bindText(input(el, "number", state.minP, { min: 0, max: 1, step: "any", placeholder: "Engine default" }), "minP"), "Minimum probability relative to the most likely token; 0 disables this filter. Blank uses the engine default.")
        );
        sampling.append(samplingGrid);
        formPanel.append(sampling);
      }
      const advanced = el("details", "creator-advanced");
      advanced.append(el("summary", "", "Advanced messages & tools"));
      advanced.append(field(el, "Request session ID", bindText(input(el,"text",state.sessionId,{placeholder:"models-playground"}),"sessionId"),"Groups request recovery only; it does not create a Chat conversation."));
      const exactMessages = field(el, "Messages JSON", bindText(textarea(el, state.messagesJson, 12, "JSON array of system, user, assistant, and tool messages"), "messagesJson"), "Up to 256 messages. User messages may include image_artifact_ids (at most two saved images per request). Images require a vision-capable managed local route with a qualified image reader; other routes can reject them. Unknown roles, crossed tool calls and oversized content are rejected.");
      exactMessages.hidden = !state.rawMessages;
      advanced.append(checkboxControl(el, state.rawMessages, "Edit message history as JSON", (value) => {
        state.rawMessages = value;
        invalidatePreview();
        simpleMessages.hidden = value;
        exactMessages.hidden = !value;
      }));
      advanced.append(exactMessages);
      advanced.append(field(el, "Tools JSON", bindText(textarea(el, state.toolsJson, 8, "[]"), "toolsJson"), "Optional tool definitions for the model. An empty array means no tools. This does not grant access to Agent Rocko’s app tools."));
      advanced.append(el("p", "models-runtime-readonly-note", "This page displays the complete response when it finishes. Chat also supports live responses."));
      formPanel.append(advanced);
      setControlsDisabled(formPanel, state.status !== "ready" || state.actionStatus !== "idle" || state.outcomeUnknown);
      const inspector = el("aside", "panel creator-inspector");
      inspector.append(
        el("span", "panel-kicker", "MODEL"),
        el("h2", "", model ? modelLabel(model) : "No selection"),
        stateList(el, [
          ["Served model", model?.served_model],
          ["Connection", model?.route_kind === "canonical" ? "Default route" : humanize(model?.route_kind)],
          ["Conversation", "One request"]
        ])
      );
      layout.append(formPanel, inspector);
      root.append(layout);

      const preflight = el("section", "models-preflight");
      preflight.append(el("span", "panel-kicker", "REVIEW REQUEST"), el("h3", "", "Check your settings before sending"));
      const review = makeButton(el, "Review request", "button primary");
      review.disabled = state.actionStatus !== "idle" || state.status !== "ready" || state.outcomeUnknown;
      review.addEventListener("click", reviewRequest);
      preflight.append(review);
      const previewStatus = el("p", "models-preflight-status", state.preview === null
        ? "Review validates bounds and route identity locally. It does not contact a model."
        : "Ready to send. Review the request below.");
      previewStatus.dataset.playgroundPreviewState = "1";
      previewStatus.setAttribute("role", "status");
      previewStatus.setAttribute("aria-live", "polite");
      preflight.append(previewStatus);
      if (state.formError) preflight.append(el("p", "inline-error", state.formError));
      if (state.preview !== null) {
        preflight.append(jsonPanel(el, "REQUEST PREVIEW", state.preview.request));
        const consent = checkboxControl(el, state.confirmed, "Send this reviewed request to the model", (value) => {
          state.confirmed = value;
          const run = panel().querySelector("[data-playground-run]");
          if (run) run.disabled = !value || state.actionStatus !== "idle" || state.status !== "ready";
        });
        const run = makeButton(el, state.actionStatus === "running" ? "Running..." : state.outcomeUnknown ? "Retry previous request" : "Send to model", "button primary");
        run.dataset.playgroundRun = "1";
        run.disabled = !state.confirmed || state.actionStatus !== "idle" || state.status !== "ready";
        run.setAttribute("aria-busy", String(state.actionStatus === "running"));
        run.addEventListener("click", runReviewed);
        const actions = el("div", "creator-actions");
        actions.append(consent, run);
        preflight.append(actions);
      }
      if (state.result !== null) {
        const output = el("section", "panel creator-result-panel");
        const result = state.result.result;
        output.append(el("span", "panel-kicker", "DIRECT RESPONSE"), el("h3", "", result.observed_model || result.requested_model));
        const content = el("pre", "creator-json");
        content.textContent = result.content;
        output.append(content, stateList(el, [
          ["Provider", result.provider_id],
          ["Finish reason", result.finish_reason ?? "Not supplied"],
          ["Latency", `${result.latency_ms.toFixed(1)} ms`],
          ["Prompt tokens", result.usage?.prompt_tokens ?? "Not supplied"],
          ["Completion tokens", result.usage?.completion_tokens ?? "Not supplied"],
          ["Replayed", state.result.replayed ? "yes" : "no"],
          ["Response checksum", result.response_sha256 ?? "Not supplied"]
        ]));
        if (result.tool_calls?.length) {
          const calls = el("pre", "creator-json");
          calls.textContent = JSON.stringify(result.tool_calls, null, 2);
          output.append(el("h4", "", "Requested tool calls (not executed)"), calls);
        }
        preflight.append(output);
      }
      if (state.outcomeUnknown) preflight.append(el("p", "operations-inline-warning", `The inference request did not return a validated terminal response. Its outcome is unknown. An explicit recovery uses the same request identity ${state.preview?.request?.request_id ?? "(unavailable)"}; the UI never retries automatically.`));
      root.append(preflight);
      panel().replaceChildren(root);
    }

    function reload() {
      if (!lifecycle.active || state.status === "loading" || state.actionStatus !== "idle") return Promise.resolve(null);
      if (state.outcomeUnknown && state.preview !== null) {
        state.status = "ready";
        draw();
        return Promise.resolve(null);
      }
      const request = lifecycle.begin();
      state.status = "loading";
      state.error = null;
      state.preview = null;
      state.confirmed = false;
      draw();
      return readModelCatalogAvailability(apiClient, request.controller.signal)
        .then(async (availability) => ({
          availability,
          catalog: availability.available
            ? await client.catalog({ signal: request.controller.signal })
            : null
        })).then(({ availability, catalog }) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.availability = availability;
        state.catalog = catalog;
        if (
          catalog !== null &&
          !catalog.models.some((model) => model.id === state.selectedModelId)
        ) {
          state.selectedModelId = catalog.models[0]?.id ?? null;
        }
        invalidatePreview();
        state.status = availability.available ? "ready" : "unavailable";
        state.stale = false;
        draw();
        return { availability, catalog };
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        lifecycle.report("Models Playground", error);
        state.error = error;
        state.status = "error";
        draw();
        return null;
      });
    }

    function reviewRequest() {
      if (!lifecycle.active || state.status !== "ready" || state.actionStatus !== "idle" || state.outcomeUnknown) return;
      try {
        const request = buildPlaygroundRequest(state, selectedModel(), makeIdentity);
        state.preview = { request, signature: canonicalJson(request) };
        state.formError = null;
        state.result = null;
        state.confirmed = false;
      } catch (error) {
        state.preview = null;
        state.formError = safeError(error, "The direct inference request is invalid.");
      }
      draw();
    }

    function runReviewed() {
      if (!lifecycle.active || state.status !== "ready" || state.actionStatus !== "idle" || !state.confirmed || state.preview === null) return Promise.resolve(null);
      const reviewed = state.preview;
      let current;
      try {
        current = {
          ...buildPlaygroundRequest(state, selectedModel(), () => reviewed.request.request_id),
          request_id: reviewed.request.request_id
        };
        validateInferenceRequest(current);
        if (canonicalJson(current) !== reviewed.signature) throw new TypeError("Request changed after review");
      } catch (error) {
        state.formError = safeError(error, "Request changed after review.");
        invalidatePreview();
        draw();
        return Promise.resolve(null);
      }
      const request = lifecycle.begin();
      state.actionStatus = "running";
      state.outcomeUnknown = false;
      state.formError = null;
      draw();
      return client.infer(reviewed.request, { signal: request.controller.signal }).then((result) => {
        if (!lifecycle.current(request.epoch, request.controller)) return null;
        state.result = result;
        state.actionStatus = "idle";
        state.confirmed = false;
        notify("Direct model inference completed without creating an agent conversation.");
        draw();
        return result;
      }).catch((error) => {
        if (!lifecycle.current(request.epoch, request.controller)) {
          if (error?.name === "AbortError") state.outcomeUnknown = true;
          return null;
        }
        lifecycle.report("Models Playground inference", error);
        // Exact validation/identity refusals prove this invocation did not
        // dispatch. An earlier request's outcome still needs checking.
        const refusedBeforeDispatch = (error?.status === 400 && error?.code === "models.invalid_request") ||
          (error?.status === 404 && error?.code === "models.inference.route_not_found") ||
          (error?.status === 409 && error?.code === "models.inference.request_identity_conflict") ||
          (error?.status === 429 && error?.code === "models.inference.resource_not_admitted");
        const outputLimitReached = error?.status === 422 && error?.code === "models.inference.output_budget_exhausted";
        state.outcomeUnknown = !refusedBeforeDispatch && !outputLimitReached;
        state.confirmed = false;
        state.formError = refusedBeforeDispatch || outputLimitReached
          ? safeError(error, outputLimitReached
            ? "The model reached its output limit. Increase Maximum output tokens, then review and send a new request."
            : "The request was refused before model execution. Correct it and review again.")
          : "The model response could not be confirmed. Retry previous request sends the same request again with its original request ID to prevent duplicate work.";
        if (refusedBeforeDispatch || outputLimitReached) state.preview = null;
        state.actionStatus = "idle";
        draw();
        return null;
      });
    }

    draw();
    state.status = "idle";
    reload();
    return mountResult(lifecycle, {
      draw,
      reload,
      onSuspend() {
        const running = state.actionStatus === "running";
        if (running) state.outcomeUnknown = true;
        state.stale = state.catalog !== null;
        state.status = state.catalog === null ? "idle" : "stale";
        state.actionStatus = "idle";
        if (!running) state.preview = null;
        state.confirmed = false;
      },
      onResume() { state.status = "idle"; }
    });
  };
}

export function createModelWorkspaceRenderers({
  panel,
  applicationClient,
  apiClient,
  componentsClient,
  consumeModelSearch = null,
  consumeModelSource = null,
  consumeModelUrl = null,
  prepareChat = () => false,
  navigate,
  makeIdentity,
  notify = () => {},
  reportError = () => {},
  storage = null,
  documentRef = globalThis.document
}) {
  if (typeof panel !== "function") throw new TypeError("panel must be a function");
  if (!applicationClient || typeof applicationClient.invoke !== "function") {
    throw new TypeError("applicationClient must provide invoke()");
  }
  if (!apiClient || typeof apiClient.discover !== "function") {
    throw new TypeError("apiClient must provide discover()");
  }
  if (!componentsClient || typeof componentsClient.firstRun !== "function") {
    throw new TypeError("componentsClient must provide firstRun()");
  }
  if (typeof navigate !== "function") throw new TypeError("navigate must be a function");
  if (typeof makeIdentity !== "function") throw new TypeError("makeIdentity must be a function");
  if (typeof notify !== "function") throw new TypeError("notify must be a function");
  if (typeof reportError !== "function") throw new TypeError("reportError must be a function");
  if (storage !== null && (
    typeof storage.getItem !== "function" || typeof storage.setItem !== "function" ||
    typeof storage.removeItem !== "function"
  )) throw new TypeError("storage must provide getItem(), setItem(), and removeItem() or be null");
  if (!documentRef || typeof documentRef.createElement !== "function") {
    throw new TypeError("documentRef must provide createElement()");
  }
  // The shell constructs renderer factories before it caches the workspace DOM.
  // Resolve and validate the target only when a renderer actually mounts.
  const mountedPanel = () => {
    const target = panel();
    if (
      !target || typeof target.replaceChildren !== "function" ||
      typeof target.querySelector !== "function"
    ) throw new TypeError("panel() must return a DOM workspace target");
    return target;
  };

  const el = createElementFactory(documentRef);
  const client = createClient(applicationClient);
  let storedTeamAdoptionId = null;
  try {
    const candidate = storage?.getItem(TEAM_ADOPTION_STORAGE_KEY) ?? null;
    if (typeof candidate === "string" && ROUTE_REF.test(candidate)) storedTeamAdoptionId = candidate;
  } catch {
    storedTeamAdoptionId = null;
  }
  const shared = {
    lastLoadPlan: null,
    pendingModelBinding: null,
    pendingProjectorBinding: null,
    loadDraft: null,
    lastTeamAdoptionId: storedTeamAdoptionId
  };
  const context = Object.freeze({
    el,
    panel: mountedPanel,
    client,
    applicationClient,
    apiClient,
    componentsClient,
    consumeModelSearch,
    consumeModelSource,
    consumeModelUrl,
    navigate,
    makeIdentity,
    notify,
    reportError,
    storage,
    shared
  });
  return Object.freeze({
    library: createLibraryRenderer(context),
    lmstudio: createLMStudioRenderer({ panel: mountedPanel, applicationClient, makeIdentity, documentRef }),
    connect: createFirstConnectionRenderer({ panel: mountedPanel, applicationClient, makeIdentity, documentRef, navigate, prepareChat }),
    connections: createEndpointSettingsRenderer({ panel: mountedPanel, applicationClient, makeIdentity, documentRef }),
    load: createLoadRenderer(context, shared),
    loaded: createLoadedRenderer(context),
    capacity: createCapacityRenderer(context, shared),
    engines: createEnginesRenderer(context),
    playground: createPlaygroundRenderer(context)
  });
}
