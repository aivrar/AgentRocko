"use strict";

import { normalizePlacement } from "./comfy-placement.js";

const MANAGE_PATH = "/comfy/actions";
const WORKFLOWS_PATH = "/comfy/workflows";
const DEFAULT_TIMEOUT_MS = 5000;
const DEFAULT_EFFECT_TIMEOUT_MS = 30_000;
// Binding a downloaded multi-GB checkpoint verifies its exact SHA-256 on disk.
const DEFAULT_MODEL_BIND_TIMEOUT_MS = 300_000;
// The private supervisor permits 600 s for readiness; retain time for its cleanup.
// Status and other controls keep their short, independent request deadlines.
const DEFAULT_START_TIMEOUT_MS = 660_000;
const MAX_TIMEOUT_MS = 15 * 60 * 1000;
const MAX_WORKFLOW_BYTES = 8 * 1024 * 1024;
const MAX_WORKFLOW_NODES = 4096;
const MAX_SYMBOLIC_CONNECTIONS = 16_384;
const MAX_SEARCH_LIMIT = 200;
const MAX_SEARCH_QUERY_CHARS = 160;
const MAX_CATALOG_PAGE = 100;
const MAX_CATALOG_EVENTS = 1000;
const MAX_EVENTS = 10_000;
const MAX_BINDINGS = 128;
const MAX_TAGS = 32;
const MAX_JOBS = 4096;
const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const OPERATION_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/;
const INSTANCE_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const WORKFLOW_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const NODE_ID = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/;
const ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const CODE = /^[a-z][a-z0-9_.-]{0,127}$/;
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/u;

const OPERATION_STATES = new Set(["queued", "active", "paused", "cancel_requested", "completed", "failed", "cancelled", "indeterminate"]);
const JOB_STATES = new Set(["pending", "admitted", "running", "verifying", "reviewing", "cancel_requested", "completed", "failed", "cancelled", "indeterminate"]);
const STEP_STATES = new Set(["pending", "in_progress", "completed", "failed", "not_applicable", "unknown"]);
const PHASES = ["validate", "dry_run", "submit", "admit", "start", "progress", "persist", "verify", "review", "complete", "cancel", "fail", "recover", "drain", "unload", "cleanup"];
const PHASE_SET = new Set(PHASES);
const TRUTH_STATES = new Set(["known", "unknown", "indeterminate", "not_applicable"]);
const COMFY_VRAM_MODES = new Set(["normal", "highvram", "lowvram", "novram", "cpu"]);
const COMFY_PRECISIONS = new Set(["auto", "fp16", "bf16", "fp32"]);
const COMFY_PREVIEW_METHODS = new Set(["auto", "none", "latent2rgb", "taesd"]);
const WORKER_STATES = new Set([
  "reserved", "process_live", "ready", "loading", "loaded", "busy", "draining",
  "unloading", "stopping", "stopped", "degraded", "quarantined", "failed"
]);

class ComfyProjectionError extends Error {
  constructor(message) {
    super(message);
    this.name = "ComfyProjectionError";
  }
}

export class ComfyClientError extends Error {
  constructor(message, { code = "comfy.client_invalid_response", cause = null } = {}) {
    super(`Couldn't read ComfyUI's response. ${message}`, cause === null ? undefined : { cause });
    this.name = "ComfyClientError";
    this.code = code;
  }
}

function invalid(message) {
  throw new ComfyProjectionError(message);
}

function record(value, name) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) invalid(`${name} must be an object`);
  return value;
}

function exactRecord(value, name, fields) {
  const selected = record(value, name);
  const actual = Object.keys(selected).sort();
  const expected = [...fields].sort();
  if (actual.length !== expected.length || actual.some((field, index) => field !== expected[index])) invalid(`${name} fields are invalid`);
  return selected;
}

function boundedText(value, name, maximum = 2048, { empty = false, multiline = false } = {}) {
  const controls = multiline ? /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/u : CONTROL;
  if (typeof value !== "string" || (!empty && value.length === 0) || value.length > maximum || controls.test(value)) invalid(`${name} must be bounded control-free text`);
  return value;
}

function inputText(value, name, maximum = 2048, { empty = false } = {}) {
  if (typeof value !== "string" || (!empty && value.length === 0) || value.length > maximum || CONTROL.test(value)) throw new TypeError(`${name} must be bounded control-free text`);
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

function booleanValue(value, name) {
  if (typeof value !== "boolean") invalid(`${name} must be boolean`);
  return value;
}

function integer(value, name, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) invalid(`${name} is invalid`);
  return value;
}

// Observed epoch nanoseconds exceed JS safe integers. As in VME, keep these
// finite ordering/display values separate from exact IDs, revisions and cursors.
function jsonTimestamp(value, name, minimum = 1) {
  if (typeof value !== "number" || !Number.isFinite(value) || !Number.isInteger(value) || value < minimum) {
    invalid(`${name} is invalid`);
  }
  return value;
}

function nullableInteger(value, name, minimum = 0) {
  if (value === null) return null;
  return integer(value, name, minimum);
}

function finiteNumber(value, name, minimum, maximum) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < minimum || value > maximum) invalid(`${name} is invalid`);
  return value;
}

function enumValue(value, name, allowed) {
  if (!allowed.has(value)) invalid(`${name} is invalid`);
  return value;
}

function nullableText(value, name, maximum = 2048) {
  if (value === null) return null;
  return boundedText(value, name, maximum);
}

function uniqueTextArray(value, name, maximum, validate = boundedText) {
  if (!Array.isArray(value) || value.length > maximum) invalid(`${name} exceeds its item bound`);
  const selected = value.map((item, index) => validate(item, `${name}[${index}]`));
  if (new Set(selected).size !== selected.length) invalid(`${name} must be unique`);
  return selected;
}

function requestTimeout(value, name) {
  if (!Number.isSafeInteger(value) || value < 1 || value > MAX_TIMEOUT_MS) throw new RangeError(`${name} must be within [1, ${MAX_TIMEOUT_MS}]`);
  return value;
}

function optionalSignal(value) {
  if (value === null) return null;
  if (!value || typeof value !== "object" || typeof value.aborted !== "boolean" || typeof value.addEventListener !== "function" || typeof value.removeEventListener !== "function") {
    throw new TypeError("signal must be an AbortSignal or null");
  }
  return value;
}

function finiteJson(value, name, maximum) {
  let encoded;
  try {
    encoded = JSON.stringify(value, (_key, item) => {
      if (typeof item === "number" && !Number.isFinite(item)) throw new TypeError("non-finite number");
      return item;
    });
  } catch (cause) {
    throw new TypeError(`${name} must be finite JSON`, { cause });
  }
  if (encoded === undefined || new TextEncoder().encode(encoded).byteLength > maximum) throw new RangeError(`${name} exceeds its JSON byte bound`);
  return value;
}

function workflowObject(value, name = "workflow") {
  if (value === null || typeof value !== "object" || Array.isArray(value)) throw new TypeError(`${name} must be a JSON object`);
  const nodes = Object.keys(value);
  if (nodes.length < 1 || nodes.length > MAX_WORKFLOW_NODES) throw new RangeError(`${name} node count is outside [1, ${MAX_WORKFLOW_NODES}]`);
  finiteJson(value, name, MAX_WORKFLOW_BYTES);
  return value;
}

function symbolicPlan(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) throw new TypeError("plan must be a JSON object");
  if (!Array.isArray(value.nodes) || value.nodes.length < 1 || value.nodes.length > MAX_WORKFLOW_NODES) throw new RangeError("plan.nodes is outside its item bound");
  if (value.connections !== undefined && (!Array.isArray(value.connections) || value.connections.length > MAX_SYMBOLIC_CONNECTIONS)) throw new RangeError("plan.connections is outside its item bound");
  finiteJson(value, "plan", MAX_WORKFLOW_BYTES);
  return value;
}

function inputInteger(value, name, minimum, maximum) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  return value;
}

function optionalInputIdentifier(value, name, expression = OPAQUE_ID) {
  if (value === null) return null;
  return inputIdentifier(value, name, expression);
}

function requestOptions(body, timeoutMs, signal) {
  return { method: "POST", body, timeoutMs, signal: optionalSignal(signal) };
}

// The port this page was served from is Agent Rocko's own public port (it comes from the installation).
function publicPort() {
  const location = globalThis.location;
  const port = location?.port || { "http:": "80", "https:": "443" }[location?.protocol] || "";
  return /^\d+$/.test(port) ? Number(port) : null;
}

function validateInstance(value, name = "Comfy instance") {
  const instance = exactRecord(value, name, ["instance_id", "worker_id", "host", "port", "generation", "dedicated"]);
  identifier(instance.instance_id, `${name}.instance_id`, INSTANCE_ID);
  identifier(instance.worker_id, `${name}.worker_id`, INSTANCE_ID);
  if (!["127.0.0.1", "localhost", "::1"].includes(instance.host)) invalid(`${name}.host is not loopback`);
  integer(instance.port, `${name}.port`, 1, 65535);
  if (instance.port === publicPort()) invalid(`${name}.port is public`);
  integer(instance.generation, `${name}.generation`, 1);
  booleanValue(instance.dedicated, `${name}.dedicated`);
  return instance;
}

export function validateComfyInstances(value) {
  const projection = exactRecord(value, "Comfy instances", ["instances"]);
  if (!Array.isArray(projection.instances) || projection.instances.length > 256) invalid("Comfy instances exceed their bound");
  projection.instances.forEach((item, index) => validateInstance(item, `Comfy instance[${index}]`));
  const identities = projection.instances.map((item) => item.instance_id);
  if (new Set(identities).size !== identities.length) invalid("Comfy instance identities are duplicated");
  return projection;
}

function validateNodeSearch(value, expected) {
  const result = exactRecord(value, "Comfy node search", [
    "query", "exact", "schema_included", "catalog_node_count", "matched_total", "returned", "limit", "has_more",
    "nodes", "instance_id", "instance_generation", "loads_weights", "mutates_state"
  ]);
  if (result.query !== expected.query.trim() || result.exact !== expected.exact || result.limit !== expected.limit || result.instance_id !== expected.instanceId) invalid("Comfy node-search request identity differs");
  if (result.schema_included !== (expected.includeSchema || expected.exact) || result.loads_weights !== false || result.mutates_state !== false) invalid("Comfy node-search effect truth is invalid");
  for (const field of ["catalog_node_count", "matched_total", "returned"]) integer(result[field], `Comfy node search.${field}`);
  integer(result.instance_generation, "Comfy node search.instance_generation", 1);
  booleanValue(result.has_more, "Comfy node search.has_more");
  if (!Array.isArray(result.nodes) || result.nodes.length !== result.returned || result.returned > result.limit || result.matched_total < result.returned) invalid("Comfy node-search counts are invalid");
  const schemaFields = ["input_schema", "output_is_list", "input_is_list"];
  result.nodes.forEach((raw, index) => {
    const fields = ["class_type", "display_name", "category", "description", "search_aliases", "output_node", "input_names", "output_types", "output_names", ...(result.schema_included ? schemaFields : [])];
    const node = exactRecord(raw, `Comfy node search.nodes[${index}]`, fields);
    boundedText(node.class_type, `Comfy node search.nodes[${index}].class_type`, 256);
    boundedText(node.display_name, `Comfy node search.nodes[${index}].display_name`, 512);
    boundedText(node.category, `Comfy node search.nodes[${index}].category`, 512, { empty: true });
    boundedText(node.description, `Comfy node search.nodes[${index}].description`, 1000, { empty: true, multiline: true });
    uniqueTextArray(node.search_aliases, `Comfy node search.nodes[${index}].search_aliases`, 128);
    booleanValue(node.output_node, `Comfy node search.nodes[${index}].output_node`);
    record(node.input_names, `Comfy node search.nodes[${index}].input_names`);
    // Output ports are positional. Two ports may have the same type or label.
    for (const field of ["output_types", "output_names"]) {
      if (!Array.isArray(node[field]) || node[field].length > MAX_WORKFLOW_NODES) invalid(`Comfy node search ${field} exceeds its bound`);
      node[field].forEach((item, port) => boundedText(item, `Comfy node search.nodes[${index}].${field}[${port}]`, 256));
    }
    if (result.schema_included) schemaFields.forEach((field) => {
      if (node[field] === null || typeof node[field] !== "object") invalid(`Comfy node search ${field} is invalid`);
    });
  });
  return result;
}

function validateModelSearch(value, expected) {
  const result = exactRecord(value, "Comfy model search", [
    "folder", "query", "catalog_model_count", "matched_total", "returned", "limit", "has_more", "models",
    "instance_id", "instance_generation", "loads_weights", "mutates_state"
  ]);
  if (result.folder !== expected.folder || result.query !== expected.query.trim() || result.limit !== expected.limit || result.instance_id !== expected.instanceId) invalid("Comfy model-search request identity differs");
  if (result.loads_weights !== false || result.mutates_state !== false) invalid("Comfy model-search effect truth is invalid");
  for (const field of ["catalog_model_count", "matched_total", "returned"]) integer(result[field], `Comfy model search.${field}`);
  integer(result.instance_generation, "Comfy model search.instance_generation", 1);
  booleanValue(result.has_more, "Comfy model search.has_more");
  if (!Array.isArray(result.models) || result.models.length !== result.returned || result.returned > result.limit || result.matched_total < result.returned) invalid("Comfy model-search counts are invalid");
  result.models.forEach((item, index) => {
    exactRecord(item, `Comfy model search.models[${index}]`, ["name"]);
    safeRelativeName(item.name, `Comfy model search.models[${index}].name`, false);
  });
  return result;
}

function modelFileSource(value) {
  if (value?.kind === 'product_artifact') {
    const source = exactRecord(value, 'Comfy downloaded artifact', ['kind', 'artifact_id', 'filename', 'sha256']);
    identifier(source.sha256, 'Comfy model SHA-256', SHA256);
    if (source.artifact_id !== `sha256:${source.sha256}`) invalid('Comfy model artifact identity differs');
    safeRelativeName(source.filename, 'Comfy model filename', false);
    return source;
  }
  const source = exactRecord(value, "Comfy model source", ["kind", "repository_id", "revision", "filename", "sha256"]);
  if (source.kind !== "huggingface_file" || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/u.test(source.repository_id)) invalid("Comfy model repository is invalid");
  identifier(source.revision, "Comfy model revision", /^[a-f0-9]{40}$/u);
  identifier(source.sha256, "Comfy model SHA-256", SHA256);
  safeRelativeName(source.filename, "Comfy model filename", false);
  return source;
}

function modelFileBinding(value, { present = false } = {}) {
  const binding = exactRecord(value, "Comfy model binding", ["binding_id", "category", "name", "source", "size_bytes", ...(present ? ["present"] : []), ...(Object.hasOwn(value ?? {}, "storage") ? ["storage"] : [])]);
  if (Object.hasOwn(binding, "storage")) {
    const storage = exactRecord(binding.storage, "Comfy model storage", ["kind", "owner"]);
    if (storage.kind !== "hub_pins") invalid("Comfy model storage kind is invalid");
    identifier(storage.owner, "Comfy model storage owner", SHA256);
  }
  identifier(binding.binding_id, "Comfy model binding ID", SHA256);
  identifier(binding.category, "Comfy model category", /^[a-z_]{1,32}$/u);
  safeRelativeName(binding.name, "Comfy model name", false);
  modelFileSource(binding.source);
  integer(binding.size_bytes, "Comfy model bytes", 1);
  if (present) booleanValue(binding.present, "Comfy model present");
  return binding;
}

function modelFileEffect(value) {
  if (value.loads_weights !== false || value.downloads !== false) invalid("Comfy model effect truth is invalid");
}

function safeRelativeName(value, name, input = true) {
  const fail = (message) => {
    if (input) throw new TypeError(message);
    invalid(message);
  };
  if (typeof value !== "string" || !value || value !== value.trim() || value.startsWith("/") || /^[A-Za-z]:/.test(value) || CONTROL.test(value)) fail(`${name} is invalid`);
  const parts = value.replaceAll("\\", "/").split("/");
  if (parts.some((part) => !part || part === "." || part === "..") || new TextEncoder().encode(value).byteLength > 1024) fail(`${name} is unsafe`);
  return value.replaceAll("\\", "/");
}

function validateCatalogAnalysis(value, name, { detailed }) {
  const fields = ["workflow_sha256", "size_bytes", "node_count", "class_type_count", "model_reference_count", "live_catalog_used", "loads_weights", ...(detailed ? ["class_types", "model_references"] : [])];
  const analysis = exactRecord(value, name, fields);
  identifier(analysis.workflow_sha256, `${name}.workflow_sha256`, SHA256);
  integer(analysis.size_bytes, `${name}.size_bytes`, 1, MAX_WORKFLOW_BYTES);
  integer(analysis.node_count, `${name}.node_count`, 1, MAX_WORKFLOW_NODES);
  integer(analysis.class_type_count, `${name}.class_type_count`, 0, MAX_WORKFLOW_NODES);
  integer(analysis.model_reference_count, `${name}.model_reference_count`, 0, MAX_WORKFLOW_NODES);
  if (analysis.live_catalog_used !== false || analysis.loads_weights !== false) invalid(`${name} effect truth is invalid`);
  if (detailed) {
    const classes = uniqueTextArray(analysis.class_types, `${name}.class_types`, MAX_WORKFLOW_NODES);
    const models = uniqueTextArray(analysis.model_references, `${name}.model_references`, MAX_WORKFLOW_NODES);
    if (classes.length !== analysis.class_type_count || models.length !== analysis.model_reference_count) invalid(`${name} detail counts differ`);
  }
  return analysis;
}

function validateCatalogEntry(value, name, { includeWorkflow = false, search = false, detailed = includeWorkflow } = {}) {
  const entry = exactRecord(value, name, [
    "schema_version", "workflow_id", "owner_id", "name", "description", "tags", "revision", "generation", "change_token",
    "workflow_artifact_id", "analysis", "created_at_ns", "updated_at_ns", "durable", "deleted",
    ...(Object.hasOwn(value ?? {}, "placement_policy") ? ["placement_policy"] : []),
    ...(includeWorkflow ? ["workflow"] : []), ...(search ? ["matched_fields", "node_classes"] : [])
  ]);
  if (entry.schema_version !== 1) invalid(`${name}.schema_version is invalid`);
  identifier(entry.workflow_id, `${name}.workflow_id`, WORKFLOW_ID);
  boundedText(entry.owner_id, `${name}.owner_id`, 256);
  boundedText(entry.name, `${name}.name`, 256);
  boundedText(entry.description, `${name}.description`, 4096, { empty: true });
  uniqueTextArray(entry.tags, `${name}.tags`, MAX_TAGS, (item, field) => boundedText(item, field, 64));
  integer(entry.revision, `${name}.revision`, 1);
  boundedText(entry.generation, `${name}.generation`, 256);
  identifier(entry.change_token, `${name}.change_token`, SHA256);
  identifier(entry.workflow_artifact_id, `${name}.workflow_artifact_id`, ARTIFACT_ID);
  validateCatalogAnalysis(entry.analysis, `${name}.analysis`, { detailed });
  jsonTimestamp(entry.created_at_ns, `${name}.created_at_ns`);
  jsonTimestamp(entry.updated_at_ns, `${name}.updated_at_ns`, entry.created_at_ns);
  booleanValue(entry.durable, `${name}.durable`);
  booleanValue(entry.deleted, `${name}.deleted`);
  if (entry.deleted) invalid(`${name} unexpectedly projects a deleted workflow`);
  if (Object.hasOwn(entry, "placement_policy")) normalizePlacement(entry.placement_policy);
  if (includeWorkflow) record(entry.workflow, `${name}.workflow`);
  if (search) {
    uniqueTextArray(entry.matched_fields, `${name}.matched_fields`, 8);
    uniqueTextArray(entry.node_classes, `${name}.node_classes`, 30);
  }
  return entry;
}

function validateCatalogList(value, expected) {
  const result = exactRecord(value, "Comfy workflow catalog page", ["workflows", "next_cursor", "has_more"]);
  if (!Array.isArray(result.workflows) || result.workflows.length > expected.limit) invalid("Comfy workflow catalog page exceeds its bound");
  result.workflows.forEach((item, index) => validateCatalogEntry(item, `Comfy workflow catalog[${index}]`));
  if (result.next_cursor !== null) identifier(result.next_cursor, "Comfy workflow catalog.next_cursor", WORKFLOW_ID);
  booleanValue(result.has_more, "Comfy workflow catalog.has_more");
  if (result.workflows.length && result.next_cursor !== result.workflows.at(-1).workflow_id) invalid("Comfy workflow catalog cursor differs from its tail");
  return result;
}

function validateCatalogSearch(value, expected) {
  const result = exactRecord(value, "Comfy workflow catalog search", [
    "query", "tags", "workflows", "returned_count", "scanned_count", "scan_limit", "graph_bytes_scanned",
    "search_text_bytes", "content_truncated", "budget_exhausted", "next_cursor", "has_more"
  ]);
  if (result.query !== expected.query.trim().replace(/\s+/g, " ") || result.tags.join("\u0000") !== [...expected.tags].map((tag) => tag.toLocaleLowerCase()).sort().join("\u0000")) invalid("Comfy workflow catalog search request identity differs");
  if (!Array.isArray(result.workflows) || result.workflows.length > expected.limit) invalid("Comfy workflow catalog search exceeds its bound");
  result.workflows.forEach((item, index) => validateCatalogEntry(item, `Comfy workflow search[${index}]`, { search: true }));
  integer(result.returned_count, "Comfy workflow search.returned_count", 0, expected.limit);
  integer(result.scanned_count, "Comfy workflow search.scanned_count", 0, MAX_CATALOG_PAGE);
  if (result.scan_limit !== MAX_CATALOG_PAGE || result.returned_count !== result.workflows.length) invalid("Comfy workflow search counts differ");
  integer(result.graph_bytes_scanned, "Comfy workflow search.graph_bytes_scanned");
  integer(result.search_text_bytes, "Comfy workflow search.search_text_bytes");
  booleanValue(result.content_truncated, "Comfy workflow search.content_truncated");
  booleanValue(result.budget_exhausted, "Comfy workflow search.budget_exhausted");
  if (result.next_cursor !== null) identifier(result.next_cursor, "Comfy workflow search.next_cursor", WORKFLOW_ID);
  booleanValue(result.has_more, "Comfy workflow search.has_more");
  return result;
}

function validateWorkflowAnalysis(value, expectedInstanceId) {
  const result = exactRecord(value, "Comfy workflow analysis", ["analysis", "instance", "execution_ready", "live_error", "loads_weights"]);
  const analysis = exactRecord(result.analysis, "Comfy workflow analysis.analysis", [
    "schema_version", "workflow_sha256", "size_bytes", "node_count", "class_types", "model_references", "missing_node_types",
    "blockers", "warnings", "live_catalog_used", "valid", "model_requirements", "unclassified_weight_inputs",
    "model_categories_checked", "model_catalogs_live"
  ]);
  if (analysis.schema_version !== 1) invalid("Comfy workflow analysis schema_version is invalid");
  identifier(analysis.workflow_sha256, "Comfy workflow analysis.workflow_sha256", SHA256);
  integer(analysis.size_bytes, "Comfy workflow analysis.size_bytes", 1, MAX_WORKFLOW_BYTES);
  integer(analysis.node_count, "Comfy workflow analysis.node_count", 1, MAX_WORKFLOW_NODES);
  for (const field of ["class_types", "model_references", "missing_node_types", "blockers", "warnings", "model_categories_checked"]) uniqueTextArray(analysis[field], `Comfy workflow analysis.${field}`, MAX_WORKFLOW_NODES);
  if (!Array.isArray(analysis.model_requirements) || analysis.model_requirements.length > MAX_WORKFLOW_NODES || !Array.isArray(analysis.unclassified_weight_inputs) || analysis.unclassified_weight_inputs.length > MAX_WORKFLOW_NODES) invalid("Comfy workflow model requirements are invalid");
  booleanValue(analysis.live_catalog_used, "Comfy workflow analysis.live_catalog_used");
  booleanValue(analysis.valid, "Comfy workflow analysis.valid");
  booleanValue(analysis.model_catalogs_live, "Comfy workflow analysis.model_catalogs_live");
  if (result.instance !== null) {
    validateInstance(result.instance, "Comfy workflow analysis.instance");
    if (expectedInstanceId !== null && result.instance.instance_id !== expectedInstanceId) invalid("Comfy workflow analysis instance differs");
  }
  booleanValue(result.execution_ready, "Comfy workflow analysis.execution_ready");
  nullableText(result.live_error, "Comfy workflow analysis.live_error", 4096);
  if (result.loads_weights !== false) invalid("Comfy workflow analysis loads_weights is invalid");
  return result;
}

function validateTemplate(value) {
  exactRecord(value, "Installed template", ["template_id", "name", "source", "package", "version"]);
  identifier(value.template_id, "Template ID", SHA256);
  boundedText(value.name, "Template name", 256);
  enumValue(value.source, "Template source", new Set(["blueprint", "package"]));
  for (const key of ["package", "version"]) boundedText(value[key], `Template ${key}`, 256, {empty: true});
  return value;
}

function validateMaterialization(value, expected) {
  const result = exactRecord(value, "Comfy workflow materialization", [
    "schema_version", "status", "source", "materialization_sha256", "resolved_bindings", "workflow", "analysis",
    "static_valid", "live_readiness", "effects"
  ]);
  if (result.schema_version !== 1 || result.status !== "materialized") invalid("Comfy workflow materialization identity is invalid");
  identifier(result.materialization_sha256, "Comfy workflow materialization.materialization_sha256", SHA256);
  const source = exactRecord(result.source, "Comfy workflow materialization.source", ["workflow_id", "owner_id", "revision", "generation", "change_token", "workflow_artifact_id", "workflow_sha256"]);
  if (source.workflow_id !== expected.workflowId || source.revision !== expected.expectedRevision || source.change_token !== expected.expectedChangeToken) invalid("Comfy workflow materialization source differs");
  identifier(source.workflow_artifact_id, "Comfy workflow materialization workflow_artifact_id", ARTIFACT_ID);
  identifier(source.workflow_sha256, "Comfy workflow materialization workflow_sha256", SHA256);
  if (!Array.isArray(result.resolved_bindings) || result.resolved_bindings.length !== expected.bindings.length || result.resolved_bindings.length > MAX_BINDINGS) invalid("Comfy workflow resolved bindings differ");
  result.resolved_bindings.forEach((raw, index) => {
    const binding = exactRecord(raw, `Comfy workflow resolved_bindings[${index}]`, ["selector", "node_id", "input", "value_kind", "value"]);
    record(binding.selector, `Comfy workflow resolved_bindings[${index}].selector`);
    identifier(binding.node_id, `Comfy workflow resolved_bindings[${index}].node_id`, NODE_ID);
    boundedText(binding.input, `Comfy workflow resolved_bindings[${index}].input`, 256);
    enumValue(binding.value_kind, `Comfy workflow resolved_bindings[${index}].value_kind`, new Set(["null", "boolean", "integer", "number", "string"]));
  });
  record(result.workflow, "Comfy workflow materialization.workflow");
  record(result.analysis, "Comfy workflow materialization.analysis");
  if (result.static_valid !== true || result.live_readiness !== "unknown") invalid("Comfy workflow materialization readiness is invalid");
  const effects = exactRecord(result.effects, "Comfy workflow materialization.effects", ["submitted", "catalog_mutated", "artifact_written", "recovery_intent_written", "process_started", "weights_loaded", "network_used", "h1_lease_acquired", "h2_lease_acquired"]);
  if (Object.values(effects).some((item) => item !== false)) invalid("Comfy workflow materialization unexpectedly reports effects");
  return result;
}

function validateError(value, name) {
  if (value === null) return null;
  const error = exactRecord(value, name, ["code", "message", "retryable", "truth_state", "context_id", "details"]);
  identifier(error.code, `${name}.code`, CODE);
  boundedText(error.message, `${name}.message`, 2048);
  booleanValue(error.retryable, `${name}.retryable`);
  enumValue(error.truth_state, `${name}.truth_state`, TRUTH_STATES);
  if (error.context_id !== null) identifier(error.context_id, `${name}.context_id`);
  if (error.details !== null) record(error.details, `${name}.details`);
  return error;
}

function validateOperation(value, expectedOperationId) {
  const operation = exactRecord(value, "Comfy operation", [
    "schema_version", "generation", "operation_id", "owner_id", "source_authority", "source_revision", "mode", "state",
    "phase", "lifecycle", "jobs", "idempotency_key", "donor_provenance", "final_receipt", "failure",
    "created_at_ns", "updated_at_ns", "event_cursor"
  ]);
  if (operation.schema_version !== 1 || operation.operation_id !== expectedOperationId) invalid("Comfy operation identity differs");
  for (const field of ["generation", "operation_id", "owner_id", "source_authority"]) identifier(operation[field], `Comfy operation.${field}`);
  integer(operation.source_revision, "Comfy operation.source_revision", 1);
  enumValue(operation.mode, "Comfy operation.mode", new Set(["immediate", "job", "streaming"]));
  enumValue(operation.state, "Comfy operation.state", OPERATION_STATES);
  enumValue(operation.phase, "Comfy operation.phase", PHASE_SET);
  if (!Array.isArray(operation.lifecycle) || operation.lifecycle.length !== PHASES.length) invalid("Comfy operation lifecycle is invalid");
  operation.lifecycle.forEach((raw, index) => {
    const step = exactRecord(raw, `Comfy operation.lifecycle[${index}]`, ["phase", "state", "observed_at_ns", "reason_code"]);
    if (step.phase !== PHASES[index]) invalid("Comfy operation lifecycle order differs");
    enumValue(step.state, `Comfy operation.lifecycle[${index}].state`, STEP_STATES);
    if (step.observed_at_ns !== null) jsonTimestamp(step.observed_at_ns, `Comfy operation.lifecycle[${index}].observed_at_ns`);
    if (step.reason_code !== null) identifier(step.reason_code, `Comfy operation.lifecycle[${index}].reason_code`, CODE);
  });
  if (!Array.isArray(operation.jobs) || operation.jobs.length > MAX_JOBS) invalid("Comfy operation jobs exceed their bound");
  const jobIds = [];
  operation.jobs.forEach((raw, index) => {
    const job = exactRecord(raw, `Comfy operation.jobs[${index}]`, [
      "schema_version", "job_id", "operation_id", "owner_id", "source_authority", "source_revision", "state", "phase", "attempt",
      "progress", "timeout_truth", "cancellation_truth", "cleanup_truth", "resource_request", "output_artifact_ids", "donor_provenance", "failure", "updated_at_ns"
    ]);
    if (job.schema_version !== 1 || job.operation_id !== expectedOperationId) invalid("Comfy job identity differs");
    for (const field of ["job_id", "owner_id", "source_authority"]) identifier(job[field], `Comfy operation.jobs[${index}].${field}`);
    integer(job.source_revision, `Comfy operation.jobs[${index}].source_revision`, 1);
    jobIds.push(job.job_id);
    enumValue(job.state, `Comfy operation.jobs[${index}].state`, JOB_STATES);
    enumValue(job.phase, `Comfy operation.jobs[${index}].phase`, PHASE_SET);
    integer(job.attempt, `Comfy operation.jobs[${index}].attempt`);
    const progress = exactRecord(job.progress, `Comfy operation.jobs[${index}].progress`, ["truth", "fraction"]);
    enumValue(progress.truth, `Comfy operation.jobs[${index}].progress.truth`, TRUTH_STATES);
    if (progress.fraction !== null) finiteNumber(progress.fraction, `Comfy operation.jobs[${index}].progress.fraction`, 0, 1);
    if ((progress.fraction === null) === (progress.truth === "known")) invalid(`Comfy operation.jobs[${index}].progress truth differs from its value`);
    for (const field of ["timeout_truth", "cancellation_truth", "cleanup_truth"]) enumValue(job[field], `Comfy operation.jobs[${index}].${field}`, TRUTH_STATES);
    record(job.resource_request, `Comfy operation.jobs[${index}].resource_request`);
    uniqueTextArray(job.output_artifact_ids, `Comfy operation.jobs[${index}].output_artifact_ids`, 256, (item, name) => identifier(item, name, ARTIFACT_ID));
    record(job.donor_provenance, `Comfy operation.jobs[${index}].donor_provenance`);
    validateError(job.failure, `Comfy operation.jobs[${index}].failure`);
    jsonTimestamp(job.updated_at_ns, `Comfy operation.jobs[${index}].updated_at_ns`);
  });
  if (new Set(jobIds).size !== jobIds.length) invalid("Comfy operation job identities are duplicated");
  if (operation.idempotency_key !== null) boundedText(operation.idempotency_key, "Comfy operation.idempotency_key", 256);
  record(operation.donor_provenance, "Comfy operation.donor_provenance");
  if (operation.final_receipt !== null) record(operation.final_receipt, "Comfy operation.final_receipt");
  validateError(operation.failure, "Comfy operation.failure");
  jsonTimestamp(operation.created_at_ns, "Comfy operation.created_at_ns");
  jsonTimestamp(operation.updated_at_ns, "Comfy operation.updated_at_ns", operation.created_at_ns);
  integer(operation.event_cursor, "Comfy operation.event_cursor");
  return operation;
}

function validateEventPage(value, expected) {
  const page = exactRecord(value, "Comfy event page", ["generation", "operation_id", "after_cursor", "next_cursor", "has_more", "events", "replacement_snapshot"]);
  if (page.operation_id !== expected.operationId || page.after_cursor !== expected.afterCursor) invalid("Comfy event-page request identity differs");
  identifier(page.generation, "Comfy event page.generation");
  integer(page.next_cursor, "Comfy event page.next_cursor", page.after_cursor);
  booleanValue(page.has_more, "Comfy event page.has_more");
  if (!Array.isArray(page.events) || page.events.length > expected.limit) invalid("Comfy event page exceeds its bound");
  page.events.forEach((raw, index) => {
    const event = exactRecord(raw, `Comfy event[${index}]`, ["schema_version", "generation", "event_id", "operation_id", "job_id", "cursor", "event_type", "phase", "occurred_at_ns", "causation_id", "correlation_id", "payload", "source_authority", "source_event_hash"]);
    if (event.schema_version !== 1 || event.generation !== page.generation || event.operation_id !== expected.operationId || event.cursor !== expected.afterCursor + index + 1) invalid("Comfy event identity or cursor differs");
    identifier(event.event_id, `Comfy event[${index}].event_id`);
    if (event.job_id !== null) identifier(event.job_id, `Comfy event[${index}].job_id`);
    identifier(event.event_type, `Comfy event[${index}].event_type`, CODE);
    enumValue(event.phase, `Comfy event[${index}].phase`, PHASE_SET);
    jsonTimestamp(event.occurred_at_ns, `Comfy event[${index}].occurred_at_ns`);
    if (event.causation_id !== null) identifier(event.causation_id, `Comfy event[${index}].causation_id`);
    identifier(event.correlation_id, `Comfy event[${index}].correlation_id`);
    record(event.payload, `Comfy event[${index}].payload`);
    identifier(event.source_authority, `Comfy event[${index}].source_authority`);
    identifier(event.source_event_hash, `Comfy event[${index}].source_event_hash`, SHA256);
  });
  const expectedNext = page.events.length ? page.events.at(-1).cursor : page.after_cursor;
  if (page.next_cursor !== expectedNext) invalid("Comfy event-page next cursor differs");
  if (page.replacement_snapshot !== null) validateOperation(page.replacement_snapshot, expected.operationId);
  return page;
}

function checkedResponse(result, validate, message) {
  try {
    return validate(result);
  } catch (cause) {
    if (!(cause instanceof ComfyProjectionError)) throw cause;
    throw new ComfyClientError(message, { cause });
  }
}

function normalizedTags(value) {
  if (!Array.isArray(value) || value.length > MAX_TAGS) throw new RangeError(`tags must contain at most ${MAX_TAGS} entries`);
  const tags = value.map((item, index) => inputText(item, `tags[${index}]`, 64).toLocaleLowerCase());
  if (new Set(tags).size !== tags.length) throw new TypeError("tags must be unique");
  return tags.sort();
}

function materializationBindings(value) {
  if (!Array.isArray(value) || value.length < 1 || value.length > MAX_BINDINGS) throw new RangeError(`bindings must contain between 1 and ${MAX_BINDINGS} entries`);
  value.forEach((raw, index) => {
    if (!raw || typeof raw !== "object" || Array.isArray(raw) || Object.keys(raw).sort().join() !== "selector,value") throw new TypeError(`bindings[${index}] fields are invalid`);
    const selector = raw.selector;
    if (!selector || typeof selector !== "object" || Array.isArray(selector)) throw new TypeError(`bindings[${index}].selector is invalid`);
    if (selector.kind === "node_input") {
      if (Object.keys(selector).sort().join() !== "input,kind,node_id") throw new TypeError(`bindings[${index}].selector fields are invalid`);
      inputIdentifier(selector.node_id, `bindings[${index}].selector.node_id`, NODE_ID);
      inputText(selector.input, `bindings[${index}].selector.input`, 256);
    } else if (selector.kind === "title_input") {
      if (Object.keys(selector).sort().join() !== "input,kind,title") throw new TypeError(`bindings[${index}].selector fields are invalid`);
      inputText(selector.title, `bindings[${index}].selector.title`, 256);
      inputText(selector.input, `bindings[${index}].selector.input`, 256);
    } else if (selector.kind === "alias") {
      if (Object.keys(selector).sort().join() !== "alias,kind" || !["batch_size", "cfg", "height", "prompt", "sampler_name", "scheduler", "seed", "steps", "width"].includes(selector.alias)) throw new TypeError(`bindings[${index}].selector alias is invalid`);
    } else throw new TypeError(`bindings[${index}].selector kind is invalid`);
    if (!["string", "number", "boolean"].includes(typeof raw.value) && raw.value !== null) throw new TypeError(`bindings[${index}].value must be scalar`);
    if (typeof raw.value === "number" && !Number.isFinite(raw.value)) throw new TypeError(`bindings[${index}].value must be finite`);
    if (typeof raw.value === "string" && raw.value.length > 16384) throw new RangeError(`bindings[${index}].value is too long`);
  });
  return value;
}

function launchConfiguration(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new TypeError("configuration must be an object");
  const fields = [
    "instance_id", "port", "gpu_uuids", "vram_budget_mb_by_gpu", "cpu_memory_mb",
    "vram_mode", "precision", "preview_method", "disable_pinned_memory"
  ];
  if (Object.keys(value).filter(key => key !== "startup_options").sort().join() !== [...fields].sort().join()) throw new TypeError("configuration fields are invalid");
  if (value.startup_options !== undefined && (!value.startup_options || typeof value.startup_options !== "object" || Array.isArray(value.startup_options) || Object.keys(value.startup_options).length > 32)) throw new TypeError("startup_options must be a bounded object");
  const instanceId = inputIdentifier(value.instance_id, "configuration.instance_id", INSTANCE_ID);
  const port = inputInteger(value.port, "configuration.port", 18388, 18399);
  if (!Array.isArray(value.gpu_uuids) || value.gpu_uuids.length > 16 || new Set(value.gpu_uuids).size !== value.gpu_uuids.length) {
    throw new TypeError("configuration.gpu_uuids must be bounded and unique");
  }
  value.gpu_uuids.forEach((item, index) => {
    inputIdentifier(item, `configuration.gpu_uuids[${index}]`);
    if (!item.startsWith("GPU-") && !item.startsWith("MIG-")) throw new TypeError("configuration GPU identity must be a stable NVIDIA UUID");
  });
  if (!value.vram_budget_mb_by_gpu || typeof value.vram_budget_mb_by_gpu !== "object" || Array.isArray(value.vram_budget_mb_by_gpu) ||
      Object.keys(value.vram_budget_mb_by_gpu).sort().join() !== [...value.gpu_uuids].sort().join()) {
    throw new TypeError("configuration VRAM budgets must exactly match GPU identities");
  }
  Object.entries(value.vram_budget_mb_by_gpu).forEach(([gpu, amount]) => {
    inputIdentifier(gpu, "configuration VRAM budget GPU");
    inputInteger(amount, `configuration.vram_budget_mb_by_gpu.${gpu}`, 1, Number.MAX_SAFE_INTEGER);
  });
  inputInteger(value.cpu_memory_mb, "configuration.cpu_memory_mb", 1, Number.MAX_SAFE_INTEGER);
  if (!COMFY_VRAM_MODES.has(value.vram_mode)) throw new TypeError("configuration.vram_mode is unsupported");
  if (!value.gpu_uuids.length && value.vram_mode !== "cpu") throw new TypeError("GPU-free Comfy launch requires cpu VRAM mode");
  if (!COMFY_PRECISIONS.has(value.precision)) throw new TypeError("configuration.precision is unsupported");
  if (!COMFY_PREVIEW_METHODS.has(value.preview_method)) throw new TypeError("configuration.preview_method is unsupported");
  if (typeof value.disable_pinned_memory !== "boolean") throw new TypeError("configuration.disable_pinned_memory must be boolean");
  finiteJson(value, "configuration", 128 * 1024);
  return {
    instance_id: instanceId,
    port,
    gpu_uuids: [...value.gpu_uuids],
    vram_budget_mb_by_gpu: Object.fromEntries([...value.gpu_uuids].sort().map((gpu) => [gpu, value.vram_budget_mb_by_gpu[gpu]])),
    cpu_memory_mb: value.cpu_memory_mb,
    vram_mode: value.vram_mode,
    precision: value.precision,
    preview_method: value.preview_method,
    disable_pinned_memory: value.disable_pinned_memory,
    ...(value.startup_options && Object.keys(value.startup_options).length ? { startup_options: Object.fromEntries(Object.entries(value.startup_options).sort(([a],[b]) => a.localeCompare(b))) } : {})
  };
}

export function normalizeComfyLaunchConfiguration(value) {
  return launchConfiguration(value);
}

function validateLaunchConfiguration(value, name) {
  const config = exactRecord(value, name, [
    "instance_id", "port", "gpu_uuids", "vram_budget_mb_by_gpu", "cpu_memory_mb",
    "vram_mode", "precision", "preview_method", "disable_pinned_memory",
    ...(Object.hasOwn(value ?? {}, "startup_options") ? ["startup_options"] : [])
  ]);
  try {
    return launchConfiguration(config);
  } catch (cause) {
    invalid(`${name} is invalid: ${cause.message}`);
  }
}

function validateSupervisorStatus(value, name = "Comfy supervisor") {
  const status = exactRecord(value, name, ["configuration", "worker", "ready", "resource_lease_id"]);
  const config = validateLaunchConfiguration(status.configuration, `${name}.configuration`);
  booleanValue(status.ready, `${name}.ready`);
  if (status.resource_lease_id !== null) identifier(status.resource_lease_id, `${name}.resource_lease_id`);
  if (status.worker !== null) {
    const worker = record(status.worker, `${name}.worker`);
    if (worker.definition?.worker_id !== `comfyui.${config.instance_id}` || !WORKER_STATES.has(worker.state)) {
      invalid(`${name}.worker identity or state differs`);
    }
  }
  return status;
}

function validateStopReceipt(value, instanceId) {
  const receipt = record(value, "Comfy stop receipt");
  const expectedWorker = `comfyui.${instanceId}`;
  if (receipt.worker_id !== expectedWorker) invalid("Comfy stop receipt identity differs");
  if (receipt.already_absent === true) {
    exactRecord(receipt, "Comfy absent stop receipt", ["worker_id", "stopped", "already_absent"]);
    if (receipt.stopped !== true) invalid("Comfy absent stop receipt is invalid");
    return receipt;
  }
  exactRecord(receipt, "Comfy lifecycle stop receipt", [
    "worker_id", "generation", "prior_state", "final_state", "graceful_result",
    "process_survivor_pid", "listener_released", "cleanup_verified", "completed_at_ns"
  ]);
  integer(receipt.generation, "Comfy stop receipt.generation", 1);
  enumValue(receipt.prior_state, "Comfy stop receipt.prior_state", WORKER_STATES);
  if (receipt.final_state !== "stopped") invalid("Comfy stop receipt final state differs");
  if (receipt.graceful_result !== null) record(receipt.graceful_result, "Comfy stop receipt.graceful_result");
  nullableInteger(receipt.process_survivor_pid, "Comfy stop receipt.process_survivor_pid", 1);
  booleanValue(receipt.listener_released, "Comfy stop receipt.listener_released");
  booleanValue(receipt.cleanup_verified, "Comfy stop receipt.cleanup_verified");
  jsonTimestamp(receipt.completed_at_ns, "Comfy stop receipt.completed_at_ns");
  return receipt;
}

function validateCatalogDeleted(value, expectedWorkflowId) {
  const result = exactRecord(value, "Comfy catalog deletion", [
    "workflow_id", "revision", "generation", "change_token", "deleted", "durable", "updated_at_ns"
  ]);
  if (result.workflow_id !== expectedWorkflowId || result.deleted !== true || result.durable !== true) invalid("Comfy catalog deletion identity differs");
  integer(result.revision, "Comfy catalog deletion.revision", 1);
  identifier(result.generation, "Comfy catalog deletion.generation");
  identifier(result.change_token, "Comfy catalog deletion.change_token", SHA256);
  jsonTimestamp(result.updated_at_ns, "Comfy catalog deletion.updated_at_ns");
  return result;
}

function validateCatalogEvents(value, expected) {
  const result = exactRecord(value, "Comfy catalog events", ["workflow_id", "generation", "next_revision", "has_more", "events"]);
  if (result.workflow_id !== expected.workflowId) invalid("Comfy catalog event identity differs");
  identifier(result.generation, "Comfy catalog events.generation");
  integer(result.next_revision, "Comfy catalog events.next_revision", expected.afterRevision);
  booleanValue(result.has_more, "Comfy catalog events.has_more");
  if (!Array.isArray(result.events) || result.events.length > expected.limit) invalid("Comfy catalog events exceed their bound");
  result.events.forEach((raw, index) => {
    const event = exactRecord(raw, `Comfy catalog event[${index}]`, ["workflow_id", "revision", "event_type", "command_id", "change_token", "changed_at_ns"]);
    if (event.workflow_id !== expected.workflowId) invalid(`Comfy catalog event[${index}] identity differs`);
    integer(event.revision, `Comfy catalog event[${index}].revision`, 1);
    boundedText(event.event_type, `Comfy catalog event[${index}].event_type`, 128);
    identifier(event.command_id, `Comfy catalog event[${index}].command_id`);
    identifier(event.change_token, `Comfy catalog event[${index}].change_token`, SHA256);
    jsonTimestamp(event.changed_at_ns, `Comfy catalog event[${index}].changed_at_ns`);
  });
  return result;
}

export class ComfyClient {
  constructor(applicationClient, { requestTimeoutMs = DEFAULT_TIMEOUT_MS, effectTimeoutMs = DEFAULT_EFFECT_TIMEOUT_MS,
    bindTimeoutMs = DEFAULT_MODEL_BIND_TIMEOUT_MS,
    startTimeoutMs = DEFAULT_START_TIMEOUT_MS } = {}) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") throw new TypeError("applicationClient must provide invoke()");
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = requestTimeout(requestTimeoutMs, "requestTimeoutMs");
    this._effectTimeoutMs = requestTimeout(effectTimeoutMs, "effectTimeoutMs");
    this._bindTimeoutMs = requestTimeout(bindTimeoutMs, "bindTimeoutMs");
    this._startTimeoutMs = requestTimeout(startTimeoutMs, "startTimeoutMs");
  }

  async instances({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({ action: "instances" }, this._requestTimeoutMs, signal));
    return checkedResponse(result, validateComfyInstances, "Comfy instance response is invalid");
  }

  async supervisorStatus({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(
      MANAGE_PATH,
      requestOptions({ action: "supervisor_status" }, this._requestTimeoutMs, signal)
    );
    return checkedResponse(result, (value) => {
      const projection = exactRecord(value, "Comfy supervisor directory", ["supervisors", ...(Object.hasOwn(value ?? {}, "worker_inventory") ? ["worker_inventory"] : [])]);
      if (Object.hasOwn(projection, "worker_inventory")) {
        const inventory = exactRecord(projection.worker_inventory, "Comfy worker inventory", ["workers", "next_worker_id", "has_more", "revision"]);
        if (!Array.isArray(inventory.workers) || inventory.workers.length > 100) invalid("Comfy worker inventory exceeds its bound");
        booleanValue(inventory.has_more, "Comfy worker inventory.has_more");
        if (inventory.has_more) identifier(inventory.next_worker_id, "Comfy worker cursor");
        else if (inventory.next_worker_id !== null) invalid("Comfy worker cursor must be absent on the last page");
        if (inventory.revision !== null) integer(inventory.revision, "Comfy worker revision", 1);
        else if (inventory.workers.length || inventory.has_more) invalid("Comfy worker revision is missing");
        inventory.workers.forEach((raw) => {
          const worker = exactRecord(raw, "Comfy worker", ["instance_id", "generation", "state", "has_process", "cleanup_verified"]);
          identifier(worker.instance_id, "Comfy worker identity");
          if (!worker.instance_id.startsWith("comfyui.") || !WORKER_STATES.has(worker.state)) invalid("Comfy worker identity or state is invalid");
          integer(worker.generation, "Comfy worker generation", 1);
          booleanValue(worker.has_process, "Comfy worker has_process");
          booleanValue(worker.cleanup_verified, "Comfy worker cleanup_verified");
        });
        if (new Set(inventory.workers.map(worker => worker.instance_id)).size !== inventory.workers.length) invalid("Comfy worker identities are duplicated");
      }
      if (!Array.isArray(projection.supervisors) || projection.supervisors.length > 12) invalid("Comfy supervisor directory exceeds its bound");
      projection.supervisors.forEach((item, index) => validateSupervisorStatus(item, `Comfy supervisor[${index}]`));
      const identities = projection.supervisors.map((item) => item.configuration.instance_id);
      if (new Set(identities).size !== identities.length) invalid("Comfy supervisor identities are duplicated");
      return projection;
    }, "Comfy supervisor-status response is invalid");
  }

  async planStart(configuration, { signal = null } = {}) {
    const selected = launchConfiguration(configuration);
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "start", configuration: selected, dry_run: true
    }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const plan = exactRecord(value, "Comfy start plan", ["status", "configuration", "loads_weights", "starts_process", "requires_h2",
        ...(Object.hasOwn(value ?? {}, "reserve_vram_gib") ? ["reserve_vram_gib"] : [])]);
      if (Object.hasOwn(plan, "reserve_vram_gib")) {
        finiteNumber(plan.reserve_vram_gib, "Comfy shared VRAM reserve", 0, Number.MAX_SAFE_INTEGER);
        if (!selected.gpu_uuids.length && plan.reserve_vram_gib !== 0) invalid("CPU launch cannot reserve VRAM");
      }
      if (plan.status !== "planned" || plan.loads_weights !== false || plan.starts_process !== false || plan.requires_h2 !== Boolean(selected.gpu_uuids.length)) {
        invalid("Comfy start-plan effect truth is invalid");
      }
      if (JSON.stringify(validateLaunchConfiguration(plan.configuration, "Comfy start plan.configuration")) !== JSON.stringify(selected)) {
        invalid("Comfy start-plan configuration differs");
      }
      return plan;
    }, "Comfy start-plan response is invalid");
  }

  async startOptions({ signal = null } = {}) {
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({ action: "start_options" }, this._requestTimeoutMs, signal));
    if (!value || !Array.isArray(value.groups) || value.groups.length > 8 || !value.policy || typeof value.policy !== "object") throw new TypeError("Comfy startup option catalog is invalid");
    for (const group of value.groups) {
      if (!Array.isArray(group.options) || group.options.length > 32) throw new TypeError("Comfy startup option group is invalid");
      for (const spec of group.options) {
        if (!/^[a-z][a-z0-9_]{0,63}$/.test(spec.key) || !["select", "boolean", "number", "integer"].includes(spec.kind)) throw new TypeError("Comfy startup option is invalid");
        if (spec.kind === "select" && (!Array.isArray(spec.choices) || spec.choices.length > 32)) throw new TypeError("Comfy startup choices are invalid");
      }
    }
    return value;
  }

  async extensions({signal = null} = {}) {
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({action: "extensions"}, this._requestTimeoutMs, signal));
    if (!value || !Array.isArray(value.extensions) || value.extensions.length > 1536) throw new TypeError("Extension inventory is invalid");
    if (value.removed_extensions !== undefined && (!Array.isArray(value.removed_extensions) || value.removed_extensions.length > 1024)) throw new TypeError("Removed extension inventory is invalid");
    for (const row of [...value.extensions, ...(value.removed_extensions || [])]) {
      if (typeof row.name !== "string" || row.name.length > 200 || typeof row.enabled !== "boolean" || typeof row.can_toggle !== "boolean" || !["state", "bundled"].includes(row.origin)) throw new TypeError("Extension entry is invalid");
    }
    return value;
  }

  async searchModelCatalog(query, {category = null, offset = 0, refresh = false, signal = null} = {}) {
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({action: 'model_catalog_search', query, category, offset, refresh, limit: 20}, this._effectTimeoutMs, signal));
    finiteJson(value, 'Model catalog response', 250000);
    if (!value || value.query !== query || value.category !== category || value.offset !== offset
        || !/^[a-f0-9]{64}$/.test(value.catalog_revision) || typeof value.stale !== 'boolean' || typeof value.has_more !== 'boolean'
        || !Array.isArray(value.entries) || value.entries.length > 20 || !Number.isSafeInteger(value.total_matches)
        || !Number.isSafeInteger(value.skipped_entries) || value.effects?.downloads_files !== false || value.effects?.binds_models !== false) throw new TypeError('Model catalog response is invalid');
    for (const row of value.entries) {
      if (!row || !/^[a-f0-9]{64}$/.test(row.catalog_key) || typeof row.name !== 'string' || row.name.length > 240
          || typeof row.filename !== 'string' || row.filename.length > 255 || typeof row.save_path !== 'string' || row.save_path.length > 512
          || typeof row.description !== 'string' || row.description.length > 600
          || (row.review_source !== null && !['huggingface', 'direct_url'].includes(row.review_source?.kind))) throw new TypeError('Model catalog entry is invalid');
    }
    return value;
  }

  async searchExtensions(query, {nodeClass = null, refresh = false, signal = null} = {}) {
    const body = {action: 'extension_search', query, refresh, limit: 20};
    if (nodeClass !== null) body.node_class = nodeClass;
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._effectTimeoutMs, signal));
    if (!value || value.query !== query || value.node_class !== nodeClass || !/^[a-f0-9]{64}$/.test(value.catalog_revision)
        || !Array.isArray(value.entries) || value.entries.length > 20 || typeof value.stale !== 'boolean'
        || !Number.isSafeInteger(value.total_matches) || !Number.isSafeInteger(value.skipped_entries)
        || value.effects?.installs_code !== false || value.effects?.changes_dependencies !== false) throw new TypeError('Extension search response is invalid');
    for (const row of value.entries) {
      if (!row || !/^[a-f0-9]{64}$/.test(row.catalog_key) || typeof row.title !== 'string' || row.title.length > 240
          || typeof row.description !== 'string' || row.description.length > 600
          || !/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(row.repository)
          || !Array.isArray(row.provided_nodes) || row.provided_nodes.length > 50
          || row.provided_nodes.some(name => typeof name !== 'string' || name.length > 240)
          || !Number.isSafeInteger(row.provided_node_count)) throw new TypeError('Extension catalog entry is invalid');
    }
    return value;
  }

  async extensionDependencies(name, extras = [], {signal = null} = {}) {
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({action: 'extension_dependencies', name, extras}, this._effectTimeoutMs, signal));
    if (!value || value.name !== name || !/^[a-f0-9]{64}$/.test(value.review_sha256)
        || typeof value.declared_requirements_satisfied !== 'boolean' || value.execution_qualified !== false
        || !Array.isArray(value.blockers) || value.blockers.length > 2048 || !Array.isArray(value.warnings) || value.warnings.length > 16
        || !value.available_extras || typeof value.available_extras !== 'object' || Object.keys(value.available_extras).length > 64
        || value.effects?.installs_packages !== false || value.effects?.runs_extension_code !== false) throw new TypeError('Extension dependency report is invalid');
    return value;
  }

  async extensionPreparation(action, payload = {}, {signal = null} = {}) {
    if (!['prepare', 'jobs', 'job', 'result', 'cancel', 'discard'].includes(action)) throw new TypeError('Invalid extension preparation action');
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({...payload, action: `extension_${action}`}, this._effectTimeoutMs, signal));
    const job = row => row && /^extension-[a-f0-9]{40}$/.test(row.operation_id)
      && ['queued', 'preparing', 'prepared', 'failed', 'cancelled', 'interrupted', 'removing'].includes(row.state)
      && typeof row.active === 'boolean' && /^[a-f0-9]{64}$/.test(row.removal_token);
    if (action === 'jobs') {
      if (!value || !Array.isArray(value.jobs) || value.jobs.length > 16 || !value.jobs.every(job)) throw new TypeError('Invalid extension preparation list');
    } else if (action === 'result') {
      if (!value || value.operation_id !== payload.operation_id || value.installed !== false || value.executes_extension_code !== false
          || !/^[a-f0-9]{40}$/.test(value.commit) || !Array.isArray(value.files) || value.files.length > 4096
          || !value.dependencies || !Array.isArray(value.dependencies.blockers)) throw new TypeError('Invalid prepared extension receipt');
    } else if (action === 'discard') {
      if (!value || value.operation_id !== payload.operation_id || value.removed !== true || value.installed_extensions_preserved !== true) throw new TypeError('Invalid preparation removal receipt');
    } else if (!job(value) || (payload.operation_id && value.operation_id !== payload.operation_id)) throw new TypeError('Invalid extension preparation status');
    return value;
  }

  async extensionPublication(action, payload = {}, {signal = null} = {}) {
    if (!['install_review', 'install', 'publications', 'recover', 'rollback_review', 'rollback', 'snapshot_review', 'snapshot_discard', 'verify'].includes(action)) throw new TypeError('Invalid extension publication action');
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({...payload, action: `extension_${action}`}, this._effectTimeoutMs, signal));
    const sha = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
    if (action === 'publications') {
      if (!value || !Array.isArray(value.transactions) || value.transactions.length > 16 || typeof value.recovery_required !== 'boolean'
          || value.transactions.some(row => !sha(row.transaction_id) || typeof row.name !== 'string' || typeof row.phase !== 'string')) throw new TypeError('Invalid extension publication history');
    } else if (action === 'verify') {
      if (!value || value.transaction_id !== payload.transaction_id || value.instance_id !== payload.instance_id
          || !Number.isSafeInteger(value.instance_generation) || !Array.isArray(value.nodes) || value.nodes.length > 50
          || typeof value.all_nodes_available !== 'boolean' || value.loads_weights !== false || value.node_execution_tested !== false) throw new TypeError('Invalid extension node observation');
    } else if (action.endsWith('_review')) {
      if (!value || !sha(value.review_sha256)) throw new TypeError('Invalid extension publication review');
      if (action === 'install_review' && (value.name !== payload.name || typeof value.can_apply !== 'boolean'
          || !value.dependencies || !Array.isArray(value.dependencies.blockers))) throw new TypeError('Invalid extension installation review');
    } else if (!value || !sha(value.transaction_id)
        || (payload.transaction_id && value.transaction_id !== payload.transaction_id)) throw new TypeError('Invalid extension publication receipt; inspect history before retrying');
    return value;
  }

  async reviewExtension(name, enabled, {signal = null} = {}) {
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({action: "extension_review", name, enabled}, this._effectTimeoutMs, signal));
    if (!value || value.name !== name || value.enabled !== enabled || !/^[a-f0-9]{64}$/.test(value.review_sha256) || !Number.isSafeInteger(value.entry_count) || !Number.isSafeInteger(value.size_bytes)) throw new TypeError("Extension review is invalid");
    return value;
  }

  async toggleExtension(review, {signal = null} = {}) {
    return this._applicationClient.invoke(MANAGE_PATH, requestOptions({action: "extension_toggle", name: review.name, enabled: review.enabled, expected_sha256: review.review_sha256, confirmed: true}, this._effectTimeoutMs, signal));
  }

  async reviewExtensionLifecycle(name, operation, {signal = null} = {}) {
    if (!["remove", "restore", "purge"].includes(operation)) throw new TypeError("Extension operation is invalid");
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({action: "extension_lifecycle_review", name, operation}, this._effectTimeoutMs, signal));
    if (!value || value.name !== name || value.operation !== operation || !/^[a-f0-9]{64}$/.test(value.review_sha256) || !Number.isSafeInteger(value.entry_count) || !Number.isSafeInteger(value.size_bytes)) throw new TypeError("Extension lifecycle review is invalid");
    return value;
  }

  async applyExtensionLifecycle(review, {signal = null} = {}) {
    const value = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({action: "extension_lifecycle_apply", name: review.name, operation: review.operation, expected_sha256: review.review_sha256, confirmed: true}, this._effectTimeoutMs, signal));
    if (!value || value.changed !== true || value.name !== review.name || value.operation !== review.operation || value.review_sha256 !== review.review_sha256) throw new TypeError("Extension lifecycle response is invalid; inspect extensions before retrying");
    return value;
  }

  async start(configuration, { signal = null } = {}) {
    const selected = launchConfiguration(configuration);
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "start", configuration: selected, dry_run: false
    }, this._startTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "Comfy start", ["status", "instance"]);
      if (outcome.status !== "ready") invalid("Comfy start status differs");
      const started = validateInstance(outcome.instance, "Comfy started instance");
      const workerId = `comfyui.${selected.instance_id}`;
      if (started.instance_id !== workerId || started.worker_id !== workerId
          || started.port !== selected.port || started.dedicated !== true) {
        invalid("Comfy started instance identity or placement differs");
      }
      return outcome;
    }, "Comfy start response is invalid");
  }

  async stop(instanceId, { signal = null } = {}) {
    const selected = inputIdentifier(instanceId, "instanceId", INSTANCE_ID);
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "stop", instance_id: selected
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateStopReceipt(value, selected), "Comfy stop response is invalid");
  }

  async stopAll({ confirmation, signal = null } = {}) {
    if (confirmation !== "stop-all-comfy") throw new TypeError("Comfy stop-all confirmation is invalid");
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({
      action: "stop_all", confirmation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "Comfy stop-all", ["stopped_count", "receipts"]);
      integer(outcome.stopped_count, "Comfy stop-all.stopped_count", 0, 4096);
      if (!Array.isArray(outcome.receipts) || outcome.receipts.length !== outcome.stopped_count) invalid("Comfy stop-all receipt count differs");
      outcome.receipts.forEach((receipt, index) => {
        const workerId = receipt?.worker_id;
        if (typeof workerId !== "string" || !workerId.startsWith("comfyui.")) invalid(`Comfy stop-all receipt[${index}] identity is invalid`);
        validateStopReceipt(receipt, workerId.slice("comfyui.".length));
      });
      return outcome;
    }, "Comfy stop-all response is invalid");
  }

  async discover({ instanceId = null, signal = null } = {}) {
    const selected = optionalInputIdentifier(instanceId, "instanceId");
    const body = { action: "discover" };
    if (selected !== null) body.instance_id = selected;
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const projection = exactRecord(value, "Comfy discovery", ["instance", "node_types", "node_type_count", "models", "system_stats", "loads_weights"]);
      validateInstance(projection.instance, "Comfy discovery.instance");
      if (selected !== null && projection.instance.instance_id !== selected) invalid("Comfy discovery instance differs");
      uniqueTextArray(projection.node_types, "Comfy discovery.node_types", 20_000);
      if (projection.node_type_count !== projection.node_types.length || !Array.isArray(projection.models) || projection.models.length > 20_000 || projection.loads_weights !== false) invalid("Comfy discovery counts or effect truth are invalid");
      uniqueTextArray(projection.models, "Comfy discovery.models", 20_000, (item, name) => safeRelativeName(item, name, false));
      record(projection.system_stats, "Comfy discovery.system_stats");
      return projection;
    }, "Comfy discovery response is invalid");
  }

  async nodeSearch(instanceId, query, { exact = false, includeSchema = false, limit = 50, signal = null } = {}) {
    const request = {
      instanceId: inputIdentifier(instanceId, "instanceId"),
      query: inputText(query, "query", MAX_SEARCH_QUERY_CHARS),
      exact,
      includeSchema,
      limit: inputInteger(limit, "limit", 1, MAX_SEARCH_LIMIT)
    };
    if (typeof exact !== "boolean" || typeof includeSchema !== "boolean") throw new TypeError("exact and includeSchema must be boolean");
    if (!request.query.trim()) throw new TypeError("query must contain non-whitespace text");
    const body = { action: "node_search", instance_id: request.instanceId, query: request.query, exact, include_schema: includeSchema, limit };
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateNodeSearch(value, request), "Comfy node-search response is invalid");
  }

  async modelSearch(instanceId, folder, { query = "", limit = 100, signal = null } = {}) {
    const request = {
      instanceId: inputIdentifier(instanceId, "instanceId"),
      folder: safeRelativeName(folder, "folder"),
      query: inputText(query, "query", MAX_SEARCH_QUERY_CHARS, { empty: true }),
      limit: inputInteger(limit, "limit", 1, MAX_SEARCH_LIMIT)
    };
    const body = { action: "model_search", instance_id: request.instanceId, folder: request.folder, query: request.query, limit: request.limit };
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateModelSearch(value, request), "Comfy model-search response is invalid");
  }

  async modelAssets({ signal = null } = {}) {
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({ action: "model_assets" }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const assets = exactRecord(value, "Comfy model assets", ["categories", "available", "bindings", "has_more", "loads_weights", "downloads", ...(Object.hasOwn(value ?? {}, "retention") ? ["retention"] : [])]);
      uniqueTextArray(assets.categories, "Comfy model categories", 64, (item, name) => identifier(item, name, /^[a-z_]{1,32}$/u));
      for (const field of ["available", "bindings"]) if (!Array.isArray(assets[field]) || assets[field].length > 512) invalid("Comfy model inventory exceeds its bound");
      for (const raw of assets.available) {
        const row = exactRecord(raw, "Downloaded Comfy model", ["source", "size_bytes"]);
        modelFileSource(row.source); integer(row.size_bytes, "Downloaded model bytes", 1);
      }
      assets.bindings.forEach((row) => modelFileBinding(row, { present: true }));
      if (Object.hasOwn(assets, "retention")) {
        const retention = exactRecord(assets.retention, "Comfy model retention", ["present_bindings", "model_volume_bindings", "unique_retained_weight_bytes", "note"]);
        if (retention.present_bindings !== assets.bindings.filter(row => row.present).length
            || retention.model_volume_bindings !== assets.bindings.filter(row => Object.hasOwn(row, "storage")).length) invalid("Comfy retention counts differ from bindings");
        integer(retention.unique_retained_weight_bytes, "Comfy retained weight bytes");
        boundedText(retention.note, "Comfy retention note", 2048);
      }
      booleanValue(assets.has_more, "Comfy model inventory has_more");
      modelFileEffect(assets);
      return assets;
    }, "Comfy model inventory is invalid");
  }

  async bindModel(category, source, { dryRun = true, signal = null } = {}) {
    inputIdentifier(category, "category", /^[a-z_]{1,32}$/u);
    modelFileSource(source);
    if (typeof dryRun !== "boolean") throw new TypeError("dryRun must be boolean");
    const timeoutMs = dryRun ? this._effectTimeoutMs : this._bindTimeoutMs;
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({ action: "model_bind", category, source, dry_run: dryRun }, timeoutMs, signal));
    return checkedResponse(result, (value) => {
      const effect = exactRecord(value, "Comfy model binding result", ["binding", "status", "verified", "single_copy", "loads_weights", "downloads", ...(Object.hasOwn(value ?? {}, "retention") ? ["retention"] : [])]);
      modelFileBinding(effect.binding);
      if (Object.hasOwn(effect, "retention")) {
        const retention = exactRecord(effect.retention, "Comfy binding retention", ["binding_id", "storage", "weight_bytes", "release_action", "notice"]);
        if (dryRun || retention.binding_id !== effect.binding.binding_id
            || retention.storage !== (effect.binding.storage?.kind ?? "state")
            || retention.weight_bytes !== effect.binding.size_bytes || retention.release_action !== "model_unbind") invalid("Comfy binding retention differs from binding");
        boundedText(retention.notice, "Comfy binding retention notice", 2048);
      }
      if (effect.binding.category !== category || Object.keys(source).some(key => effect.binding.source[key] !== source[key])
          || effect.status !== (dryRun ? "planned" : "bound") || effect.verified !== !dryRun || effect.single_copy !== true) invalid("Comfy model binding result differs from this request");
      modelFileEffect(effect);
      return effect;
    }, "Comfy model binding result is invalid");
  }

  async unbindModel(bindingId, { signal = null } = {}) {
    inputIdentifier(bindingId, "bindingId", SHA256);
    const result = await this._applicationClient.invoke(MANAGE_PATH, requestOptions({ action: "model_unbind", binding_id: bindingId }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const effect = exactRecord(value, "Comfy model removal", ["binding_id", "removed", "loads_weights", "downloads"]);
      if (effect.binding_id !== bindingId) invalid("Comfy model removal identity differs");
      booleanValue(effect.removed, "Comfy model removed"); modelFileEffect(effect);
      return effect;
    }, "Comfy model removal result is invalid");
  }

  async catalogList({ afterWorkflowId = null, limit = 100, signal = null } = {}) {
    const request = { afterWorkflowId: optionalInputIdentifier(afterWorkflowId, "afterWorkflowId", WORKFLOW_ID), limit: inputInteger(limit, "limit", 1, MAX_CATALOG_PAGE) };
    const body = { action: "catalog_list", limit: request.limit };
    if (request.afterWorkflowId !== null) body.after_workflow_id = request.afterWorkflowId;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateCatalogList(value, request), "Comfy workflow catalog response is invalid");
  }

  async catalogSearch({ query = "", tags = [], afterWorkflowId = null, limit = 100, signal = null } = {}) {
    const request = {
      query: inputText(query, "query", 200, { empty: true }),
      tags: normalizedTags(tags),
      afterWorkflowId: optionalInputIdentifier(afterWorkflowId, "afterWorkflowId", WORKFLOW_ID),
      limit: inputInteger(limit, "limit", 1, MAX_CATALOG_PAGE)
    };
    if (!request.query.trim() && request.tags.length === 0) throw new TypeError("query or tags is required");
    const body = { action: "catalog_search", query: request.query, tags: request.tags, limit: request.limit };
    if (request.afterWorkflowId !== null) body.after_workflow_id = request.afterWorkflowId;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateCatalogSearch(value, request), "Comfy workflow catalog-search response is invalid");
  }

  async catalogGet(workflowId, { includeWorkflow = true, signal = null } = {}) {
    const selected = inputIdentifier(workflowId, "workflowId", WORKFLOW_ID);
    if (typeof includeWorkflow !== "boolean") throw new TypeError("includeWorkflow must be boolean");
    const body = { action: "catalog_get", workflow_id: selected, include_workflow: includeWorkflow };
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const entry = validateCatalogEntry(value, "Comfy workflow catalog entry", { includeWorkflow, detailed: true });
      if (entry.workflow_id !== selected) invalid("Comfy workflow catalog identity differs");
      return entry;
    }, "Comfy workflow catalog-entry response is invalid");
  }

  async catalogMaterialize({ workflowId, expectedRevision, expectedChangeToken, bindings, signal = null }) {
    const request = {
      workflowId: inputIdentifier(workflowId, "workflowId", WORKFLOW_ID),
      expectedRevision: inputInteger(expectedRevision, "expectedRevision", 1, Number.MAX_SAFE_INTEGER),
      expectedChangeToken: inputIdentifier(expectedChangeToken, "expectedChangeToken", SHA256),
      bindings: materializationBindings(bindings)
    };
    const body = { action: "catalog_materialize", workflow_id: request.workflowId, expected_revision: request.expectedRevision, expected_change_token: request.expectedChangeToken, bindings: request.bindings };
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateMaterialization(value, request), "Comfy workflow materialization response is invalid");
  }

  async catalogSave({
    workflowId,
    name,
    description = "",
    tags = [],
    workflow,
    expectedRevision = 0,
    placementPolicy = null,
    idempotencyKey,
    signal = null
  } = {}) {
    const request = {
      workflowId: inputIdentifier(workflowId, "workflowId", WORKFLOW_ID),
      name: inputText(name, "name", 256),
      description: inputText(description, "description", 4096, { empty: true }),
      tags: normalizedTags(tags),
      workflow: workflowObject(workflow),
      expectedRevision: inputInteger(expectedRevision, "expectedRevision", 0, Number.MAX_SAFE_INTEGER),
      idempotencyKey: inputText(idempotencyKey, "idempotencyKey", 256)
    };
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions({
      action: "catalog_save",
      workflow_id: request.workflowId,
      name: request.name,
      description: request.description,
      tags: request.tags,
      ...(placementPolicy === null ? {} : {placement_policy: normalizePlacement(placementPolicy)}),
      workflow: request.workflow,
      expected_revision: request.expectedRevision,
      idempotency_key: request.idempotencyKey
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const entry = validateCatalogEntry(value, "Saved Comfy workflow", { detailed: true });
      if (entry.workflow_id !== request.workflowId || entry.name !== request.name || entry.description !== request.description) invalid("Saved Comfy workflow identity differs");
      return entry;
    }, "Comfy workflow save response is invalid");
  }

  async catalogDelete({ workflowId, expectedRevision, idempotencyKey, confirmation, signal = null } = {}) {
    const selected = inputIdentifier(workflowId, "workflowId", WORKFLOW_ID);
    const revision = inputInteger(expectedRevision, "expectedRevision", 1, Number.MAX_SAFE_INTEGER);
    if (confirmation !== `delete:${selected}:${revision}`) throw new TypeError("workflow deletion confirmation is invalid");
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions({
      action: "catalog_delete",
      workflow_id: selected,
      expected_revision: revision,
      idempotency_key: inputText(idempotencyKey, "idempotencyKey", 256),
      confirmation
    }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => validateCatalogDeleted(value, selected), "Comfy workflow deletion response is invalid");
  }

  async catalogEvents(workflowId, { afterRevision = 0, limit = 100, signal = null } = {}) {
    const request = {
      workflowId: inputIdentifier(workflowId, "workflowId", WORKFLOW_ID),
      afterRevision: inputInteger(afterRevision, "afterRevision", 0, Number.MAX_SAFE_INTEGER),
      limit: inputInteger(limit, "limit", 1, MAX_CATALOG_EVENTS)
    };
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions({
      action: "catalog_events",
      workflow_id: request.workflowId,
      after_revision: request.afterRevision,
      limit: request.limit
    }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateCatalogEvents(value, request), "Comfy catalog-event response is invalid");
  }

  async analyze(workflow, { instanceId = null, requireLive = false, signal = null } = {}) {
    const selectedInstance = optionalInputIdentifier(instanceId, "instanceId");
    if (typeof requireLive !== "boolean") throw new TypeError("requireLive must be boolean");
    const body = { action: "analyze", workflow: workflowObject(workflow), require_live: requireLive };
    if (selectedInstance !== null) body.instance_id = selectedInstance;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => validateWorkflowAnalysis(value, selectedInstance), "Comfy workflow analysis response is invalid");
  }

  async placement(workflow, policy, {instanceId = null, signal = null} = {}) {
    const selected = optionalInputIdentifier(instanceId, "instanceId");
    const normalized = normalizePlacement(policy);
    if (normalized === null) throw new TypeError("A placement policy is required");
    const body = {action: "placement", workflow: workflowObject(workflow), policy: normalized};
    if (selected !== null) body.instance_id = selected;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, value => {
      exactRecord(value, "Placement plan", ["status", "valid", "policy", "instance_id", "devices", "components", "unassigned_component_ids", "warnings", "blockers", "summary", "worker_generation", "loads_weights", "budget_authority", "workflow_sha256"]);
      if (JSON.stringify(normalizePlacement(value.policy)) !== JSON.stringify(normalized)) invalid("Placement policy differs");
      if (selected !== null && value.instance_id !== selected) invalid("Placement instance differs");
      identifier(value.workflow_sha256, "Placement workflow hash", SHA256);
      integer(value.worker_generation, "Placement worker generation", 1);
      booleanValue(value.valid, "Placement valid");
      if (value.loads_weights !== false || value.budget_authority !== "owned_worker_h2_and_current_free_memory") invalid("Placement authority differs");
      enumValue(value.status, "Placement status", new Set(["ready", "blocked", "restart-required"]));
      for (const key of ["warnings", "blockers", "unassigned_component_ids"]) uniqueTextArray(value[key], key, MAX_WORKFLOW_NODES * 4);
      if (value.valid !== (value.blockers.length === 0) || value.valid !== (value.status === "ready")) invalid("Placement readiness differs");
      if (!Array.isArray(value.devices) || value.devices.length > 17 || !Array.isArray(value.components) || value.components.length > MAX_WORKFLOW_NODES * 4) invalid("Placement exceeds bounds");
      for (const row of value.devices) {
        record(row, "Placement device"); boundedText(row.name, "Device name", 256); boundedText(row.stable_id, "Device identity", 256);
        for (const key of ["usable_mb", "estimated_total_peak_mb"]) integer(row[key], key, 0);
      }
      for (const row of value.components) { record(row, "Placement component"); boundedText(row.component_id, "Component", 256); integer(row.estimated_peak_mb, "Component peak", 0); }
      record(value.summary, "Placement summary");
      return value;
    }, "Comfy placement response is invalid");
  }

  async requirements(workflow, { instanceId = null, signal = null } = {}) {
    const selected = optionalInputIdentifier(instanceId, "instanceId");
    const body = {action: "requirements", workflow: workflowObject(workflow)};
    if (selected !== null) body.instance_id = selected;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, value => {
      const report = exactRecord(value, "Comfy requirements", ["schema_version", "workflow_sha256", "instance", "execution_ready", "live_error", "nodes", "models", "unclassified_weight_inputs", "blockers", "warnings", "inventory_available", "inventory_has_more", "effects"]);
      if (report.schema_version !== 1) invalid("Comfy requirements version differs");
      identifier(report.workflow_sha256, "Comfy requirements hash", SHA256);
      if (report.instance !== null) { validateInstance(report.instance, "Comfy requirements instance"); if (selected !== null && report.instance.instance_id !== selected) invalid("Comfy requirements instance differs"); }
      for (const key of ["execution_ready", "inventory_available", "inventory_has_more"]) booleanValue(report[key], key);
      nullableText(report.live_error, "Requirements live error", 4096);
      for (const key of ["nodes", "models", "unclassified_weight_inputs"]) if (!Array.isArray(report[key]) || report[key].length > MAX_WORKFLOW_NODES) invalid("Too many requirements");
      for (const key of ["blockers", "warnings"]) uniqueTextArray(report[key], key, MAX_WORKFLOW_NODES);
      const reference = ref => { identifier(ref.node_id, "Requirement node", NODE_ID); boundedText(ref.input_name, "Requirement input", 256); boundedText(ref.class_type, "Requirement class", 256); };
      const availability = row => enumValue(row.availability, "Requirement availability", new Set(["available", "missing", "unverified", "ambiguous"]));
      for (const row of report.nodes) { exactRecord(row, "Required node", ["class_type", "availability"]); boundedText(row.class_type, "Required node class", 256); availability(row); }
      for (const row of report.unclassified_weight_inputs) { reference(row); safeRelativeName(row.name, "Unclassified model"); }
      let references = 0;
      for (const row of report.models) {
        exactRecord(row, "Required model", ["category", "name", "availability", "matched_names", "references", "bound_candidates", "download_candidates", "candidate_count", "search_query"]);
        identifier(row.category, "Model category", /^[a-z_]{1,32}$/u); safeRelativeName(row.name, "Model name"); availability(row);
        uniqueTextArray(row.matched_names, "Matched model names", 8, safeRelativeName);
        if (!Array.isArray(row.references) || !row.references.length || (references += row.references.length) > MAX_WORKFLOW_NODES) invalid("Invalid model input references");
        row.references.forEach(reference); boundedText(row.search_query, "Model query", 256);
        integer(row.candidate_count, "Candidate count", 0, 1024);
        for (const key of ["bound_candidates", "download_candidates"]) if (!Array.isArray(row[key]) || row[key].length > 8) invalid("Too many model candidates");
        row.bound_candidates.forEach(candidate => { modelFileBinding(candidate, {present: true}); if (!candidate.present || candidate.category !== row.category) invalid("Model candidate category differs"); });
        row.download_candidates.forEach(candidate => { exactRecord(candidate, "Download candidate", ["source", "size_bytes"]); modelFileSource(candidate.source); integer(candidate.size_bytes, "Model file bytes", 1); });
      }
      exactRecord(report.effects, "Requirement effects", ["downloads", "bindings_changed", "workflow_changed", "loads_weights"]);
      if (Object.values(report.effects).some(effect => effect !== false)) invalid("Requirements must be read-only");
      return report;
    }, "Comfy requirements response is invalid");
  }

  async templateList({query = "", afterTemplateId = null, signal = null} = {}) {
    const body = {action: "template_list", query: inputText(query, "Template query", 160, {empty: true}), limit: 100};
    if (afterTemplateId !== null) body.after_template_id = inputIdentifier(afterTemplateId, "Template cursor", SHA256);
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, value => {
      exactRecord(value, "Template page", ["templates", "has_more", "next_cursor", "skipped_files", "network_used", "loads_weights"]);
      if (!Array.isArray(value.templates) || value.templates.length > 100 || value.network_used !== false || value.loads_weights !== false) invalid("Invalid template page");
      value.templates.forEach(validateTemplate); booleanValue(value.has_more, "Templates has more");
      integer(value.skipped_files, "Skipped template files", 0, 100000);
      if (value.next_cursor !== null) identifier(value.next_cursor, "Template next cursor", SHA256);
      if (value.has_more !== (value.next_cursor !== null)) invalid("Template cursor differs");
      return value;
    }, "Template list response is invalid");
  }

  async templateGet(templateId, {includeDocument = false, exportApi = false, expectedDocumentSha256 = null, instanceId = null, signal = null} = {}) {
    const id = inputIdentifier(templateId, "Template ID", SHA256);
    if (typeof includeDocument !== "boolean") throw new TypeError("includeDocument must be boolean");
    if (typeof exportApi !== "boolean") throw new TypeError("exportApi must be boolean");
    const body = {action: "template_get", template_id: id, include_document: includeDocument};
    if (exportApi) {
      body.export_api = true;
      body.expected_document_sha256 = inputIdentifier(expectedDocumentSha256, "Template content hash", SHA256);
      const selected = optionalInputIdentifier(instanceId, "instanceId");
      if (selected !== null) body.instance_id = selected;
    }
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, exportApi ? Math.max(this._requestTimeoutMs, 60000) : this._requestTimeoutMs, signal));
    return checkedResponse(result, value => {
      exactRecord(value, "Template detail", ["template", "document_sha256", "format", "models", "unresolved_declarations", "network_used", "loads_weights", ...(includeDocument ? ["document"] : []), ...(exportApi ? ["export"] : [])]);
      validateTemplate(value.template);
      if (value.template.template_id !== id || value.network_used !== exportApi || value.loads_weights !== false) invalid("Template identity or effects differ");
      identifier(value.document_sha256, "Template content hash", SHA256);
      enumValue(value.format, "Template format", new Set(["api", "ui"]));
      integer(value.unresolved_declarations, "Unresolved template declarations", 0, 250000);
      if (!Array.isArray(value.models) || value.models.length > 512) invalid("Too many declared models");
      for (const row of value.models) {
        exactRecord(row, "Template model", ["category", "name", "repository_id", "revision", "filename"]);
        identifier(row.category, "Template model category", /^[a-z_]{1,32}$/u);
        safeRelativeName(row.name, "Template model name"); safeRelativeName(row.filename, "Template model file");
        identifier(row.repository_id, "Template model repository", /^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$/u);
        identifier(row.revision, "Template model revision", /^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$/u);
      }
      if (includeDocument) workflowObject(value.document);
      if (exportApi) {
        const exported = exactRecord(value.export, "Native template export", ["workflow", "workflow_sha256", "template_sha256", "node_schema_sha256", "instance_id", "generation", "serializer", "runtime_identity", "frontend_resources_sha256", "frontend_resource_count", "queued", "loads_weights"]);
        if (exported.template_sha256 !== expectedDocumentSha256 || exported.template_sha256 !== value.document_sha256 || exported.queued !== false || exported.loads_weights !== false || exported.serializer !== "native_comfy_frontend.graphToPrompt") invalid("Native export identity or effects differ");
        identifier(exported.workflow_sha256, "Export hash", SHA256);
        identifier(exported.node_schema_sha256, "Node schema hash", SHA256);
        identifier(exported.instance_id, "Comfy instance ID");
        integer(exported.generation, "Comfy generation", 1, Number.MAX_SAFE_INTEGER);
        identifier(exported.frontend_resources_sha256, "Frontend resources hash", SHA256);
        integer(exported.frontend_resource_count, "Frontend resources", 1, 512);
        const stack = exactRecord(exported.runtime_identity, "Comfy runtime identity", ["core_version", "packages", "source_entry_sha256"]);
        boundedText(stack.core_version, "Comfy core version", 128);
        record(stack.packages, "Comfy packages");
        if (Object.keys(stack.packages).length > 8) invalid("Too many Comfy packages");
        for (const name of ["comfyui-frontend-package", "comfyui-workflow-templates"]) if (!Object.hasOwn(stack.packages, name)) invalid("Required Comfy package identity missing");
        for (const item of Object.values(stack.packages)) {
          exactRecord(item, "Comfy package", ["version", "record_sha256"]);
          boundedText(item.version, "Package version", 128);
          identifier(item.record_sha256, "Package record hash", SHA256);
        }
        exactRecord(stack.source_entry_sha256, "Comfy source entries", ["requirements.txt", "comfyui_version.py", "main.py"]);
        Object.values(stack.source_entry_sha256).forEach(value => identifier(value, "Source entry hash", SHA256));
        workflowObject(exported.workflow);
      }
      return value;
    }, "Template detail response is invalid");
  }

  async compile(plan, { instanceId = null, signal = null } = {}) {
    const selectedInstance = optionalInputIdentifier(instanceId, "instanceId");
    const body = { action: "compile", plan: symbolicPlan(plan) };
    if (selectedInstance !== null) body.instance_id = selectedInstance;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const compiled = exactRecord(value, "Comfy compiled workflow", ["workflow", "report", "instance", "loads_weights", "submits_workflow"]);
      record(compiled.workflow, "Comfy compiled workflow.workflow");
      const report = exactRecord(compiled.report, "Comfy compiled workflow.report", ["schema_version", "node_count", "connection_count", "output_nodes", "id_map", "defaults_applied", "warnings", "schema_source", "loads_weights", "executes_workflow"]);
      if (report.schema_version !== 1 || report.loads_weights !== false || report.executes_workflow !== false || compiled.loads_weights !== false || compiled.submits_workflow !== false) invalid("Comfy compiled workflow effect truth is invalid");
      validateInstance(compiled.instance, "Comfy compiled workflow.instance");
      if (selectedInstance !== null && compiled.instance.instance_id !== selectedInstance) invalid("Comfy compiled workflow instance differs");
      return compiled;
    }, "Comfy workflow compilation response is invalid");
  }

  async submit({ workflow, operationId, idempotencyKey, instanceId = null, inputArtifacts = null, placementPolicy = null, signal = null }) {
    const selectedOperation = inputIdentifier(operationId, "operationId", OPERATION_ID);
    const body = {
      action: "submit",
      ...(placementPolicy === null ? {} : {placement_policy: normalizePlacement(placementPolicy)}),
      workflow: workflowObject(workflow),
      operation_id: selectedOperation,
      idempotency_key: inputText(idempotencyKey, "idempotencyKey", 256)
    };
    const selectedInstance = optionalInputIdentifier(instanceId, "instanceId");
    if (selectedInstance !== null) body.instance_id = selectedInstance;
    if (inputArtifacts !== null) {
      if (!Array.isArray(inputArtifacts) || inputArtifacts.length > MAX_WORKFLOW_NODES) throw new RangeError("inputArtifacts exceeds its item bound");
      inputArtifacts.forEach((item, index) => {
        if (!item || typeof item !== "object" || Array.isArray(item) || Object.keys(item).sort().join() !== "artifact_id,input_name,node_id") throw new TypeError(`inputArtifacts[${index}] fields are invalid`);
        inputIdentifier(item.artifact_id, `inputArtifacts[${index}].artifact_id`, ARTIFACT_ID);
        inputIdentifier(item.node_id, `inputArtifacts[${index}].node_id`, NODE_ID);
        if (!["image", "audio", "file"].includes(item.input_name)) throw new TypeError(`inputArtifacts[${index}].input_name must be image, audio or file`);
      });
      body.input_artifacts = inputArtifacts;
    }
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "Comfy workflow submission", ["operation"]);
      validateOperation(outcome.operation, selectedOperation);
      return outcome;
    }, "Comfy workflow submission response is invalid");
  }

  async history({ afterDocumentId = null, limit = 10, signal = null } = {}) {
    const selectedLimit = inputInteger(limit, "limit", 1, 25);
    const cursor = optionalInputIdentifier(afterDocumentId, "afterDocumentId");
    const body = { action: "history", limit: selectedLimit };
    if (cursor !== null) body.after_document_id = cursor;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, value => {
      const page = exactRecord(value, "Comfy saved runs", ["operations", "next_cursor", "refreshes_runtime"]);
      if (!Array.isArray(page.operations) || page.operations.length > selectedLimit || page.refreshes_runtime !== false) invalid("Comfy saved runs bounds are invalid");
      page.operations.forEach(operation => validateOperation(operation, operation.operation_id));
      if (page.next_cursor !== null) identifier(page.next_cursor, "Comfy saved runs cursor", OPERATION_ID);
      return page;
    }, "Comfy saved runs response is invalid");
  }

  async status(operationId, { refresh = true, signal = null } = {}) {
    const selected = inputIdentifier(operationId, "operationId", OPERATION_ID);
    if (typeof refresh !== "boolean") throw new TypeError("refresh must be boolean");
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions({ action: "status", operation_id: selected, refresh }, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "Comfy workflow status", ["operation"]);
      validateOperation(outcome.operation, selected);
      return outcome;
    }, "Comfy workflow status response is invalid");
  }

  async preview(operationId, { generation = null, signal = null } = {}) {
    const selected = inputIdentifier(operationId, "operationId", OPERATION_ID);
    const expected = optionalInputIdentifier(generation, "generation");
    const body = {action: "preview", operation_id: selected};
    if (expected !== null) body.generation = expected;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, 7000, signal));
    return checkedResponse(result, value => {
      const preview = exactRecord(value, "Comfy sampling preview", ["operation_id", "generation", "state", "reason", "node_id", "progress_fraction", "image"]);
      if (preview.operation_id !== selected || (expected !== null && preview.generation !== expected)) invalid("Comfy preview crossed operation identity");
      identifier(preview.generation, "Comfy preview generation");
      boundedText(preview.state, "Comfy preview state", 64);
      if (!["frame", "no_frame", "busy", "finished", "disconnected"].includes(preview.reason)) invalid("Comfy preview reason is invalid");
      if (preview.node_id !== null) identifier(preview.node_id, "Comfy preview node", NODE_ID);
      if (preview.progress_fraction !== null && (typeof preview.progress_fraction !== "number" || !Number.isFinite(preview.progress_fraction) || preview.progress_fraction < 0 || preview.progress_fraction > 1)) invalid("Comfy preview progress is invalid");
      if (preview.image !== null) {
        const image = exactRecord(preview.image, "Comfy preview image", ["media_type", "base64", "sha256", "width", "height"]);
        if (!["image/png", "image/jpeg"].includes(image.media_type) || typeof image.base64 !== "string" || !image.base64.length || image.base64.length % 4 || image.base64.length > 1398104 || !/^[A-Za-z0-9+/]*={0,2}$/.test(image.base64)) invalid("Comfy preview image is invalid");
        identifier(image.sha256, "Comfy preview digest", SHA256);
        integer(image.width, "Comfy preview width", 1, 2048); integer(image.height, "Comfy preview height", 1, 2048);
        if (image.width * image.height > 1048576 || preview.reason !== "frame") invalid("Comfy preview image exceeds its bounds");
      } else if (preview.reason === "frame") invalid("Comfy preview frame is missing");
      return preview;
    }, "Comfy preview response is invalid");
  }

  async wait(operationId, { timeoutSeconds = 20, pollIntervalSeconds = 2, signal = null } = {}) {
    const selected = inputIdentifier(operationId, "operationId", OPERATION_ID);
    const duration = inputInteger(timeoutSeconds, "timeoutSeconds", 1, 600);
    if (typeof pollIntervalSeconds !== "number" || !Number.isFinite(pollIntervalSeconds) || pollIntervalSeconds < 0.5 || pollIntervalSeconds > 10) throw new RangeError("pollIntervalSeconds must be within [0.5, 10]");
    const interval = pollIntervalSeconds;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions({
      action: "wait", operation_id: selected, timeout_seconds: duration, poll_interval_seconds: interval
    }, duration * 1000 + 5000, signal));
    return checkedResponse(result, value => {
      const outcome = exactRecord(value, "Comfy wait", ["operation", "observation", "reason", "refresh_required", "polls", "elapsed_seconds"]);
      validateOperation(outcome.operation, selected);
      const observed = exactRecord(outcome.observation, "Comfy observation", ["state", "progress_fraction"]);
      if (!["queued", "active", "completed", "failed", "cancelled", "indeterminate"].includes(observed.state)) invalid("Comfy observation state is invalid");
      if (observed.progress_fraction !== null && (typeof observed.progress_fraction !== "number" || !Number.isFinite(observed.progress_fraction) || observed.progress_fraction < 0 || observed.progress_fraction > 1)) invalid("Comfy observed progress is invalid");
      const terminal = ["completed", "failed", "cancelled"].includes(observed.state);
      if (!["terminal", "timeout", "indeterminate"].includes(outcome.reason) || terminal !== (outcome.reason === "terminal") || (outcome.reason === "indeterminate" && observed.state !== "indeterminate")) invalid("Comfy wait reason differs from its observation");
      if (typeof outcome.refresh_required !== "boolean" || (outcome.refresh_required && !terminal)) invalid("Comfy wait collection truth is invalid");
      integer(outcome.polls, "Comfy wait poll count", 0, Math.ceil(duration / interval));
      if (typeof outcome.elapsed_seconds !== "number" || !Number.isFinite(outcome.elapsed_seconds) || outcome.elapsed_seconds < 0) invalid("Comfy wait elapsed time is invalid");
      return outcome;
    }, "Comfy wait response is invalid");
  }

  async events(operationId, { afterCursor = 0, limit = 1000, generation = null, signal = null } = {}) {
    const request = {
      operationId: inputIdentifier(operationId, "operationId", OPERATION_ID),
      afterCursor: inputInteger(afterCursor, "afterCursor", 0, Number.MAX_SAFE_INTEGER),
      limit: inputInteger(limit, "limit", 1, MAX_EVENTS),
      generation: optionalInputIdentifier(generation, "generation")
    };
    const body = { action: "events", operation_id: request.operationId, after_cursor: request.afterCursor, limit: request.limit };
    if (request.generation !== null) body.generation = request.generation;
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(body, this._requestTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "Comfy workflow events", ["event_page"]);
      validateEventPage(outcome.event_page, request);
      return outcome;
    }, "Comfy workflow event response is invalid");
  }

  async cancel(operationId, { signal = null } = {}) {
    const selected = inputIdentifier(operationId, "operationId", OPERATION_ID);
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions({ action: "cancel", operation_id: selected }, this._effectTimeoutMs, signal));
    return checkedResponse(result, (value) => {
      const outcome = exactRecord(value, "Comfy workflow cancellation", ["operation"]);
      validateOperation(outcome.operation, selected);
      return outcome;
    }, "Comfy workflow cancellation response is invalid");
  }

  async queueState(operationIds, { signal = null } = {}) {
    if (!Array.isArray(operationIds) || !operationIds.length || operationIds.length > 25) throw new TypeError("Choose 1 to 25 runs");
    const selected = operationIds.map(id => inputIdentifier(id, "operationId", OPERATION_ID));
    if (new Set(selected).size !== selected.length) throw new TypeError("Run IDs must be distinct");
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions({ action: "queue", operation_ids: selected }, this._effectTimeoutMs, signal));
    return checkedResponse(result, value => {
      const page = exactRecord(value, "Comfy queue", ["entries", "snapshot_count", "mutates_runtime"]);
      if (!Array.isArray(page.entries) || page.entries.length !== selected.length || page.mutates_runtime !== false) invalid("Comfy queue bounds or effects are invalid");
      integer(page.snapshot_count, "Comfy queue snapshot count", 0, selected.length);
      page.entries.forEach((entry, index) => {
        exactRecord(entry, "Comfy queue entry", ["operation_id", "instance_id", "worker_generation", "source_revision", "queue_state"]);
        if (entry.operation_id !== selected[index]) invalid("Comfy queue operation identity differs");
        identifier(entry.instance_id, "Comfy queue instance", INSTANCE_ID);
        integer(entry.worker_generation, "Comfy queue generation", 1);
        integer(entry.source_revision, "Comfy queue revision", 1);
        if (!["pending", "running", "not_queued", "terminal", "unconfirmed"].includes(entry.queue_state)) invalid("Comfy queue state is invalid");
      });
      return page;
    }, "Comfy queue response is invalid");
  }

  async clearPending(operationIds, { signal = null } = {}) {
    return this._controlBatch("clear_pending", operationIds, signal);
  }

  async cancelBatch(operationIds, { signal = null } = {}) {
    return this._controlBatch("cancel_batch", operationIds, signal);
  }

  // Remove ComfyUI's disposable history entries for finished AR-owned runs.
  async forgetHistory(operationIds, { signal = null } = {}) {
    return this._controlBatch("forget_history", operationIds, signal);
  }

  async freeMemory({ instanceId = null, unloadModels = true, freeMemory = true, signal = null } = {}) {
    if (typeof unloadModels !== "boolean" || typeof freeMemory !== "boolean" || (!unloadModels && !freeMemory)) {
      throw new TypeError("Choose unloading models, freeing memory or both");
    }
    const payload = { action: "free_memory", unload_models: unloadModels, free_memory: freeMemory };
    if (instanceId !== null) payload.instance_id = inputIdentifier(instanceId, "instanceId", INSTANCE_ID);
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions(payload, this._effectTimeoutMs, signal));
    return checkedResponse(result, value => {
      const outcome = exactRecord(value, "Comfy memory release",
        ["instance_id", "worker_generation", "requested", "acknowledged", "applied_by", "mutates_runtime"]);
      identifier(outcome.instance_id, "Comfy memory release instance", INSTANCE_ID);
      if (instanceId !== null && outcome.instance_id !== payload.instance_id) invalid("Comfy memory release instance differs");
      integer(outcome.worker_generation, "Comfy memory release generation", 1);
      exactRecord(outcome.requested, "Comfy memory release request", ["unload_models", "free_memory"]);
      if (outcome.requested.unload_models !== unloadModels || outcome.requested.free_memory !== freeMemory ||
          outcome.acknowledged !== true || outcome.applied_by !== "comfy_prompt_worker" || outcome.mutates_runtime !== true) {
        invalid("Comfy memory release truth differs");
      }
      return outcome;
    }, "Comfy memory release response is invalid");
  }

  async _controlBatch(action, operationIds, signal) {
    if (!Array.isArray(operationIds) || !operationIds.length || operationIds.length > 25) throw new TypeError("Choose 1 to 25 runs");
    const selected = operationIds.map(id => inputIdentifier(id, "operationId", OPERATION_ID));
    if (new Set(selected).size !== selected.length) throw new TypeError("Run IDs must be distinct");
    const result = await this._applicationClient.invoke(WORKFLOWS_PATH, requestOptions({ action, operation_ids: selected }, this._effectTimeoutMs, signal));
    return checkedResponse(result, value => {
      const batch = exactRecord(value, "Comfy cancellation batch", ["results"]);
      if (!Array.isArray(batch.results) || batch.results.length !== selected.length) invalid("Comfy cancellation results are incomplete");
      batch.results.forEach((item, index) => {
        const extra = action === "clear_pending" ? ["cleared", "reason"] : action === "forget_history" ? ["forgotten", "reason"] : [];
        exactRecord(item, "Comfy cancellation result", ["operation_id", "operation", "error", ...extra]);
        if (action === "forget_history") {
          if (typeof item.forgotten !== "boolean" || !["forgotten", "not_finished", "cleanup_pending", "no_prompt", "instance_unavailable", "process_replaced", "not_present", "failed"].includes(item.reason)) invalid("Comfy history cleanup outcome is invalid");
          if (item.forgotten !== (item.reason === "forgotten") || (item.reason === "failed") !== (item.error !== null)) invalid("Comfy history cleanup truth differs");
        }
        if (action === "clear_pending") {
          if (typeof item.cleared !== "boolean" || !["cleared", "not_pending", "already_terminal", "started_before_delete", "failed"].includes(item.reason)) invalid("Comfy pending deletion outcome is invalid");
          if (item.cleared !== (item.reason === "cleared") || (item.cleared && item.operation?.state !== "cancelled") || (item.reason === "failed") !== (item.error !== null)) invalid("Comfy pending deletion truth differs");
        }
        if (item.operation_id !== selected[index]) invalid("Comfy cancellation identity differs");
        if (item.error === null) validateOperation(item.operation, item.operation_id);
        else {
          if (item.operation !== null) invalid("Failed cancellation cannot claim an operation result");
          exactRecord(item.error, "Comfy cancellation error", ["code", "message", "status"]);
          identifier(item.error.code, "Comfy cancellation error code", CODE);
          boundedText(item.error.message, "Comfy cancellation message", 1024);
          integer(item.error.status, "Comfy cancellation status", 400, 599);
        }
      });
      return batch;
    }, "Comfy cancellation batch response is invalid");
  }
}
