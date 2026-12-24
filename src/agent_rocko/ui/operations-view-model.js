"use strict";

const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const MAILBOX_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const PROVIDER_ID = /^[a-z][a-z0-9._-]{0,127}$/;
const SAFE_CODE = /^[a-z][a-z0-9_.-]{0,127}$/;
const LOG_IDENTIFIER = /^[a-z0-9][a-z0-9._-]{0,127}$/;
const LOG_EVENT_ID = /^log-[0-9a-f]{32}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const TEXT_ENCODER = new TextEncoder();

const PHASES = Object.freeze([
  "validate", "dry_run", "submit", "admit", "start", "progress",
  "persist", "verify", "review", "complete", "cancel", "fail",
  "recover", "drain", "unload", "cleanup"
]);
const PHASE_SET = new Set(PHASES);
const OPERATION_MODES = new Set(["immediate", "job", "streaming"]);
const OPERATION_STATES = new Set([
  "queued", "active", "paused", "cancel_requested", "completed", "failed",
  "cancelled", "indeterminate"
]);
const JOB_STATES = new Set([
  "pending", "admitted", "running", "waiting_children", "verifying", "reviewing",
  "cancel_requested", "completed", "failed", "cancelled", "indeterminate"
]);
const STEP_STATES = new Set([
  "pending", "in_progress", "completed", "failed", "not_applicable", "unknown"
]);
const TRUTH_STATES = new Set(["known", "unknown", "indeterminate", "not_applicable"]);
const AVAILABILITY_STATES = new Set(["available", "partial", "unavailable"]);
const FRESHNESS_STATES = new Set(["fresh", "stale", "unknown"]);
const COMPLETENESS_STATES = new Set(["complete", "partial", "unknown"]);
const COMPONENT_STATES = new Set([
  "absent", "installing", "installed", "disabled", "update_available",
  "updating", "failed", "removing"
]);
const WORKER_STATES = new Set([
  "reserved", "process_live", "ready", "loading", "loaded", "busy",
  "draining", "unloading", "stopping", "stopped", "degraded",
  "quarantined", "failed"
]);
const RESOURCE_STATES = new Set([
  "active", "cleanup_required", "released", "expired", "revoked"
]);
const LOG_LEVELS = new Set(["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]);
const CORRELATION_FIELDS = new Set([
  "request_id", "operation_id", "session_id", "capsule_id", "worker_id",
  "job_id", "artifact_id", "capability_id", "component_id"
]);
const MESSAGE_TYPES = new Set([
  "assignment", "status", "question", "artifact", "evidence", "blocker",
  "proposal", "completion", "control"
]);
const MESSAGE_VISIBILITY = new Set([
  "private", "resource_metadata", "summary", "read", "collaborative",
  "delegated_control"
]);
const MESSAGE_STATES = new Set([
  "queued", "delivered", "acknowledged", "rejected", "expired", "cancelled"
]);
const SERVICE_IDS = new Set(["agent_rocko", "tq", "omni", "tts", "video_maker"]);

export const OPERATIONS_SUPPLEMENTAL_PROVIDERS = Object.freeze([
  "global-resources", "model-routes", "optional-components", "private-workers"
]);
const SUPPLEMENTAL_PROVIDER_SET = new Set(OPERATIONS_SUPPLEMENTAL_PROVIDERS);

export const OPERATIONS_VIEW_LIMITS = Object.freeze({
  maxOperationEvents: 100,
  maxJobs: 4096,
  maxOutputArtifactsPerJob: 4096,
  maxSupplementalItems: 99,
  maxLogs: 50,
  maxInboxMessages: 100,
  maxMailboxBytes: 262144,
  maxMessageBytes: 32768,
  maxArtifactRefsPerMessage: 128,
  maxVramDevices: 256,
  maxJsonDepth: 32,
  maxJsonNodes: 65536
});

const OPERATION_FIELDS = Object.freeze([
  "schema_version", "generation", "operation_id", "owner_id", "source_authority",
  "source_revision", "mode", "state", "phase", "lifecycle", "jobs",
  "idempotency_key", "donor_provenance", "final_receipt", "failure",
  "created_at_ns", "updated_at_ns", "event_cursor"
]);
const JOB_FIELDS = Object.freeze([
  "schema_version", "job_id", "operation_id", "owner_id", "source_authority",
  "source_revision", "state", "phase", "attempt", "progress", "timeout_truth",
  "cancellation_truth", "cleanup_truth", "resource_request", "output_artifact_ids",
  "donor_provenance", "failure", "updated_at_ns"
]);
const EVENT_FIELDS = Object.freeze([
  "schema_version", "generation", "event_id", "operation_id", "job_id", "cursor",
  "event_type", "phase", "occurred_at_ns", "causation_id", "correlation_id",
  "payload", "source_authority", "source_event_hash"
]);

export class OperationsViewModelError extends Error {
  constructor(message) {
    super(message);
    this.name = "OperationsViewModelError";
  }
}

function fail(message) {
  throw new OperationsViewModelError(message);
}

function plainObject(value, field) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    fail(`${field} must be an object`);
  }
  return value;
}

function exactFields(value, fields, field) {
  const object = plainObject(value, field);
  const actual = Object.keys(object).sort();
  const expected = fields.slice().sort();
  if (actual.length !== expected.length || actual.some((key, index) => key !== expected[index])) {
    fail(`${field} fields are invalid`);
  }
  return object;
}

function oneOf(value, allowed, field) {
  if (!allowed.has(value)) fail(`${field} is unsupported`);
  return value;
}

function safeInteger(value, field, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    fail(`${field} must be a safe integer within [${minimum}, ${maximum}]`);
  }
  return value;
}

function boundedInteger(value, field, minimum = 0, maximum = Number.MAX_VALUE) {
  if (!Number.isInteger(value) || !Number.isFinite(value) || value < minimum || value > maximum) {
    fail(`${field} must be an integer within [${minimum}, ${maximum}]`);
  }
  return value;
}

function timestamp(value, field, { allowZero = false } = {}) {
  return boundedInteger(value, field, allowZero ? 0 : 1);
}

function identifier(value, field) {
  if (typeof value !== "string" || !OPAQUE_ID.test(value)) {
    fail(`${field} must be a bounded opaque identifier`);
  }
  return value;
}

function optionalIdentifier(value, field) {
  return value === null ? null : identifier(value, field);
}

function mailboxIdentifier(value, field) {
  if (typeof value !== "string" || !MAILBOX_ID.test(value)) {
    fail(`${field} must be a bounded mailbox identifier`);
  }
  return value;
}

function providerIdentifier(value, field) {
  if (typeof value !== "string" || !PROVIDER_ID.test(value)) {
    fail(`${field} must be a bounded provider identifier`);
  }
  return value;
}

function boolean(value, field) {
  if (typeof value !== "boolean") fail(`${field} must be boolean`);
  return value;
}

function boundedText(value, field, maximumBytes, { nonempty = true, controlFree = false } = {}) {
  if (
    typeof value !== "string" ||
    (nonempty && value.length === 0) ||
    TEXT_ENCODER.encode(value).byteLength > maximumBytes ||
    (controlFree && /[\u0000-\u001f\u007f-\u009f]/u.test(value))
  ) {
    fail(`${field} must be bounded${controlFree ? " control-free" : ""} text`);
  }
  return value;
}

function safeCode(value, field, { optional = false } = {}) {
  if (optional && value === null) return null;
  if (typeof value !== "string" || !SAFE_CODE.test(value)) {
    fail(`${field} must be a stable safe code`);
  }
  return value;
}

function validateJsonValue(value, field) {
  const state = { nodes: 0, ancestors: new Set() };
  const visit = (item, path, depth) => {
    state.nodes += 1;
    if (state.nodes > OPERATIONS_VIEW_LIMITS.maxJsonNodes) fail(`${field} exceeds its JSON node bound`);
    if (depth > OPERATIONS_VIEW_LIMITS.maxJsonDepth) fail(`${field} exceeds its JSON depth bound`);
    if (item === null || typeof item === "boolean") return;
    if (typeof item === "number") {
      if (!Number.isFinite(item)) fail(`${path} must be finite JSON`);
      return;
    }
    if (typeof item === "string") {
      if (TEXT_ENCODER.encode(item).byteLength > 1024 * 1024) fail(`${path} exceeds its text bound`);
      return;
    }
    if (typeof item !== "object") fail(`${path} must be JSON`);
    if (state.ancestors.has(item)) fail(`${path} must not contain a cycle`);
    state.ancestors.add(item);
    if (Array.isArray(item)) {
      if (item.length > OPERATIONS_VIEW_LIMITS.maxJsonNodes) fail(`${path} exceeds its array bound`);
      item.forEach((child, index) => visit(child, `${path}[${index}]`, depth + 1));
    } else {
      const keys = Object.keys(item);
      if (keys.length > 4096) fail(`${path} exceeds its object-field bound`);
      for (const key of keys) {
        boundedText(key, `${path} key`, 4096, { nonempty: false, controlFree: true });
        visit(item[key], `${path}.${key}`, depth + 1);
      }
    }
    state.ancestors.delete(item);
  };
  visit(value, field, 0);
  return value;
}

function jsonObject(value, field) {
  plainObject(value, field);
  validateJsonValue(value, field);
  return value;
}

function validateProductError(value, field) {
  const error = exactFields(
    value,
    ["code", "message", "retryable", "truth_state", "context_id", "details"],
    field
  );
  safeCode(error.code, `${field}.code`);
  boundedText(error.message, `${field}.message`, 2048);
  boolean(error.retryable, `${field}.retryable`);
  oneOf(error.truth_state, TRUTH_STATES, `${field}.truth_state`);
  optionalIdentifier(error.context_id, `${field}.context_id`);
  if (error.details !== null) jsonObject(error.details, `${field}.details`);
  return error;
}

function validateLifecycle(value) {
  if (!Array.isArray(value) || value.length !== PHASES.length) {
    fail("operation.lifecycle must contain the full canonical phase order");
  }
  value.forEach((raw, index) => {
    const step = exactFields(
      raw,
      ["phase", "state", "observed_at_ns", "reason_code"],
      `operation.lifecycle[${index}]`
    );
    if (step.phase !== PHASES[index]) fail("operation.lifecycle phase order is invalid");
    oneOf(step.state, STEP_STATES, `operation.lifecycle[${index}].state`);
    if (step.observed_at_ns !== null) timestamp(step.observed_at_ns, `operation.lifecycle[${index}].observed_at_ns`);
    safeCode(step.reason_code, `operation.lifecycle[${index}].reason_code`, { optional: true });
  });
  return value;
}

function validateProductJob(value, operationId = null, field = "job") {
  const job = exactFields(value, JOB_FIELDS, field);
  if (job.schema_version !== 1) fail(`${field}.schema_version is unsupported`);
  identifier(job.job_id, `${field}.job_id`);
  identifier(job.operation_id, `${field}.operation_id`);
  if (operationId !== null && job.operation_id !== operationId) fail(`${field} crossed operation identity`);
  identifier(job.owner_id, `${field}.owner_id`);
  identifier(job.source_authority, `${field}.source_authority`);
  safeInteger(job.source_revision, `${field}.source_revision`, 1);
  oneOf(job.state, JOB_STATES, `${field}.state`);
  oneOf(job.phase, PHASE_SET, `${field}.phase`);
  safeInteger(job.attempt, `${field}.attempt`);
  const progress = exactFields(job.progress, ["truth", "fraction"], `${field}.progress`);
  oneOf(progress.truth, TRUTH_STATES, `${field}.progress.truth`);
  if (progress.fraction !== null && (
    typeof progress.fraction !== "number" || !Number.isFinite(progress.fraction) ||
    progress.fraction < 0 || progress.fraction > 1
  )) fail(`${field}.progress.fraction must be null or a finite fraction`);
  if ((progress.fraction === null) === (progress.truth === "known")) {
    fail(`${field}.progress truth and fraction are inconsistent`);
  }
  oneOf(job.timeout_truth, TRUTH_STATES, `${field}.timeout_truth`);
  oneOf(job.cancellation_truth, TRUTH_STATES, `${field}.cancellation_truth`);
  oneOf(job.cleanup_truth, TRUTH_STATES, `${field}.cleanup_truth`);
  jsonObject(job.resource_request, `${field}.resource_request`);
  if (!Array.isArray(job.output_artifact_ids) || job.output_artifact_ids.length > OPERATIONS_VIEW_LIMITS.maxOutputArtifactsPerJob) {
    fail(`${field}.output_artifact_ids exceeds its browser bound`);
  }
  const outputIds = new Set();
  job.output_artifact_ids.forEach((item, index) => {
    identifier(item, `${field}.output_artifact_ids[${index}]`);
    if (outputIds.has(item)) fail(`${field}.output_artifact_ids must be unique`);
    outputIds.add(item);
  });
  jsonObject(job.donor_provenance, `${field}.donor_provenance`);
  if (job.failure !== null) validateProductError(job.failure, `${field}.failure`);
  timestamp(job.updated_at_ns, `${field}.updated_at_ns`);
  return job;
}

export function validateProductOperationSnapshot(value, { operationId = null } = {}) {
  const operation = exactFields(value, OPERATION_FIELDS, "operation snapshot");
  if (operation.schema_version !== 1) fail("operation.schema_version is unsupported");
  identifier(operation.generation, "operation.generation");
  identifier(operation.operation_id, "operation.operation_id");
  if (operationId !== null && identifier(operationId, "expected operation_id") !== operation.operation_id) {
    fail("operation response crossed operation identity");
  }
  identifier(operation.owner_id, "operation.owner_id");
  identifier(operation.source_authority, "operation.source_authority");
  safeInteger(operation.source_revision, "operation.source_revision", 1);
  oneOf(operation.mode, OPERATION_MODES, "operation.mode");
  oneOf(operation.state, OPERATION_STATES, "operation.state");
  oneOf(operation.phase, PHASE_SET, "operation.phase");
  validateLifecycle(operation.lifecycle);
  if (!Array.isArray(operation.jobs) || operation.jobs.length > OPERATIONS_VIEW_LIMITS.maxJobs) {
    fail("operation.jobs exceeds its browser bound");
  }
  const jobIds = new Set();
  operation.jobs.forEach((raw, index) => {
    const job = validateProductJob(raw, operation.operation_id, `operation.jobs[${index}]`);
    if (jobIds.has(job.job_id)) fail("operation job identities must be unique");
    jobIds.add(job.job_id);
  });
  if (operation.idempotency_key !== null) {
    boundedText(operation.idempotency_key, "operation.idempotency_key", 256, { controlFree: true });
  }
  jsonObject(operation.donor_provenance, "operation.donor_provenance");
  if (operation.final_receipt !== null) jsonObject(operation.final_receipt, "operation.final_receipt");
  if (operation.failure !== null) validateProductError(operation.failure, "operation.failure");
  timestamp(operation.created_at_ns, "operation.created_at_ns");
  timestamp(operation.updated_at_ns, "operation.updated_at_ns");
  if (operation.updated_at_ns < operation.created_at_ns) fail("operation updated_at_ns precedes created_at_ns");
  safeInteger(operation.event_cursor, "operation.event_cursor");
  return operation;
}

function validateProductEvent(value, expected, index) {
  const field = `event_page.events[${index}]`;
  const event = exactFields(value, EVENT_FIELDS, field);
  if (event.schema_version !== 1) fail(`${field}.schema_version is unsupported`);
  identifier(event.generation, `${field}.generation`);
  identifier(event.event_id, `${field}.event_id`);
  identifier(event.operation_id, `${field}.operation_id`);
  if (event.generation !== expected.generation || event.operation_id !== expected.operationId) {
    fail(`${field} crossed operation generation or identity`);
  }
  optionalIdentifier(event.job_id, `${field}.job_id`);
  safeInteger(event.cursor, `${field}.cursor`, 1);
  safeCode(event.event_type, `${field}.event_type`);
  oneOf(event.phase, PHASE_SET, `${field}.phase`);
  timestamp(event.occurred_at_ns, `${field}.occurred_at_ns`);
  optionalIdentifier(event.causation_id, `${field}.causation_id`);
  identifier(event.correlation_id, `${field}.correlation_id`);
  jsonObject(event.payload, `${field}.payload`);
  identifier(event.source_authority, `${field}.source_authority`);
  if (typeof event.source_event_hash !== "string" || !SHA256.test(event.source_event_hash)) {
    fail(`${field}.source_event_hash must be lowercase SHA-256`);
  }
  return event;
}

export function validateProductEventPage(
  value,
  { operationId = null, afterCursor = null, limit = OPERATIONS_VIEW_LIMITS.maxOperationEvents,
    generation = null, snapshot = null } = {}
) {
  safeInteger(limit, "event page request limit", 1, OPERATIONS_VIEW_LIMITS.maxOperationEvents);
  if (afterCursor !== null) safeInteger(afterCursor, "event page requested after_cursor");
  if (generation !== null) identifier(generation, "event page requested generation");
  const page = exactFields(
    value,
    ["generation", "operation_id", "after_cursor", "next_cursor", "has_more", "events", "replacement_snapshot"],
    "event page"
  );
  identifier(page.generation, "event_page.generation");
  identifier(page.operation_id, "event_page.operation_id");
  if (operationId !== null && page.operation_id !== operationId) fail("event page crossed operation identity");
  safeInteger(page.after_cursor, "event_page.after_cursor");
  safeInteger(page.next_cursor, "event_page.next_cursor");
  boolean(page.has_more, "event_page.has_more");
  if (!Array.isArray(page.events) || page.events.length > limit) fail("event page exceeds its requested browser bound");
  const replacement = page.replacement_snapshot === null
    ? null
    : validateProductOperationSnapshot(page.replacement_snapshot, { operationId: page.operation_id });
  if (replacement !== null) {
    if (page.events.length !== 0 || page.after_cursor !== 0 || page.next_cursor !== 0 || !page.has_more) {
      fail("replacement event page reset semantics are invalid");
    }
    if (replacement.generation !== page.generation) fail("replacement snapshot crossed generation");
    if (generation === null || generation === page.generation) fail("replacement snapshot lacks a changed requested generation");
  } else {
    if (afterCursor !== null && page.after_cursor !== afterCursor) fail("event page crossed the requested cursor");
    if (generation !== null && page.generation !== generation) fail("event page changed generation without replacement truth");
  }
  page.events.forEach((raw, index) => {
    const event = validateProductEvent(raw, {
      generation: page.generation,
      operationId: page.operation_id
    }, index);
    if (event.cursor !== page.after_cursor + index + 1) fail("event page cursor continuity failed");
  });
  const expectedNext = page.events.at(-1)?.cursor ?? page.after_cursor;
  if (page.next_cursor !== expectedNext) fail("event page next_cursor differs from its tail");
  if (snapshot !== null) {
    validateProductOperationSnapshot(snapshot, { operationId: page.operation_id });
    if (replacement === null && snapshot.generation !== page.generation) {
      fail("operation snapshot and event page crossed generation");
    }
  }
  return page;
}

export function validateOperationReadResult(
  value,
  { operationId = null, afterCursor = 0, limit = OPERATIONS_VIEW_LIMITS.maxOperationEvents,
    generation = null } = {}
) {
  if (operationId !== null) identifier(operationId, "operationId");
  safeInteger(afterCursor, "afterCursor");
  safeInteger(limit, "limit", 1, OPERATIONS_VIEW_LIMITS.maxOperationEvents);
  if (generation !== null) identifier(generation, "generation");
  const result = exactFields(value, ["snapshot", "event_page"], "operation read result");
  const snapshot = validateProductOperationSnapshot(result.snapshot, { operationId });
  validateProductEventPage(result.event_page, {
    operationId: snapshot.operation_id,
    afterCursor,
    limit,
    generation,
    snapshot
  });
  return result;
}

function validateHealth(value, providerId) {
  const health = exactFields(
    value,
    ["provider_id", "state", "freshness", "completeness", "observed_at_ns", "safe_error_code"],
    "supplemental health"
  );
  if (providerIdentifier(health.provider_id, "health.provider_id") !== providerId) fail("health crossed provider identity");
  oneOf(health.state, AVAILABILITY_STATES, "health.state");
  oneOf(health.freshness, FRESHNESS_STATES, "health.freshness");
  oneOf(health.completeness, COMPLETENESS_STATES, "health.completeness");
  timestamp(health.observed_at_ns, "health.observed_at_ns");
  if (health.state === "available") {
    if (health.safe_error_code !== null) fail("available health cannot carry an error");
  } else {
    safeCode(health.safe_error_code, "health.safe_error_code");
  }
  if (health.state === "unavailable" && (health.freshness !== "unknown" || health.completeness !== "unknown")) {
    fail("unavailable health must preserve unknown freshness and completeness");
  }
  return health;
}

function changeToken(value, field, { optional = true } = {}) {
  if (optional && value === null) return null;
  return boundedText(value, field, 256, { controlFree: true });
}

function optionalCoordinate(value, field, validator) {
  return value === null ? null : validator(value, field);
}

function itemIdentity(prefix, sourceId, itemId, field) {
  const direct = `${prefix}:${sourceId}`;
  if (OPAQUE_ID.test(direct)) {
    if (itemId !== direct) fail(`${field} differs from its source identity`);
  } else if (!new RegExp(`^${prefix}-sha256:[0-9a-f]{64}$`).test(itemId)) {
    fail(`${field} is not a bounded derived source identity`);
  }
}

function validateSupplementalItem(raw, providerId, index) {
  const field = `supplemental.section.items[${index}]`;
  const base = plainObject(raw, field);
  if (base.schema_version !== 1) fail(`${field}.schema_version is unsupported`);
  identifier(base.item_id, `${field}.item_id`);
  if (providerId === "private-workers") {
    const item = exactFields(base, [
      "schema_version", "item_id", "entity_kind", "worker_id", "component_id",
      "capability_id", "operation_id", "state", "generation", "updated_at_ns",
      "warm_policy", "supports_load", "supports_unload", "supports_cancel",
      "cleanup_verified", "has_failure"
    ], field);
    if (item.entity_kind !== "private_worker") fail(`${field}.entity_kind is invalid`);
    for (const name of ["worker_id", "component_id", "capability_id", "operation_id", "warm_policy"]) identifier(item[name], `${field}.${name}`);
    if (item.item_id !== item.worker_id) fail(`${field}.item_id differs from worker_id`);
    oneOf(item.state, WORKER_STATES, `${field}.state`);
    safeInteger(item.generation, `${field}.generation`, 1);
    timestamp(item.updated_at_ns, `${field}.updated_at_ns`);
    for (const name of ["supports_load", "supports_unload", "supports_cancel", "cleanup_verified", "has_failure"]) boolean(item[name], `${field}.${name}`);
    return item;
  }
  if (providerId === "optional-components") {
    const item = exactFields(base, [
      "schema_version", "item_id", "entity_kind", "component_id", "component_kind",
      "state", "installed", "update_available", "has_failure",
      "shared_dependency_group_count"
    ], field);
    if (item.entity_kind !== "optional_component") fail(`${field}.entity_kind is invalid`);
    identifier(item.component_id, `${field}.component_id`);
    oneOf(item.component_kind, new Set(["component", "shared_dependency_group"]), `${field}.component_kind`);
    itemIdentity(item.component_kind === "component" ? "component" : "dependency-group", item.component_id, item.item_id, `${field}.item_id`);
    oneOf(item.state, COMPONENT_STATES, `${field}.state`);
    for (const name of ["installed", "update_available", "has_failure"]) boolean(item[name], `${field}.${name}`);
    if (item.installed !== new Set(["installed", "update_available"]).has(item.state) ||
        item.update_available !== (item.state === "update_available") ||
        item.has_failure !== (item.state === "failed")) fail(`${field} state flags are inconsistent`);
    safeInteger(item.shared_dependency_group_count, `${field}.shared_dependency_group_count`);
    return item;
  }
  if (providerId === "model-routes") {
    const item = exactFields(base, [
      "schema_version", "item_id", "entity_kind", "role", "provider_id", "model",
      "privacy", "remote_endpoint"
    ], field);
    if (item.entity_kind !== "model_route") fail(`${field}.entity_kind is invalid`);
    oneOf(item.role, new Set(["worker", "reviewer"]), `${field}.role`);
    if (item.item_id !== `model-route:${item.role}`) fail(`${field}.item_id differs from role`);
    identifier(item.provider_id, `${field}.provider_id`);
    boundedText(item.model, `${field}.model`, 512, { controlFree: true });
    oneOf(item.privacy, new Set(["local_only", "remote_allowed"]), `${field}.privacy`);
    boolean(item.remote_endpoint, `${field}.remote_endpoint`);
    if (item.privacy === "local_only" && item.remote_endpoint) fail(`${field} local-only route cannot be remote`);
    return item;
  }
  if (providerId === "global-resources") {
    if (base.entity_kind === "resource_broker") {
      const item = exactFields(base, [
        "schema_version", "item_id", "entity_kind", "broker_id", "revision",
        "active_count", "cleanup_required_count", "active_process_count",
        "active_activity_count", "provider_quota_count",
        "provider_quota_reservation_count"
      ], field);
      if (item.item_id !== "resource-broker") fail(`${field}.item_id is invalid`);
      identifier(item.broker_id, `${field}.broker_id`);
      for (const name of ["revision", "active_count", "cleanup_required_count", "active_process_count", "active_activity_count", "provider_quota_count", "provider_quota_reservation_count"]) safeInteger(item[name], `${field}.${name}`);
      return item;
    }
    if (base.entity_kind === "resource_lease") {
      const item = exactFields(base, [
        "schema_version", "item_id", "entity_kind", "lease_id", "operation_id",
        "workload_id", "workload_kind", "admission_class", "state",
        "broker_revision", "expires_at_ns", "preemptible"
      ], field);
      for (const name of ["lease_id", "operation_id", "workload_id", "workload_kind", "admission_class"]) identifier(item[name], `${field}.${name}`);
      itemIdentity("resource-lease", item.lease_id, item.item_id, `${field}.item_id`);
      oneOf(item.state, RESOURCE_STATES, `${field}.state`);
      safeInteger(item.broker_revision, `${field}.broker_revision`, 1);
      timestamp(item.expires_at_ns, `${field}.expires_at_ns`);
      boolean(item.preemptible, `${field}.preemptible`);
      return item;
    }
    fail(`${field}.entity_kind is invalid`);
  }
  fail("supplemental provider is unsupported by Operations");
}

function validateWatermark(value, section, items) {
  const watermark = exactFields(value, [
    "provider_id", "page", "generation", "revision", "sequence", "change_token", "items"
  ], "supplemental watermark");
  if (providerIdentifier(watermark.provider_id, "watermark.provider_id") !== section.provider_id) fail("watermark crossed provider identity");
  const page = exactFields(watermark.page, ["after", "next", "has_more"], "supplemental watermark page");
  if (optionalIdentifier(page.after, "watermark.page.after") !== section.page.after_item_id ||
      optionalIdentifier(page.next, "watermark.page.next") !== section.page.next_item_id ||
      boolean(page.has_more, "watermark.page.has_more") !== section.page.has_more) fail("watermark crossed page cursor truth");
  optionalCoordinate(watermark.generation, "watermark.generation", identifier);
  optionalCoordinate(watermark.revision, "watermark.revision", safeInteger);
  optionalCoordinate(watermark.sequence, "watermark.sequence", safeInteger);
  changeToken(watermark.change_token, "watermark.change_token");
  if (!Array.isArray(watermark.items) || watermark.items.length !== items.length) fail("watermark item count differs from the supplemental rows");
  watermark.items.forEach((raw, index) => {
    const coordinate = exactFields(raw, ["item_id", "generation", "revision", "sequence", "change_token"], `watermark.items[${index}]`);
    if (identifier(coordinate.item_id, `watermark.items[${index}].item_id`) !== items[index].item_id) fail("watermark crossed item identity");
    optionalCoordinate(coordinate.generation, `watermark.items[${index}].generation`, identifier);
    optionalCoordinate(coordinate.revision, `watermark.items[${index}].revision`, safeInteger);
    optionalCoordinate(coordinate.sequence, `watermark.items[${index}].sequence`, safeInteger);
    changeToken(coordinate.change_token, `watermark.items[${index}].change_token`);
    if ([coordinate.generation, coordinate.revision, coordinate.sequence, coordinate.change_token].every((item) => item === null)) fail("item watermark lacks a source-native coordinate");
    const item = items[index];
    if (section.provider_id === "private-workers" && (
      coordinate.generation !== null || coordinate.revision !== item.generation ||
      coordinate.sequence !== null || coordinate.change_token === null
    )) fail("private-worker watermark crossed its generation");
    if (section.provider_id === "optional-components" && (
      coordinate.generation !== null || coordinate.revision !== watermark.revision ||
      coordinate.sequence !== null || coordinate.change_token === null
    )) fail("optional-component watermark crossed its revision");
    if (section.provider_id === "model-routes" && (
      coordinate.generation !== null || coordinate.revision !== null ||
      coordinate.sequence !== null || coordinate.change_token !== watermark.change_token
    )) fail("model-route watermark crossed its change token");
    if (section.provider_id === "global-resources") {
      const expectedRevision = item.entity_kind === "resource_broker" ? item.revision : item.broker_revision;
      if (coordinate.generation !== null || coordinate.revision !== expectedRevision || coordinate.sequence !== null) fail("global-resource watermark crossed its broker revision");
    }
  });
  return watermark;
}

export function validateOperationsSupplementalSnapshot(
  value,
  { providerId, afterItemId = null, limit = 25 } = {}
) {
  if (!SUPPLEMENTAL_PROVIDER_SET.has(providerId)) fail("supplemental provider is unsupported by Operations");
  optionalIdentifier(afterItemId, "afterItemId");
  safeInteger(limit, "supplemental limit", 1, OPERATIONS_VIEW_LIMITS.maxSupplementalItems);
  const snapshot = exactFields(
    value,
    ["schema_version", "collection_started_at_ns", "collection_completed_at_ns", "section"],
    "supplemental snapshot"
  );
  if (snapshot.schema_version !== 1) fail("supplemental snapshot schema_version is unsupported");
  timestamp(snapshot.collection_started_at_ns, "supplemental.collection_started_at_ns");
  timestamp(snapshot.collection_completed_at_ns, "supplemental.collection_completed_at_ns");
  if (snapshot.collection_completed_at_ns < snapshot.collection_started_at_ns) fail("supplemental collection interval is reversed");
  const section = exactFields(snapshot.section, [
    "provider_id", "page", "items", "omitted_item_count", "health", "watermark"
  ], "supplemental section");
  if (providerIdentifier(section.provider_id, "supplemental.provider_id") !== providerId) fail("supplemental response crossed provider identity");
  const page = exactFields(section.page, ["after_item_id", "next_item_id", "requested_limit", "has_more"], "supplemental page");
  optionalIdentifier(page.after_item_id, "supplemental.page.after_item_id");
  optionalIdentifier(page.next_item_id, "supplemental.page.next_item_id");
  if (page.after_item_id !== afterItemId) fail("supplemental response crossed the requested cursor");
  if (safeInteger(page.requested_limit, "supplemental.page.requested_limit", 1, OPERATIONS_VIEW_LIMITS.maxSupplementalItems) !== limit) fail("supplemental response crossed the requested limit");
  boolean(page.has_more, "supplemental.page.has_more");
  if (!Array.isArray(section.items) || section.items.length > limit) fail("supplemental items exceed their requested bound");
  const items = section.items.map((item, index) => validateSupplementalItem(item, providerId, index));
  items.forEach((item, index) => {
    if (index > 0 && items[index - 1].item_id >= item.item_id) fail("supplemental rows are not strictly ordered");
    if (afterItemId !== null && item.item_id <= afterItemId) fail("supplemental row does not follow its cursor");
  });
  const omitted = safeInteger(section.omitted_item_count, "supplemental.omitted_item_count");
  if (items.length + omitted > limit) fail("supplemental attempts exceed their requested bound");
  const expectedNext = items.at(-1)?.item_id ?? afterItemId;
  if (page.next_item_id !== expectedNext) fail("supplemental next cursor differs from its page tail");
  if (page.has_more && page.next_item_id === null) fail("continuing supplemental page requires a cursor");
  const health = validateHealth(section.health, providerId);
  if (page.has_more && health.completeness !== "partial") fail("continuing supplemental page cannot be complete");
  if (omitted > 0 && health.state === "available") fail("supplemental omissions cannot be reported available");
  validateWatermark(section.watermark, section, items);
  return snapshot;
}

export function validateHostResources(value) {
  const host = plainObject(value, "host resources");
  const validateOptionalHostFields = (obj) => {
    if ("linux_distro" in obj && obj.linux_distro !== null) {
      if (typeof obj.linux_distro === "string") {
        boundedText(obj.linux_distro, "host.linux_distro", 128);
      } else {
        const distro = plainObject(obj.linux_distro, "host.linux_distro");
        if (distro.name !== undefined && distro.name !== null) {
          boundedText(distro.name, "host.linux_distro.name", 128);
        }
        if (distro.source !== undefined && distro.source !== null) {
          boundedText(distro.source, "host.linux_distro.source", 128);
        }
        if (distro.state !== undefined && distro.state !== null) {
          boundedText(distro.state, "host.linux_distro.state", 64);
        }
      }
    }
    if ("state_filesystem_free_bytes" in obj && obj.state_filesystem_free_bytes !== null) {
      boundedInteger(obj.state_filesystem_free_bytes, "host.state_filesystem_free_bytes", 0, 1e18);
    }
  };
  const optionalHostFields = ["linux_distro", "state_filesystem_free_bytes"].filter((key) => key in host);
  if (host.state === "unavailable") {
    exactFields(host, ["state", "freshness", ...optionalHostFields], "host resources");
    if (host.freshness !== "unknown") fail("unavailable host resources must have unknown freshness");
    validateOptionalHostFields(host);
    return host;
  }
  const available = exactFields(host, [
    "state", "freshness", "observed_at_ns", "logical_cpu_count", "ram_total_bytes",
    "ram_available_bytes", "process_count", "disk_read_bytes_cumulative",
    "disk_write_bytes_cumulative", "network_receive_bytes_cumulative",
    "network_send_bytes_cumulative", "vram_used_bytes_by_device",
    ...optionalHostFields
  ], "host resources");
  validateOptionalHostFields(available);
  if (available.state !== "available" || available.freshness !== "fresh") fail("host resource availability truth is invalid");
  timestamp(available.observed_at_ns, "host.observed_at_ns");
  boundedInteger(available.logical_cpu_count, "host.logical_cpu_count", 1, 65536);
  for (const name of ["ram_total_bytes", "ram_available_bytes", "process_count", "disk_read_bytes_cumulative", "disk_write_bytes_cumulative", "network_receive_bytes_cumulative", "network_send_bytes_cumulative"]) boundedInteger(available[name], `host.${name}`, 0, 1e18);
  if (available.ram_available_bytes > available.ram_total_bytes) fail("host available RAM exceeds total RAM");
  const vram = plainObject(available.vram_used_bytes_by_device, "host.vram_used_bytes_by_device");
  const devices = Object.keys(vram);
  if (devices.length > OPERATIONS_VIEW_LIMITS.maxVramDevices) fail("host VRAM devices exceed the browser bound");
  for (const device of devices) {
    boundedText(device, "host VRAM device identity", 1024);
    if (device.length > 256) fail("host VRAM device identity exceeds 256 characters");
    boundedInteger(vram[device], `host.vram_used_bytes_by_device.${device}`, 0, 1e18);
  }
  return available;
}

function validateLogRecord(value, index, expectedEventType) {
  const field = `logs.records[${index}]`;
  const record = exactFields(value, [
    "event_id", "occurred_at", "occurred_at_ns", "level", "event_type",
    "component", "correlation", "outcome", "duration_ms", "redactions",
    "truncated", "content_included"
  ], field);
  if (typeof record.event_id !== "string" || !LOG_EVENT_ID.test(record.event_id)) fail(`${field}.event_id is invalid`);
  boundedText(record.occurred_at, `${field}.occurred_at`, 64);
  if (!record.occurred_at.endsWith("Z") || !Number.isFinite(Date.parse(record.occurred_at))) fail(`${field}.occurred_at is invalid`);
  timestamp(record.occurred_at_ns, `${field}.occurred_at_ns`);
  oneOf(record.level, LOG_LEVELS, `${field}.level`);
  if (typeof record.event_type !== "string" || !LOG_IDENTIFIER.test(record.event_type)) fail(`${field}.event_type is invalid`);
  if (expectedEventType !== null && record.event_type !== expectedEventType) fail(`${field} crossed the requested event type`);
  if (typeof record.component !== "string" || !LOG_IDENTIFIER.test(record.component)) fail(`${field}.component is invalid`);
  const correlation = plainObject(record.correlation, `${field}.correlation`);
  const correlationKeys = Object.keys(correlation);
  if (correlationKeys.length > CORRELATION_FIELDS.size || correlationKeys.some((key) => !CORRELATION_FIELDS.has(key))) fail(`${field}.correlation contains unsupported identity fields`);
  for (const key of correlationKeys) {
    const item = correlation[key];
    if (typeof item === "string") boundedText(item, `${field}.correlation.${key}`, 4096);
    else safeInteger(item, `${field}.correlation.${key}`);
  }
  if (record.outcome !== null && (
    typeof record.outcome !== "string" || !LOG_IDENTIFIER.test(record.outcome)
  )) fail(`${field}.outcome is invalid`);
  if (record.duration_ms !== null && (typeof record.duration_ms !== "number" || !Number.isFinite(record.duration_ms) || record.duration_ms < 0)) fail(`${field}.duration_ms is invalid`);
  if (!Array.isArray(record.redactions) || record.redactions.length > 128) fail(`${field}.redactions exceeds its bound`);
  const redactions = new Set();
  record.redactions.forEach((item, redactionIndex) => {
    boundedText(item, `${field}.redactions[${redactionIndex}]`, 4096);
    if (redactions.has(item)) fail(`${field}.redactions must be unique`);
    redactions.add(item);
  });
  boolean(record.truncated, `${field}.truncated`);
  if (record.content_included !== false) fail(`${field} must remain content-free`);
  return record;
}

export function validateSanitizedLogResponse(value, { limit = 50, eventType = null } = {}) {
  safeInteger(limit, "log limit", 1, OPERATIONS_VIEW_LIMITS.maxLogs);
  if (eventType !== null && (typeof eventType !== "string" || !LOG_IDENTIFIER.test(eventType))) fail("eventType is invalid");
  const candidate = plainObject(value, "logs response");
  const fields = Object.prototype.hasOwnProperty.call(candidate, "skipped_records")
    ? ["state", "records", "content_included", "skipped_records"]
    : ["state", "records", "content_included"];
  const response = exactFields(candidate, fields, "logs response");
  if (!new Set(["available", "unavailable", "partial"]).has(response.state)) fail("logs state is invalid");
  if (response.content_included !== false) fail("logs response must remain content-free");
  if (!Array.isArray(response.records) || response.records.length > limit) fail("log records exceed their requested bound");
  if (response.state === "unavailable" && response.records.length !== 0) fail("unavailable logs cannot contain records");
  const skippedRecords = Object.prototype.hasOwnProperty.call(response, "skipped_records") ? response.skipped_records : 0;
  if (typeof skippedRecords !== "number" || !Number.isSafeInteger(skippedRecords) || skippedRecords < 0) fail("skipped_records is invalid");
  if (response.state === "partial") {
    if (skippedRecords < 1) fail("partial logs require a positive skipped_records count");
  } else if (skippedRecords !== 0) {
    fail("available and unavailable logs must have zero skipped_records");
  }
  const eventIds = new Set();
  response.records.forEach((record, index) => {
    const validated = validateLogRecord(record, index, eventType);
    if (eventIds.has(validated.event_id)) fail("log event identities must be unique");
    eventIds.add(validated.event_id);
  });
  return response;
}

function validateArtifactIdentity(value, field) {
  const artifact = exactFields(value, [
    "schema_version", "service_id", "build_id", "instance_id", "session_id",
    "operation_id", "job_id", "artifact_id"
  ], field);
  if (artifact.schema_version !== 1 || !SERVICE_IDS.has(artifact.service_id)) fail(`${field} identity version or service is invalid`);
  for (const name of ["build_id", "instance_id", "session_id", "operation_id", "job_id", "artifact_id"]) boundedText(artifact[name], `${field}.${name}`, OPERATIONS_VIEW_LIMITS.maxMessageBytes);
  return artifact;
}

function validateMailboxMessage(value, capsuleId, index) {
  const field = `inbox.messages[${index}]`;
  const message = exactFields(value, [
    "schema_version", "message_id", "sender_agent_id", "recipient_agent_id",
    "message_type", "visibility", "state", "sequence", "created_at_ms",
    "deadline_at_ms", "payload", "artifact_refs"
  ], field);
  if (message.schema_version !== 1) fail(`${field}.schema_version is unsupported`);
  mailboxIdentifier(message.message_id, `${field}.message_id`);
  mailboxIdentifier(message.sender_agent_id, `${field}.sender_agent_id`);
  if (mailboxIdentifier(message.recipient_agent_id, `${field}.recipient_agent_id`) !== capsuleId) fail(`${field} crossed recipient identity`);
  oneOf(message.message_type, MESSAGE_TYPES, `${field}.message_type`);
  oneOf(message.visibility, MESSAGE_VISIBILITY, `${field}.visibility`);
  oneOf(message.state, MESSAGE_STATES, `${field}.state`);
  safeInteger(message.sequence, `${field}.sequence`, 1);
  safeInteger(message.created_at_ms, `${field}.created_at_ms`);
  if (message.deadline_at_ms !== null) {
    safeInteger(message.deadline_at_ms, `${field}.deadline_at_ms`);
    if (message.deadline_at_ms <= message.created_at_ms) fail(`${field}.deadline_at_ms must follow created_at_ms`);
  }
  validateJsonValue(message.payload, `${field}.payload`);
  if (!Array.isArray(message.artifact_refs) || message.artifact_refs.length > OPERATIONS_VIEW_LIMITS.maxArtifactRefsPerMessage) fail(`${field}.artifact_refs exceeds its browser bound`);
  const artifacts = new Set();
  message.artifact_refs.forEach((artifact, artifactIndex) => {
    validateArtifactIdentity(artifact, `${field}.artifact_refs[${artifactIndex}]`);
    const identity = JSON.stringify(artifact);
    if (artifacts.has(identity)) fail(`${field}.artifact_refs must be unique`);
    artifacts.add(identity);
  });
  let encoded;
  try { encoded = TEXT_ENCODER.encode(JSON.stringify(message)).byteLength; } catch (_error) { fail(`${field} must be finite JSON`); }
  if (encoded > OPERATIONS_VIEW_LIMITS.maxMessageBytes) fail(`${field} exceeds its encoded byte bound`);
  return message;
}

export function validateOrchestratorInboxResponse(
  value,
  { capsuleId, beforeSequence = null, limit = 50 } = {}
) {
  mailboxIdentifier(capsuleId, "capsuleId");
  if (beforeSequence !== null) safeInteger(beforeSequence, "beforeSequence", 1);
  safeInteger(limit, "inbox limit", 1, OPERATIONS_VIEW_LIMITS.maxInboxMessages);
  const inbox = exactFields(value, [
    "schema_version", "capsule_id", "mailbox_revision", "next_sequence", "page", "messages"
  ], "inbox response");
  if (inbox.schema_version !== 1) fail("inbox schema_version is unsupported");
  if (mailboxIdentifier(inbox.capsule_id, "inbox.capsule_id") !== capsuleId) fail("inbox crossed capsule identity");
  safeInteger(inbox.mailbox_revision, "inbox.mailbox_revision");
  safeInteger(inbox.next_sequence, "inbox.next_sequence", 1);
  const page = exactFields(inbox.page, ["before_sequence", "next_before_sequence", "has_older", "requested_limit"], "inbox page");
  if ((page.before_sequence === null ? null : safeInteger(page.before_sequence, "inbox.page.before_sequence", 1)) !== beforeSequence) fail("inbox crossed the requested cursor");
  if (safeInteger(page.requested_limit, "inbox.page.requested_limit", 1, OPERATIONS_VIEW_LIMITS.maxInboxMessages) !== limit) fail("inbox crossed the requested limit");
  boolean(page.has_older, "inbox.page.has_older");
  if (page.next_before_sequence !== null) safeInteger(page.next_before_sequence, "inbox.page.next_before_sequence", 1);
  if (!Array.isArray(inbox.messages) || inbox.messages.length > limit) fail("inbox messages exceed their requested bound");
  const ids = new Set();
  let encodedBytes = 0;
  inbox.messages.forEach((raw, index) => {
    const message = validateMailboxMessage(raw, capsuleId, index);
    if (ids.has(message.message_id)) fail("inbox message identities must be unique");
    ids.add(message.message_id);
    if (index > 0 && inbox.messages[index - 1].sequence >= message.sequence) fail("inbox messages are not strictly chronological");
    if (beforeSequence !== null && message.sequence >= beforeSequence) fail("inbox message does not precede its cursor");
    if (message.sequence >= inbox.next_sequence) fail("inbox next_sequence does not follow every message");
    encodedBytes += TEXT_ENCODER.encode(JSON.stringify(message)).byteLength;
  });
  if (encodedBytes > OPERATIONS_VIEW_LIMITS.maxMailboxBytes) fail("inbox messages exceed their mailbox byte bound");
  const oldest = inbox.messages[0]?.sequence ?? null;
  if (page.has_older) {
    if (inbox.messages.length !== limit) fail("continuing inbox page must fill its requested bound");
    if (oldest === null || page.next_before_sequence !== oldest) fail("inbox continuation cursor differs from its oldest message");
  } else if (page.next_before_sequence !== null) {
    fail("complete inbox page cannot expose a continuation cursor");
  }
  return inbox;
}

export function projectOperationProgress(job) {
  const validated = validateProductJob(job);
  if (validated.progress.truth === "known") {
    return Object.freeze({
      kind: "determinate",
      fraction: validated.progress.fraction,
      percent: Math.round(validated.progress.fraction * 100)
    });
  }
  return Object.freeze({ kind: "indeterminate", truth: validated.progress.truth, fraction: null });
}

export function operationReadSignature(value, options = {}) {
  const result = validateOperationReadResult(value, {
    operationId: options.operationId ?? value?.snapshot?.operation_id ?? null,
    afterCursor: options.afterCursor ?? value?.event_page?.after_cursor ?? 0,
    limit: options.limit ?? Math.max(1, value?.event_page?.events?.length ?? 1),
    generation: options.generation ?? null
  });
  const snapshot = result.snapshot;
  const page = result.event_page;
  return JSON.stringify([
    snapshot.generation, snapshot.operation_id, snapshot.source_revision, snapshot.state,
    snapshot.phase, snapshot.updated_at_ns, snapshot.event_cursor,
    snapshot.jobs.map((job) => [job.job_id, job.source_revision, job.state, job.phase, job.progress.truth, job.progress.fraction, job.updated_at_ns]),
    page.generation, page.after_cursor, page.next_cursor, page.has_more,
    page.events.map((event) => [event.event_id, event.cursor, event.event_type, event.phase]),
    page.replacement_snapshot?.source_revision ?? null
  ]);
}

export function supplementalSnapshotSignature(value, options = {}) {
  const snapshot = validateOperationsSupplementalSnapshot(value, {
    providerId: options.providerId ?? value?.section?.provider_id,
    afterItemId: options.afterItemId ?? value?.section?.page?.after_item_id ?? null,
    limit: options.limit ?? value?.section?.page?.requested_limit ?? 25
  });
  return JSON.stringify([
    snapshot.section.provider_id,
    snapshot.section.page,
    snapshot.section.omitted_item_count,
    snapshot.section.health,
    snapshot.section.watermark,
    snapshot.section.items
  ]);
}

// --- lf1 (Step 1 slice 4): the log dashboard. Questions to logs.read and its answers made ready to show. -----------

const NS_PER_MS = 1_000_000n;
const LOG_FILTER_NAME = /^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,191}$/; // The service's own rule for a filter name.
const LOG_LEVEL_NAMES = Object.freeze(["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]);
// A time in nanoseconds (about 1.8e18) is beyond a JavaScript number's exact range, so the page never sends one back
// from a JSON number: the service gives its cursor and the span it searched also as exact decimal text.
const LOG_CURSOR = /^[0-9]{1,19}$/;

export const LOG_DASHBOARD_LIMITS = Object.freeze({ rows: 50, maxRows: 1000, maxWords: 256, refreshMs: 30000 });

export const LOG_SPANS = Object.freeze([
  Object.freeze({ id: "15m", label: "Last 15 minutes", minutes: 15 }),
  Object.freeze({ id: "60m", label: "Last hour", minutes: 60 }),
  Object.freeze({ id: "24h", label: "Last 24 hours", minutes: 1440 }),
  Object.freeze({ id: "range", label: "Pick a start and end time", minutes: null })
]);

export const LOG_STORE_CHOICES = Object.freeze([
  Object.freeze({ id: "main", label: "App log", stores: Object.freeze(["main"]) }),
  Object.freeze({ id: "guardian", label: "Guardian log (why the app started, stopped or restarted)", stores: Object.freeze(["guardian"]) }),
  Object.freeze({ id: "both", label: "App and guardian logs", stores: Object.freeze(["main", "guardian"]) })
]);

export const LOG_FAILURE_KINDS = Object.freeze([
  ["network", "Network"], ["provider", "Model service (provider)"], ["clock", "Timeouts (clock)"],
  ["process", "A program exited (process)"], ["input", "Bad input"], ["permission", "Permission"],
  ["resource", "Resources and limits (resource)"], ["internal", "Inside the app (internal)"], ["cancelled", "Cancelled"],
  ["unknown", "Unknown"]
].map(([id, label]) => Object.freeze({ id, label })));

/** page8 (P3): a failure kind as the page words it, from LOG_FAILURE_KINDS (the counts, the filter and the rows). */
export function failureKindLabel(id) {
  return LOG_FAILURE_KINDS.find((choice) => choice.id === id)?.label ?? id;
}

// page8 (P1): the index states (log_application_services.py _index_ready and the index's error paths) in which the
// index is not complete or could not serve, so the files were scanned: these show a line in plain sight, including
// while the index starts or is built again (waiting, missing, behind). The others are a choice, not a state of the
// index (not_used: the question itself skips it; off: this AR runs none; below_floor: the span reaches past what the
// index keeps): their words stay inside "What was searched".
export const LOG_INDEX_STATES_SHOWN = Object.freeze(["behind", "waiting", "missing", "error", "unreadable", "not_running", "cut"]);

export const LOG_FAILURE_GROUPS = Object.freeze([
  Object.freeze({ key: "by_kind", label: "By kind", filter: "failureKind" }),
  Object.freeze({ key: "by_code", label: "By code", filter: "failureCode" }),
  Object.freeze({ key: "by_event_type", label: "By event type", filter: "eventType" }),
  Object.freeze({ key: "by_component", label: "By component", filter: "component" })
]);

const LOG_NO_VALUE = "(none)"; // The service's name for a row without the field: counted, never a filter.

export class LogQueryError extends TypeError {
  constructor(message) {
    super(message);
    this.name = "LogQueryError";
  }
}

function filterName(value, label) {
  const text = String(value ?? "").trim();
  if (text === "") return null;
  if (!LOG_FILTER_NAME.test(text)) throw new LogQueryError(`${label}: use letters, numbers and . _ : / @ + - (at most 192).`);
  return text;
}

/** The nanosecond span of two browser times (milliseconds since 1970), to the end of the last millisecond. */
export function logTimeRangeNs(fromMs, toMs) {
  if (!Number.isSafeInteger(fromMs) || !Number.isSafeInteger(toMs) || fromMs < 0) {
    throw new LogQueryError("Pick both a start and an end time.");
  }
  if (toMs < fromMs) throw new LogQueryError("The start time must be before the end time.");
  return Object.freeze({
    since: (BigInt(fromMs) * NS_PER_MS).toString(),
    until: (BigInt(toMs) * NS_PER_MS + NS_PER_MS - 1n).toString()
  });
}

/**
 * The query string of one logs.read question from the page's filters. A filter the service would refuse is refused
 * here first, in words a person can act on (LogQueryError). The event type field takes an exact name, or a start
 * ending in "." or "*" for every event type beginning with it.
 */
export function buildLogsQuery(filters, { action = "records", limit = LOG_DASHBOARD_LIMITS.rows, untilNs = null,
                                         sinceNs = null } = {}) {
  const given = filters ?? {};
  if (!["records", "failures", "event_types"].includes(action)) throw new LogQueryError("Unknown log question.");
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > LOG_DASHBOARD_LIMITS.maxRows) throw new LogQueryError("Rows per page must be between 1 and 1000.");
  const query = new URLSearchParams();
  query.set("action", action);
  query.set("limit", String(limit));
  query.set("allow_partial", "true"); // A search the time cut answers with what it read, and says so.
  const store = LOG_STORE_CHOICES.find((choice) => choice.id === (given.store ?? "main"));
  if (!store) throw new LogQueryError("Choose which log to read.");
  for (const name of store.stores) query.append("stores", name);
  const span = LOG_SPANS.find((choice) => choice.id === (given.span ?? "60m"));
  if (!span) throw new LogQueryError("Choose a time span.");
  if (sinceNs !== null) { // An older page of a list keeps the start the list was read with.
    if (typeof sinceNs !== "string" || !LOG_CURSOR.test(sinceNs)) throw new LogQueryError("The list's start is invalid.");
    query.set("since_ns", sinceNs);
  } else if (span.minutes !== null) {
    query.set("last_minutes", String(span.minutes));
  } else {
    const range = logTimeRangeNs(given.fromMs, given.toMs);
    query.set("since_ns", range.since);
    query.set("until_ns", range.until);
  }
  if (untilNs !== null) {
    if (typeof untilNs !== "string" || !LOG_CURSOR.test(untilNs)) throw new LogQueryError("The page position is invalid.");
    query.set("until_ns", untilNs);
  }
  const words = String(given.words ?? "").trim();
  if (words) {
    if (words.length > LOG_DASHBOARD_LIMITS.maxWords) throw new LogQueryError("Words: at most 256 characters.");
    query.set("contains", words);
  }
  if (given.level) {
    if (!LOG_LEVEL_NAMES.includes(given.level)) throw new LogQueryError("Choose a level from the list.");
    query.set("level", given.level);
  }
  const component = filterName(given.component, "Component");
  if (component) query.set("component", component);
  const eventText = String(given.eventType ?? "").trim();
  if (given.eventTypeExact !== true && (eventText.endsWith("*") || eventText.endsWith("."))) {
    const prefix = filterName(eventText.endsWith("*") ? eventText.slice(0, -1) : eventText, "Event type");
    if (prefix) query.set("event_type_prefix", prefix);
  } else {
    const eventType = filterName(eventText, "Event type");
    if (eventType) query.set("event_type", eventType);
  }
  if (given.failedOnly === true && action !== "failures") query.set("failed", "true");
  if (given.failureKind) {
    if (!LOG_FAILURE_KINDS.some((kind) => kind.id === given.failureKind)) throw new LogQueryError("Choose a failure kind from the list.");
    query.set("failure_kind", given.failureKind);
  }
  const code = filterName(given.failureCode, "Failure code");
  if (code) query.set("failure_code", code);
  const taskId = String(given.taskId ?? "").trim();
  if (taskId) {
    if (taskId.length > 512 || /[\u0000-\u001f\u007f]/.test(taskId)) throw new LogQueryError("Task ID: one ID of at most 512 characters.");
    query.set("task_id", taskId);
  }
  return query.toString();
}

function logRecord(value, field) {
  const record = plainObject(value, field);
  if (record.event_id !== undefined) boundedText(record.event_id, `${field}.event_id`, 256); // Guardian rows have none.
  boundedText(record.event_type, `${field}.event_type`, 1024);
  if (typeof record.occurred_at_ns !== "number" || !Number.isFinite(record.occurred_at_ns) || record.occurred_at_ns < 0) {
    fail(`${field}.occurred_at_ns is invalid`);
  }
  if (record.failure !== undefined) {
    const failure = plainObject(record.failure, `${field}.failure`);
    boundedText(failure.kind, `${field}.failure.kind`, 64);
    boundedText(failure.code, `${field}.failure.code`, 1024);
  }
  return record;
}

/** A logs.read answer, checked before it is shown: the fields the page reads have their types. */
export function validateLogsAnswer(value, action) {
  const answer = plainObject(value, "log answer");
  plainObject(answer.searched, "log answer searched");
  if (answer.lower_bound !== undefined) boolean(answer.lower_bound, "log answer lower_bound"); // cut1 (C1)
  // bud1 (F1): a count the search ran out of time for comes as counted false, with no number and no list.
  const notCounted = answer.counted === false && answer.state === "partial";
  if (action === "event_types" && notCounted && answer.event_types === null) return answer;
  if (action === "event_types") {
    if (!Array.isArray(answer.event_types) || answer.event_types.length > LOG_DASHBOARD_LIMITS.maxRows) fail("event types exceed their bound");
    answer.event_types.forEach((row, index) => {
      plainObject(row, `event_types[${index}]`);
      boundedText(row.event_type, `event_types[${index}].event_type`, 1024);
      safeInteger(row.count, `event_types[${index}].count`);
    });
    return answer;
  }
  if (!Array.isArray(answer.records) || answer.records.length > LOG_DASHBOARD_LIMITS.maxRows) fail("log rows exceed their bound");
  answer.records.forEach((record, index) => logRecord(record, `records[${index}]`));
  if (action === "failures" && !(notCounted && answer.failures === null)) {
    const counts = plainObject(answer.failures, "failure counts");
    safeInteger(counts.total, "failure counts total");
    for (const group of LOG_FAILURE_GROUPS) {
      const entries = plainObject(counts[group.key], `failure counts ${group.key}`);
      for (const [name, count] of Object.entries(entries)) safeInteger(count, `failure counts ${group.key}.${name}`);
    }
  }
  if (answer.has_more !== undefined) boolean(answer.has_more, "log answer has_more");
  if (answer.next_until_ns_text !== undefined && (typeof answer.next_until_ns_text !== "string"
      || !LOG_CURSOR.test(answer.next_until_ns_text))) fail("log answer next_until_ns_text is invalid");
  for (const [name, value] of Object.entries(answer.searched.span_exact ?? {})) {
    if (typeof value !== "string" || !LOG_CURSOR.test(value)) fail(`log answer span_exact.${name} is invalid`);
  }
  return answer;
}

/** The count lists of a failures answer, one per group. With `previous` (an earlier list shown), names keep their
 * places and new names go last, so a quiet refresh never moves a count under the person's pointer; a name no longer
 * in the answer shows 0 (unless the list was cut, when its count is not known). */
export function failureCountGroups(counts, previous = null) {
  return Object.freeze(LOG_FAILURE_GROUPS.map((group) => {
    const answered = new Map(Object.entries(counts?.[group.key] ?? {}));
    const more = counts?.["more_" + group.key] === true;
    const order = previous?.find((item) => item.key === group.key)?.entries.map((entry) => entry.name) ?? [];
    const names = [...order, ...[...answered.keys()].filter((name) => !order.includes(name))];
    const entries = names
      .filter((name) => answered.has(name) || !more)
      .map((name) => Object.freeze({ name, count: answered.get(name) ?? 0, filterable: name !== LOG_NO_VALUE }));
    return Object.freeze({ ...group, entries: Object.freeze(entries), more });
  }));
}

function logTimeText(record) {
  const date = typeof record.occurred_at === "string" ? new Date(record.occurred_at)
    : new Date(record.occurred_at_ns / 1e6);
  return Number.isNaN(date.getTime()) ? "Unknown time" : date.toLocaleString();
}

// page8 (P-a): the standard's fact order, log_failure.py FACT_NAMES (the same order Rocko's failure line uses); any
// other name follows in the order the answer gives it.
const LOG_FACT_ORDER = Object.freeze(["http_status", "returncode", "signal", "limit", "stopped_by", "attempts"]);

function factsText(facts) {
  if (!facts || typeof facts !== "object") return "";
  const names = { http_status: "HTTP status", returncode: "exit code", signal: "signal", limit: "limit",
                  stopped_by: "stopped by", attempts: "attempts" };
  const given = Object.keys(facts);
  const order = [...LOG_FACT_ORDER.filter((name) => given.includes(name)),
                 ...given.filter((name) => !LOG_FACT_ORDER.includes(name))];
  return order.map((name) => `${names[name] ?? name} ${facts[name]}`).join(", ");
}

/** page8 (P-b): a row that only passes on a failure the tool call's own row already counts (STEP1-D: no failure
 * block, details.failure_passed_on true; the boolean only). Its records-view outcome and reason, else null. */
function passedOnCells(record, failure) {
  const details = record.details && typeof record.details === "object" ? record.details : null;
  if (failure !== null || details === null || details.failure_passed_on !== true) return null;
  const kind = typeof details.passed_on_kind === "string" && details.passed_on_kind ? details.passed_on_kind : "unknown";
  const code = typeof details.passed_on_code === "string" && details.passed_on_code ? details.passed_on_code : "unstated";
  const message = typeof record.message === "string" ? record.message : "";
  const word = typeof record.outcome === "string" && record.outcome ? record.outcome : "failed"; // its own word
  return Object.freeze({
    outcome: `${word}, passed on (${failureKindLabel(kind)})`,
    reason: [`Counted once on the tool call's own row: ${code}`, message].filter(Boolean).join(" · ")
  });
}

/** One row as the list shows it: its columns, the failure's reason on the row itself. */
export function logRowCells(record) {
  const failure = record.failure && typeof record.failure === "object" ? record.failure : null;
  return Object.freeze({
    id: logRowKey(record),
    time: logTimeText(record),
    level: typeof record.level === "string" ? record.level : "",
    component: typeof record.component === "string" ? record.component : "",
    eventType: record.event_type,
    outcome: typeof record.outcome === "string" ? record.outcome : "",
    kind: failure?.kind ?? "",
    kindLabel: failure?.kind ? failureKindLabel(failure.kind) : "",
    code: failure?.code ?? "",
    reason: failure && typeof failure.words === "string" ? failure.words : "",
    facts: factsText(failure?.facts),
    message: typeof record.message === "string" ? record.message : "",
    passedOn: passedOnCells(record, failure),
    tooLarge: record.row_too_large === true
  });
}

const LOG_ROW_KEYS = new WeakMap();

/** A row's identity: its event ID. A guardian row has none: its content and its place among identical rows of the
 * same answer (given by newestFirst), so two real identical rows stay two. A page holds all rows of one time, so the
 * same row has the same place in every answer that holds it. */
export function logRowKey(record) {
  if (typeof record.event_id === "string") return record.event_id;
  return LOG_ROW_KEYS.get(record) ?? `guardian:${JSON.stringify(record)}#0`;
}

/** An answer's rows newest first (the service gives them oldest first); identical rows without an event ID are told
 * apart by their place among themselves. */
export function newestFirst(records) {
  const seen = new Map();
  for (const record of records) {
    if (typeof record.event_id === "string" || record === null || typeof record !== "object") continue;
    const content = `guardian:${JSON.stringify(record)}`;
    const place = seen.get(content) ?? 0;
    seen.set(content, place + 1);
    LOG_ROW_KEYS.set(record, `${content}#${place}`);
  }
  return records.slice().reverse();
}

/** Older rows put after the rows shown (both newest first); a row already shown is not shown twice. */
export function mergeOlderRows(shown, olderNewestFirst) {
  const seen = new Set(shown.map(logRowKey));
  return [...shown, ...olderNewestFirst.filter((record) => !seen.has(logRowKey(record)))];
}

/** The rows of a fresh first page newer than the rows shown: offered, never put into the list by themselves. */
export function newerRows(shown, freshNewestFirst) {
  const seen = new Set(shown.map(logRowKey));
  const top = shown.length ? shown[0].occurred_at_ns : -Infinity;
  return freshNewestFirst.filter((record) => !seen.has(logRowKey(record)) && record.occurred_at_ns >= top);
}

/**
 * What a quiet refresh offers above the list: the newer rows of `fresh` (a first-page answer) joined with those already
 * offered (`pending`, newest first). `gap` is true when rows may be missing between the offer and the list (the fresh
 * page holds no row shown and older rows of the span were left out of it) or the offer would pass `limit`: then
 * nothing is offered row by row and the page offers a full read instead, never a silent gap.
 */
export function newerOffer(shown, pending, fresh, limit = LOG_DASHBOARD_LIMITS.rows) {
  const freshRows = newestFirst(fresh.records);
  const found = newerRows(shown, freshRows);
  const keys = new Set(found.map(logRowKey));
  const rows = [...found, ...pending.filter((record) => !keys.has(logRowKey(record)))];
  const shownKeys = new Set(shown.map(logRowKey));
  const overlaps = freshRows.some((record) => shownKeys.has(logRowKey(record)));
  const gap = (shown.length > 0 && !overlaps && fresh.has_more === true) || rows.length > limit;
  return Object.freeze({ rows: gap ? [] : rows, gap });
}

/** Where the next older page starts: the service's exact until_ns text, or null when there is none. */
export function olderPageCursor(answer) {
  if (answer?.has_more !== true || typeof answer.next_until_ns_text !== "string") return null;
  return LOG_CURSOR.test(answer.next_until_ns_text) ? answer.next_until_ns_text : null;
}

/** When a records page could not hold all rows of its oldest time (same_time_rows_left), the one time to read next,
 * whole ({sinceNs, untilNs}: that time), as the service's page note says; else null. */
export function sameTimeRows(answer) {
  if (answer?.same_time_rows_left !== true || typeof answer.next_until_ns_text !== "string"
      || !LOG_CURSOR.test(answer.next_until_ns_text)) return null;
  const at = (BigInt(answer.next_until_ns_text) + 1n).toString();
  return Object.freeze({ sinceNs: at, untilNs: at });
}

/** The span an answer searched as exact text ({since, until}), or null. */
export function searchedSpan(answer) {
  const exact = answer?.searched?.span_exact;
  return exact && typeof exact.since_ns === "string" ? Object.freeze({ since: exact.since_ns, until: exact.until_ns ?? null })
    : null;
}

/** The span in words, e.g. "20/11/2026, 10:01:00 to 20/11/2026, 11:01:00". */
export function spanText(span) {
  const when = (text) => text === null ? "now" : new Date(Number(BigInt(text) / 1_000_000n)).toLocaleString();
  return span ? `${when(span.since)} to ${when(span.until)}` : "the span asked";
}

/** The Task ID field's value when the rows read show it is a request ID (a row's correlation.request_id), else null:
 * the debug report filters by request ID only. */
export function requestIdIn(value, rows) {
  const text = String(value ?? "").trim();
  return text && rows.some((record) => record?.correlation?.request_id === text) ? text : null;
}

function nsText(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "unknown";
  const date = new Date(value / 1e6);
  return Number.isNaN(date.getTime()) ? "unknown" : date.toLocaleString();
}

const LOG_STORE_NAMES = Object.freeze({ main: "App log", guardian: "Guardian log", reads: "Read log" });

/** What the service says it searched, in plain words: facts to list, and warnings to show above the rows. */
// cut1 (C1): a count is shown as what it is: "at least N: older files were not read" when the search ran out of time
// after reading some files whole (lower_bound), the number otherwise; null when there is no number.
export function countWords(answer, total, unit = "") {
  if (!Number.isSafeInteger(total)) return null;
  if (answer?.lower_bound === true && earlyAnswer(answer)) { // early1 (S5): what a carried index holds so far.
    return total === 0 ? `none found so far${unit}: the newest rows are still being read`
      : `at least ${total}${unit}: the newest rows are still being read`;
  }
  if (answer?.lower_bound === true && total === 0) return `none found in the files read${unit}; older files were not read`; // K1: never "at least 0".
  return answer?.lower_bound === true ? `at least ${total}${unit}: older files were not read` : `${total}${unit}`;
}

// early1 (S5): answered at once from a carried search index that is still reading the rows written since AR stopped.
export function earlyAnswer(answer) {
  return answer?.searched?.index?.reason === "carried" && answer?.searched?.index?.state === "behind"
    && answer?.searched?.cut_by_time !== true;
}

export function describeSearched(answer) {
  const searched = answer?.searched ?? {};
  const facts = [];
  const warnings = [];
  const indexLine = searched.index && LOG_INDEX_STATES_SHOWN.includes(searched.index.state)
    && typeof searched.index.why === "string"
    ? `Search index: ${searched.index.why}` : null;
  facts.push(["Read from", searched.source === "index" ? "The search index" : searched.source === "scan"
    ? "The log files, read directly" : "The guardian log file"]);
  if (searched.index && searched.index.state !== "complete" && typeof searched.index.why === "string") {
    facts.push(["Search index", searched.index.why]);
  }
  if (searched.index?.state === "complete" && Number.isInteger(searched.index.pass_age_s)) { // idx2 (I1, R4): in plain sight.
    warnings.push(`Search index: as of its last pass, ${searched.index.pass_age_s} s ago; rows written since then may not be in this answer.`);
  }
  for (const [store, seen] of Object.entries(searched.stores ?? {})) {
    if (!seen || seen.searched === false) {
      warnings.push(`${LOG_STORE_NAMES[store] ?? store} was not read: ${seen?.why ?? "no reason given"}.`);
      continue;
    }
    facts.push([`${LOG_STORE_NAMES[store] ?? store} covered`, `${nsText(seen.covered_from_ns)} to ${nsText(seen.covered_to_ns)}`]);
    if (typeof seen.note === "string" && !seen.note.startsWith("the index holds")) facts.push([`${LOG_STORE_NAMES[store] ?? store} note`, seen.note]);
  }
  for (const [store, why] of Object.entries(searched.not_searched ?? {})) {
    if (typeof why === "string" && why.startsWith("not asked")) continue; // A log the page did not ask for.
    warnings.push(`${LOG_STORE_NAMES[store] ?? store} was not searched: ${why}.`);
  }
  const asked = Object.entries(searched.asked ?? {}).filter(([name]) => !["since_ns", "until_ns"].includes(name));
  facts.push(["Filters applied", asked.length ? asked.map(([name, value]) => `${name.replaceAll("_", " ")}: ${
    typeof value === "object" ? JSON.stringify(value) : value}`).join("; ") : "none"]);
  if (searched.asked?.since_ns !== undefined || searched.asked?.until_ns !== undefined) {
    facts.push(["Time asked", `${searched.asked.since_ns === undefined ? "the oldest row" : nsText(searched.asked.since_ns)} to ${
      searched.asked.until_ns === undefined ? "now" : nsText(searched.asked.until_ns)}`]);
  }
  if (answer?.counted === false) { // bud1 (F1): never a 0: the count was not taken, said with its why.
    // cut1 (C1, K1): from the index's cut, its why; otherwise no store gave a file read whole (each says why below).
    if (searched.index?.state === "cut" && typeof searched.index.why === "string") warnings.unshift(`Not counted: the search ran out of time (${searched.index.why}). Pick a shorter span or add filters.`);
    else warnings.unshift(`Not counted: no log file was read whole${Object.keys(searched.left_out ?? {}).length ? "" : " (no log asked could be searched)"}. Pick a shorter span or add filters.`);
  } else if (answer?.lower_bound === true && earlyAnswer(answer)) { // early1 (S5): never a bare number.
    warnings.unshift("At least these counts: the search index is still reading the newest rows since AR started. Ask again in a moment for all of them.");
  } else if (answer?.lower_bound === true) { // cut1 (C1): what the files read whole held, never a bare number.
    warnings.unshift("At least these counts: not every log file was read whole; older files were not read. Pick a shorter span or add filters.");
  } else if (searched.cut_by_time) { // cut1 (B): the first cut store's reason; "ran out of time" only when it did.
    const cut = Object.values(searched.read ?? {}).find((entry) => ["older_not_read", "none_whole", "not_reached"].includes(entry?.state));
    const words = { moved: "a file moved while it was read", lock: "the wait for the log's lock ran out" }[cut?.why];
    warnings.push(`${words ? `The search was cut short (${words})` : "The search ran out of time"}: older rows were not read. Pick a shorter span or add filters.`);
  }
  for (const [store, why] of Object.entries(searched.left_out ?? {})) { // cut1 (C1): each store's part left out.
    if (typeof why === "string") warnings.push(`${LOG_STORE_NAMES[store] ?? store}: ${why}.`);
  }
  if (searched.cut_by_limit) facts.push(["More rows", "More rows match than this page holds: load older rows to see them."]);
  if ((answer?.omitted_for_size ?? 0) > 0) warnings.push(`${answer.omitted_for_size} matching ${answer.omitted_for_size === 1 ? "row was" : "rows were"} too large for one answer and left out of this page.`);
  if (answer?.state === "partial" && (answer.skipped_records ?? 0) > 0) warnings.push(`${answer.skipped_records} unreadable log ${answer.skipped_records === 1 ? "line was" : "lines were"} skipped. The log itself is unchanged.`);
  if (typeof answer?.page_note === "string") warnings.push(`Rows of one time: ${answer.page_note}.`);
  return Object.freeze({ facts: Object.freeze(facts), warnings: Object.freeze(warnings), indexLine });
}
