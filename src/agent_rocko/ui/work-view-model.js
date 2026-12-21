"use strict";

const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const PROVIDER_ID = /^[a-z][a-z0-9._-]{0,127}$/;
const SAFE_ERROR_CODE = /^[a-z][a-z0-9_.-]{0,127}$/;
const PRODUCT_OPERATION_MODES = new Set(["immediate", "job", "streaming"]);
const PRODUCT_OPERATION_STATES = new Set([
  "queued",
  "active",
  "paused",
  "cancel_requested",
  "completed",
  "failed",
  "cancelled",
  "indeterminate"
]);
const PRODUCT_LIFECYCLE_PHASES = new Set([
  "validate",
  "dry_run",
  "submit",
  "admit",
  "start",
  "progress",
  "persist",
  "verify",
  "review",
  "complete",
  "cancel",
  "fail",
  "recover",
  "drain",
  "unload",
  "cleanup"
]);
const CAPSULE_KINDS = new Set([
  "master_orchestrator",
  "sub_orchestrator",
  "worker",
  "verifier",
  "reviewer"
]);
const CAPSULE_STATES = new Set([
  "active",
  "waiting",
  "paused",
  "passivated",
  "completed",
  "failed",
  "cancelled",
  "archived"
]);
const AVAILABILITY_STATES = new Set(["available", "partial", "unavailable"]);
const FRESHNESS_STATES = new Set(["fresh", "stale", "unknown"]);
const COMPLETENESS_STATES = new Set(["complete", "partial", "unknown"]);
const ACTIVE_OPERATION_STATES = new Set([
  "queued",
  "active",
  "paused",
  "cancel_requested",
  "indeterminate"
]);
export const WORK_VIEW_LIMITS = Object.freeze({
  maxCapsules: 256,
  maxCapsuleContinuationPages: 8
});

const OPERATION_FIELDS = Object.freeze([
  "schema_version",
  "generation",
  "operation_id",
  "source_authority",
  "source_revision",
  "mode",
  "state",
  "phase",
  "job_count",
  "failed_job_count",
  "output_artifact_count",
  "failure_code",
  "created_at_ns",
  "updated_at_ns",
  "event_cursor"
]);
const CAPSULE_FIELDS = Object.freeze([
  "schema_version",
  "item_id",
  "entity_kind",
  "capsule_id",
  "capsule_kind",
  "state",
  "revision",
  "parent_capsule_id",
  "isolation_level",
  "project_count",
  "capability_count",
  "can_create_children",
  "updated_at_ns"
]);

export class WorkViewModelError extends Error {
  constructor(message) {
    super(message);
    this.name = "WorkViewModelError";
  }
}

function fail(message) {
  throw new WorkViewModelError(message);
}

function plainObject(value, field) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    fail(`${field} must be an object`);
  }
  return value;
}

function exactFields(value, fields, field) {
  const object = plainObject(value, field);
  const keys = Object.keys(object).sort();
  const expected = fields.slice().sort();
  if (
    keys.length !== expected.length ||
    keys.some((key, index) => key !== expected[index])
  ) {
    fail(`${field} fields are invalid`);
  }
  return object;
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

function providerIdentifier(value, field) {
  if (typeof value !== "string" || !PROVIDER_ID.test(value)) {
    fail(`${field} must be a bounded provider identifier`);
  }
  return value;
}

function safeInteger(value, field, minimum = 0) {
  if (!Number.isSafeInteger(value) || value < minimum) {
    fail(`${field} must be a safe integer greater than or equal to ${minimum}`);
  }
  return value;
}

function timestamp(value, field) {
  // Python nanosecond timestamps can exceed Number.MAX_SAFE_INTEGER after JSON
  // decoding. They are display/order hints only; revisions remain exact.
  if (!Number.isInteger(value) || !Number.isFinite(value) || value < 1) {
    fail(`${field} must be a positive integer timestamp`);
  }
  return value;
}

function oneOf(value, allowed, field) {
  if (!allowed.has(value)) fail(`${field} is unsupported`);
  return value;
}

function safeErrorCode(value, field, { optional = false } = {}) {
  if (optional && value === null) return null;
  if (typeof value !== "string" || !SAFE_ERROR_CODE.test(value)) {
    fail(`${field} must be a stable safe error code`);
  }
  return value;
}

function validateHealth(value, providerId) {
  const health = exactFields(
    value,
    [
      "provider_id",
      "state",
      "freshness",
      "completeness",
      "observed_at_ns",
      "safe_error_code"
    ],
    "operation section health"
  );
  if (providerIdentifier(health.provider_id, "health.provider_id") !== providerId) {
    fail("operation health crossed provider identity");
  }
  oneOf(health.state, AVAILABILITY_STATES, "health.state");
  oneOf(health.freshness, FRESHNESS_STATES, "health.freshness");
  oneOf(health.completeness, COMPLETENESS_STATES, "health.completeness");
  timestamp(health.observed_at_ns, "health.observed_at_ns");
  if (health.state === "available") {
    if (health.safe_error_code !== null) fail("available operation health cannot carry an error");
  } else {
    safeErrorCode(health.safe_error_code, "health.safe_error_code");
    if (health.state === "unavailable" && (health.freshness !== "unknown" || health.completeness !== "unknown")) {
      fail("unavailable operation health must remain unknown");
    }
  }
  return health;
}

function validateItemWatermark(value, operation) {
  const item = exactFields(
    value,
    ["item_id", "generation", "revision", "sequence", "change_token"],
    "operation item watermark"
  );
  if (identifier(item.item_id, "watermark item_id") !== operation.operation_id) {
    fail("operation watermark crossed item identity");
  }
  if (identifier(item.generation, "watermark generation") !== operation.generation) {
    fail("operation watermark crossed generation");
  }
  if (safeInteger(item.revision, "watermark revision") !== operation.source_revision) {
    fail("operation watermark crossed revision");
  }
  if (safeInteger(item.sequence, "watermark sequence") !== operation.event_cursor) {
    fail("operation watermark crossed event cursor");
  }
  if (item.change_token !== null) fail("operation watermark change_token must be null");
  return item;
}

function validateOperationWatermark(value, section, operations) {
  const watermark = exactFields(
    value,
    [
      "provider_id",
      "page",
      "generation",
      "revision",
      "sequence",
      "change_token",
      "items"
    ],
    "operation section watermark"
  );
  if (providerIdentifier(watermark.provider_id, "watermark.provider_id") !== section.provider_id) {
    fail("operation watermark crossed provider identity");
  }
  const page = exactFields(watermark.page, ["after", "next", "has_more"], "watermark page");
  if (
    optionalIdentifier(page.after, "watermark.page.after") !== section.page.after_operation_id ||
    optionalIdentifier(page.next, "watermark.page.next") !== section.page.next_operation_id ||
    page.has_more !== section.page.has_more
  ) {
    fail("operation watermark paging differs from the operation page");
  }
  if (watermark.generation !== null) {
    identifier(watermark.generation, "watermark.generation");
  }
  if (watermark.revision !== null) {
    safeInteger(watermark.revision, "watermark.revision");
  }
  if (watermark.sequence !== null || watermark.change_token !== null) {
    fail("operation provider watermark sequence/change_token must be null");
  }
  if (!Array.isArray(watermark.items) || watermark.items.length !== operations.length) {
    fail("operation watermark items differ from operation rows");
  }
  watermark.items.forEach((item, index) => validateItemWatermark(item, operations[index]));
  return watermark;
}

export function validateOperationSummary(value) {
  const operation = exactFields(value, OPERATION_FIELDS, "operation summary");
  if (operation.schema_version !== 1) fail("operation summary schema version is unsupported");
  identifier(operation.generation, "operation.generation");
  identifier(operation.operation_id, "operation.operation_id");
  identifier(operation.source_authority, "operation.source_authority");
  safeInteger(operation.source_revision, "operation.source_revision", 1);
  oneOf(operation.mode, PRODUCT_OPERATION_MODES, "operation.mode");
  oneOf(operation.state, PRODUCT_OPERATION_STATES, "operation.state");
  oneOf(operation.phase, PRODUCT_LIFECYCLE_PHASES, "operation.phase");
  safeInteger(operation.job_count, "operation.job_count");
  safeInteger(operation.failed_job_count, "operation.failed_job_count");
  if (operation.failed_job_count > operation.job_count) {
    fail("operation failed_job_count exceeds job_count");
  }
  safeInteger(operation.output_artifact_count, "operation.output_artifact_count");
  safeErrorCode(operation.failure_code, "operation.failure_code", { optional: true });
  timestamp(operation.created_at_ns, "operation.created_at_ns");
  timestamp(operation.updated_at_ns, "operation.updated_at_ns");
  if (operation.updated_at_ns < operation.created_at_ns) {
    fail("operation updated_at_ns precedes created_at_ns");
  }
  safeInteger(operation.event_cursor, "operation.event_cursor");
  return operation;
}

export function validateOperationSection(value, requestedLimit) {
  const section = exactFields(
    value,
    ["provider_id", "page", "operations", "omitted_item_count", "health", "watermark"],
    "operation section"
  );
  if (providerIdentifier(section.provider_id, "operation provider_id") !== "product-operation-directory") {
    fail("operation section provider is invalid");
  }
  const page = exactFields(
    section.page,
    ["after_operation_id", "next_operation_id", "has_more", "requested_limit"],
    "operation page"
  );
  optionalIdentifier(page.after_operation_id, "operation page after_operation_id");
  optionalIdentifier(page.next_operation_id, "operation page next_operation_id");
  if (typeof page.has_more !== "boolean") fail("operation page has_more must be boolean");
  const limit = safeInteger(page.requested_limit, "operation page requested_limit", 1);
  if (requestedLimit !== undefined && limit !== requestedLimit) {
    fail("operation page requested_limit differs from the request");
  }
  if (page.has_more && page.next_operation_id === null) {
    fail("a continuing operation page requires a next cursor");
  }
  if (!Array.isArray(section.operations) || section.operations.length > limit) {
    fail("operation rows exceed their page bound");
  }
  const operations = section.operations.map(validateOperationSummary);
  for (let index = 0; index < operations.length; index += 1) {
    const operationId = operations[index].operation_id;
    if (index > 0 && operations[index - 1].operation_id >= operationId) {
      fail("operation rows are not strictly ordered");
    }
    if (page.after_operation_id !== null && operationId <= page.after_operation_id) {
      fail("operation row does not follow its page cursor");
    }
  }
  const omitted = safeInteger(section.omitted_item_count, "operation omitted_item_count");
  if (operations.length + omitted > limit) {
    fail("operation attempts exceed their page bound");
  }
  const lastOperationId = operations.at(-1)?.operation_id ?? null;
  if (
    omitted === 0 &&
    lastOperationId !== null &&
    page.next_operation_id !== lastOperationId
  ) {
    fail("operation next cursor differs from the final row");
  }
  if (
    operations.length === 0 &&
    omitted === 0 &&
    page.next_operation_id !== page.after_operation_id
  ) {
    fail("empty operation page advanced its cursor");
  }
  if (
    lastOperationId !== null &&
    page.next_operation_id !== null &&
    page.next_operation_id < lastOperationId
  ) {
    fail("operation next cursor precedes the final row");
  }
  const health = validateHealth(section.health, section.provider_id);
  if (page.has_more && health.state !== "unavailable" && health.completeness !== "partial") {
    fail("a continuing operation page cannot be complete");
  }
  if (omitted > 0 && health.state === "available") {
    fail("an operation section with omissions cannot be available");
  }
  validateOperationWatermark(section.watermark, section, operations);
  return section;
}

export function operationSectionSignature(section) {
  if (section === null || section === undefined) return "none";
  validateOperationSection(section, section.page?.requested_limit);
  return JSON.stringify([
    section.page.after_operation_id,
    section.page.next_operation_id,
    section.page.has_more,
    section.page.requested_limit,
    section.omitted_item_count,
    section.health.state,
    section.health.freshness,
    section.health.completeness,
    section.health.safe_error_code,
    section.watermark.generation,
    section.watermark.revision,
    section.operations.map((operation) => [
      operation.generation,
      operation.operation_id,
      operation.source_authority,
      operation.source_revision,
      operation.mode,
      operation.state,
      operation.phase,
      operation.job_count,
      operation.failed_job_count,
      operation.output_artifact_count,
      operation.failure_code,
      operation.updated_at_ns,
      operation.event_cursor
    ])
  ]);
}

export function isActiveOperationState(state) {
  return ACTIVE_OPERATION_STATES.has(state);
}

export function validateCapsuleSummary(value) {
  const capsule = exactFields(value, CAPSULE_FIELDS, "capsule summary");
  if (capsule.schema_version !== 1) fail("capsule summary schema version is unsupported");
  if (capsule.entity_kind !== "capsule") fail("capsule summary entity_kind is invalid");
  identifier(capsule.item_id, "capsule.item_id");
  identifier(capsule.capsule_id, "capsule.capsule_id");
  if (capsule.item_id !== `capsule:${capsule.capsule_id}`) {
    fail("capsule item identity differs from capsule_id");
  }
  oneOf(capsule.capsule_kind, CAPSULE_KINDS, "capsule.capsule_kind");
  oneOf(capsule.state, CAPSULE_STATES, "capsule.state");
  safeInteger(capsule.revision, "capsule.revision");
  optionalIdentifier(capsule.parent_capsule_id, "capsule.parent_capsule_id");
  if (capsule.parent_capsule_id === capsule.capsule_id) {
    fail("capsule cannot be its own parent");
  }
  identifier(capsule.isolation_level, "capsule.isolation_level");
  safeInteger(capsule.project_count, "capsule.project_count");
  safeInteger(capsule.capability_count, "capsule.capability_count");
  if (typeof capsule.can_create_children !== "boolean") {
    fail("capsule.can_create_children must be boolean");
  }
  timestamp(capsule.updated_at_ns, "capsule.updated_at_ns");
  return capsule;
}

function capsuleSort(left, right) {
  if (left.capsule_kind !== right.capsule_kind) {
    if (left.capsule_kind === "master_orchestrator") return -1;
    if (right.capsule_kind === "master_orchestrator") return 1;
  }
  return left.capsule_id.localeCompare(right.capsule_id);
}

export function buildCapsuleHierarchy(values, {compare=capsuleSort}={}) {
  if (!Array.isArray(values) || values.length > WORK_VIEW_LIMITS.maxCapsules) {
    fail("capsule directory exceeds its browser bound");
  }
  const capsules = values.map(validateCapsuleSummary);
  const byId = new Map();
  for (const capsule of capsules) {
    if (byId.has(capsule.capsule_id)) fail("capsule directory identities are not unique");
    byId.set(capsule.capsule_id, capsule);
  }
  const children = new Map();
  const roots = [];
  for (const capsule of capsules) {
    if (capsule.parent_capsule_id === null || !byId.has(capsule.parent_capsule_id)) {
      roots.push(capsule);
    } else {
      const siblings = children.get(capsule.parent_capsule_id) || [];
      siblings.push(capsule);
      children.set(capsule.parent_capsule_id, siblings);
    }
  }
  roots.sort(compare);
  for (const siblings of children.values()) siblings.sort(compare);
  const visiting = new Set();
  const visited = new Set();
  const rows = [];
  const visit = (capsule, depth) => {
    if (visiting.has(capsule.capsule_id)) fail("capsule directory contains a parent cycle");
    if (visited.has(capsule.capsule_id)) return;
    visiting.add(capsule.capsule_id);
    rows.push(Object.freeze({
      capsule,
      depth,
      parentLoaded: capsule.parent_capsule_id === null || byId.has(capsule.parent_capsule_id)
    }));
    for (const child of children.get(capsule.capsule_id) || []) visit(child, depth + 1);
    visiting.delete(capsule.capsule_id);
    visited.add(capsule.capsule_id);
  };
  for (const root of roots) visit(root, 0);
  for (const capsule of capsules.slice().sort(compare)) {
    if (!visited.has(capsule.capsule_id)) visit(capsule, 0);
  }
  return Object.freeze(rows);
}

export function capsuleDirectorySignature(values) {
  const rows = buildCapsuleHierarchy(values);
  return JSON.stringify(rows.map(({ capsule }) => [
    capsule.item_id,
    capsule.capsule_id,
    capsule.capsule_kind,
    capsule.state,
    capsule.revision,
    capsule.parent_capsule_id,
    capsule.isolation_level,
    capsule.project_count,
    capsule.capability_count,
    capsule.can_create_children,
    capsule.updated_at_ns
  ]));
}
