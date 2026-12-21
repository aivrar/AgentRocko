"use strict";

const CANVAS_PATH = "/canvases";
const CANVAS_ACTIONS_PATH = "/canvases/actions";
const MAX_DIRECTORY_PAGE = 100;
const MAX_DIRECTORY_PAGES = 16;
const MAX_EVENT_PAGE = 100;
const MAX_COMMAND_CHANGES = 128;
const MAX_CANVAS_NODES = 512;
const MAX_CANVAS_EDGES = 2048;
const MAX_CANVAS_GROUPS = 128;
const MAX_GROUP_MEMBERS = 512;
const MAX_LABELS = 16;
const MAX_ACTIVE_REQUESTS = 4;
const MAX_DOCUMENT_SUBSCRIBERS = 32;
const MAX_DOCUMENT_MUTATION_QUEUE = 16;
const MAX_CANVAS_INTEGER = Number.MAX_SAFE_INTEGER;
const LOCAL_IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}$/;
const SCOPE_IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const TOKEN = /^[A-Za-z0-9_-]{43}$/;
const ARTIFACT_IDENTIFIER = /^sha256:[0-9a-f]{64}$/;
const LABEL_IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$/;
const LIFECYCLES = new Set(["active", "archived", "deleted"]);
const NODE_KINDS = new Set(["artifact", "document", "note", "url"]);
const EVENT_TYPES = new Set(["canvas.created", "canvas.changed", "canvas.lifecycle"]);
const VIEWPORT_FIELDS = Object.freeze(["x", "y", "zoom"]);
const NODE_FIELDS = Object.freeze([
  "schema_version", "node_id", "node_kind", "reference_id",
  "reference_revision", "label", "annotation", "x", "y", "width",
  "height", "z_index", "provenance_labels", "permission_labels"
]);
const EDGE_FIELDS = Object.freeze([
  "schema_version", "edge_id", "source_node_id", "target_node_id", "label", "directed"
]);
const GROUP_FIELDS = Object.freeze([
  "schema_version", "group_id", "label", "node_ids", "collapsed"
]);

function boundedInteger(value, name, minimum, maximum) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) {
    throw new RangeError(`${name} must be within [${minimum}, ${maximum}]`);
  }
  return value;
}

function localIdentifier(value, name) {
  if (typeof value !== "string" || !LOCAL_IDENTIFIER.test(value)) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function optionalLocalIdentifier(value, name) {
  if (value === null || value === undefined) return null;
  return localIdentifier(value, name);
}

function scopeIdentifier(value, name) {
  if (typeof value !== "string" || !SCOPE_IDENTIFIER.test(value)) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function optionalScopeIdentifier(value, name) {
  if (value === null || value === undefined) return null;
  return scopeIdentifier(value, name);
}

function token(value, name) {
  if (typeof value !== "string" || !TOKEN.test(value)) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function optionalToken(value, name) {
  if (value === null || value === undefined) return null;
  return token(value, name);
}

function nonemptyText(value, name, maximum) {
  if (
    typeof value !== "string" ||
    value.length < 1 ||
    new TextEncoder().encode(value).byteLength > maximum ||
    /[\u0000\r\n]/.test(value)
  ) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function boundedText(value, name, maximum, { allowEmpty = true } = {}) {
  if (
    typeof value !== "string" ||
    (!allowEmpty && value.length === 0) ||
    new TextEncoder().encode(value).byteLength > maximum
  ) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function strictObject(value, name, fields) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new TypeError(`${name} must be an object`);
  }
  const keys = Object.keys(value);
  if (keys.length !== fields.length || keys.some((key) => !fields.includes(key))) {
    throw new TypeError(`${name} fields are invalid`);
  }
  return value;
}

function finiteNumber(value, name, minimum, maximum) {
  if (
    typeof value !== "number" ||
    !Number.isFinite(value) ||
    value < minimum ||
    value > maximum
  ) {
    throw new TypeError(`${name} is outside its finite bound`);
  }
  return value;
}

function positiveTimestamp(value, name) {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
    throw new TypeError(`${name} is invalid`);
  }
  return value;
}

function normalizeViewport(value) {
  strictObject(value, "viewport", VIEWPORT_FIELDS);
  return {
    x: finiteNumber(value.x, "viewport.x", -1_000_000_000, 1_000_000_000),
    y: finiteNumber(value.y, "viewport.y", -1_000_000_000, 1_000_000_000),
    zoom: finiteNumber(value.zoom, "viewport.zoom", 0.01, 64)
  };
}

function normalizeLabels(value, name) {
  if (!Array.isArray(value) || value.length > MAX_LABELS) {
    throw new TypeError(`${name} is invalid`);
  }
  const labels = value.map((item) => {
    if (typeof item !== "string" || !LABEL_IDENTIFIER.test(item)) {
      throw new TypeError(`${name} is invalid`);
    }
    return item;
  });
  if (new Set(labels).size !== labels.length) throw new TypeError(`${name} contains duplicates`);
  return labels.slice().sort();
}

function normalizeReference(kind, referenceId, referenceRevision) {
  let selectedReference = referenceId;
  if (kind === "note") {
    if (selectedReference !== null) throw new TypeError("note nodes cannot contain reference_id");
  } else {
    selectedReference = boundedText(selectedReference, "reference_id", 2048, {
      allowEmpty: false
    });
  }
  if (kind === "artifact" && !ARTIFACT_IDENTIFIER.test(selectedReference)) {
    throw new TypeError("artifact reference_id is invalid");
  }
  if (kind === "document") localIdentifier(selectedReference, "reference_id");
  if (kind === "url") {
    let parsed;
    try {
      parsed = new URL(selectedReference);
    } catch (_error) {
      throw new TypeError("URL reference_id is invalid");
    }
    if (
      !["http:", "https:"].includes(parsed.protocol) ||
      !parsed.host ||
      parsed.username ||
      parsed.password ||
      /[\u0000-\u001F]/.test(selectedReference)
    ) {
      throw new TypeError("URL reference_id is invalid");
    }
  }
  const selectedRevision = referenceRevision === null
    ? null
    : boundedText(referenceRevision, "reference_revision", 256, { allowEmpty: false });
  if (kind === "artifact" && selectedRevision !== null) {
    throw new TypeError("artifact nodes cannot select a mutable revision");
  }
  return { referenceId: selectedReference, referenceRevision: selectedRevision };
}

function normalizeNode(value) {
  strictObject(value, "Canvas node", NODE_FIELDS);
  if (value.schema_version !== 1 || !NODE_KINDS.has(value.node_kind)) {
    throw new TypeError("Canvas node contract is invalid");
  }
  const reference = normalizeReference(
    value.node_kind,
    value.reference_id,
    value.reference_revision
  );
  return {
    schema_version: 1,
    node_id: localIdentifier(value.node_id, "node_id"),
    node_kind: value.node_kind,
    reference_id: reference.referenceId,
    reference_revision: reference.referenceRevision,
    label: boundedText(value.label, "label", 256),
    annotation: boundedText(value.annotation, "annotation", 4096),
    x: finiteNumber(value.x, "x", -1_000_000_000, 1_000_000_000),
    y: finiteNumber(value.y, "y", -1_000_000_000, 1_000_000_000),
    width: finiteNumber(value.width, "width", 1, 1_000_000),
    height: finiteNumber(value.height, "height", 1, 1_000_000),
    z_index: boundedInteger(value.z_index, "z_index", 0, MAX_CANVAS_INTEGER),
    provenance_labels: normalizeLabels(value.provenance_labels, "provenance_labels"),
    permission_labels: normalizeLabels(value.permission_labels, "permission_labels")
  };
}

function normalizeEdge(value) {
  strictObject(value, "Canvas edge", EDGE_FIELDS);
  if (value.schema_version !== 1 || typeof value.directed !== "boolean") {
    throw new TypeError("Canvas edge contract is invalid");
  }
  return {
    schema_version: 1,
    edge_id: localIdentifier(value.edge_id, "edge_id"),
    source_node_id: localIdentifier(value.source_node_id, "source_node_id"),
    target_node_id: localIdentifier(value.target_node_id, "target_node_id"),
    label: boundedText(value.label, "label", 256),
    directed: value.directed
  };
}

function normalizeGroup(value) {
  strictObject(value, "Canvas group", GROUP_FIELDS);
  if (
    value.schema_version !== 1 ||
    typeof value.collapsed !== "boolean" ||
    !Array.isArray(value.node_ids) ||
    value.node_ids.length > MAX_GROUP_MEMBERS
  ) {
    throw new TypeError("Canvas group contract is invalid");
  }
  const nodeIds = value.node_ids.map((item) => localIdentifier(item, "node_id"));
  if (new Set(nodeIds).size !== nodeIds.length) {
    throw new TypeError("Canvas group node_ids contain duplicates");
  }
  return {
    schema_version: 1,
    group_id: localIdentifier(value.group_id, "group_id"),
    label: boundedText(value.label, "label", 256),
    node_ids: nodeIds.slice().sort(),
    collapsed: value.collapsed
  };
}

function optionalArray(value, name, normalizer) {
  if (value === undefined) return [];
  if (!Array.isArray(value) || value.length > MAX_COMMAND_CHANGES) {
    throw new RangeError(`${name} exceeds its command bound`);
  }
  return value.map(normalizer);
}

function normalizedRemovalIds(value, name) {
  const ids = optionalArray(value, name, (item) => localIdentifier(item, name));
  if (new Set(ids).size !== ids.length) throw new TypeError(`${name} contains duplicates`);
  return ids.slice().sort();
}

function normalizeApplyChanges(changes) {
  if (!changes || typeof changes !== "object" || Array.isArray(changes)) {
    throw new TypeError("changes must be an object");
  }
  const allowed = new Set([
    "upsertNodes",
    "removeNodeIds",
    "upsertEdges",
    "removeEdgeIds",
    "upsertGroups",
    "removeGroupIds",
    "name",
    "viewport"
  ]);
  if (Object.keys(changes).some((key) => !allowed.has(key))) {
    throw new TypeError("changes contain unsupported fields");
  }
  const arrays = {
    upsert_nodes: optionalArray(changes.upsertNodes, "upsertNodes", normalizeNode),
    remove_node_ids: normalizedRemovalIds(changes.removeNodeIds, "removeNodeIds"),
    upsert_edges: optionalArray(changes.upsertEdges, "upsertEdges", normalizeEdge),
    remove_edge_ids: normalizedRemovalIds(changes.removeEdgeIds, "removeEdgeIds"),
    upsert_groups: optionalArray(changes.upsertGroups, "upsertGroups", normalizeGroup),
    remove_group_ids: normalizedRemovalIds(changes.removeGroupIds, "removeGroupIds")
  };
  const total = Object.values(arrays).reduce((count, items) => count + items.length, 0);
  if (total > MAX_COMMAND_CHANGES) {
    throw new RangeError("Canvas command exceeds its total change bound");
  }
  for (const [upserts, removals, identity, name] of [
    [arrays.upsert_nodes, arrays.remove_node_ids, "node_id", "node"],
    [arrays.upsert_edges, arrays.remove_edge_ids, "edge_id", "edge"],
    [arrays.upsert_groups, arrays.remove_group_ids, "group_id", "group"]
  ]) {
    const upsertIds = upserts.map((item) => item[identity]);
    if (new Set(upsertIds).size !== upsertIds.length) {
      throw new TypeError(`Canvas ${name} upserts contain duplicates`);
    }
    if (upsertIds.some((item) => removals.includes(item))) {
      throw new TypeError(`Canvas ${name} cannot be upserted and removed together`);
    }
  }
  const payload = {};
  for (const [key, values] of Object.entries(arrays)) {
    if (values.length > 0) payload[key] = values;
  }
  if (Object.hasOwn(changes, "name")) {
    payload.name = changes.name === null
      ? null
      : nonemptyText(changes.name, "name", 256);
  }
  if (Object.hasOwn(changes, "viewport")) {
    payload.viewport = normalizeViewport(changes.viewport);
  }
  return payload;
}

function responseValidation(message, code, validation) {
  try {
    validation();
  } catch (cause) {
    if (cause instanceof CanvasClientError) throw cause;
    throw new CanvasClientError(message, { code, cause });
  }
}

function validateSummary(summary, ownerCapsuleId, sessionId) {
  strictObject(summary, "Canvas summary", [
    "canvas_id", "owner_capsule_id", "session_id", "operation_id", "project_id",
    "name", "lifecycle", "revision", "change_token", "updated_at_ns"
  ]);
  localIdentifier(summary.canvas_id, "canvas_id");
  if (summary.owner_capsule_id !== ownerCapsuleId) {
    throw new TypeError("Canvas summary crossed its owner boundary");
  }
  scopeIdentifier(summary.session_id, "session_id");
  if (sessionId !== null && summary.session_id !== sessionId) {
    throw new TypeError("Canvas summary crossed its session boundary");
  }
  optionalScopeIdentifier(summary.operation_id, "operation_id");
  optionalScopeIdentifier(summary.project_id, "project_id");
  boundedText(summary.name, "name", 256, { allowEmpty: false });
  if (!LIFECYCLES.has(summary.lifecycle)) throw new TypeError("lifecycle is invalid");
  boundedInteger(summary.revision, "revision", 1, MAX_CANVAS_INTEGER);
  token(summary.change_token, "change_token");
  positiveTimestamp(summary.updated_at_ns, "updated_at_ns");
}

function assertDirectoryPage(
  page,
  ownerCapsuleId,
  sessionId,
  afterCanvasId,
  limit
) {
  responseValidation(
    "Canvas directory page is invalid",
    "canvases.client_invalid_directory",
    () => {
      strictObject(page, "Canvas directory page", [
        "generation", "owner_capsule_id", "summaries", "next_after_canvas_id"
      ]);
      token(page.generation, "generation");
      if (page.owner_capsule_id !== ownerCapsuleId) {
        throw new TypeError("Canvas directory crossed its owner boundary");
      }
      if (!Array.isArray(page.summaries) || page.summaries.length > limit) {
        throw new TypeError("Canvas directory summaries are invalid");
      }
      for (const summary of page.summaries) {
        validateSummary(summary, ownerCapsuleId, sessionId);
      }
      const ids = page.summaries.map((item) => item.canvas_id);
      if (
        ids.some((item, index) => index > 0 && ids[index - 1] >= item) ||
        (afterCanvasId !== null && ids.some((item) => item <= afterCanvasId))
      ) {
        throw new TypeError("Canvas directory summaries are not ordered");
      }
      optionalLocalIdentifier(page.next_after_canvas_id, "next_after_canvas_id");
      if (
        page.next_after_canvas_id !== null &&
        page.next_after_canvas_id !== ids[ids.length - 1]
      ) {
        throw new TypeError("Canvas directory cursor is not its page tail");
      }
    }
  );
  return page;
}

function assertSnapshot(snapshot, canvasId) {
  responseValidation(
    "Canvas snapshot is invalid",
    "canvases.client_invalid_snapshot",
    () => {
      strictObject(snapshot, "Canvas snapshot", [
        "schema_version", "generation", "canvas_id", "owner_capsule_id", "session_id",
        "operation_id", "project_id", "name", "lifecycle", "revision", "change_token",
        "created_at_ns", "updated_at_ns", "viewport", "nodes", "edges", "groups"
      ]);
      if (snapshot.schema_version !== 1 || snapshot.canvas_id !== canvasId) {
        throw new TypeError("Canvas snapshot identity is invalid");
      }
      localIdentifier(snapshot.canvas_id, "canvas_id");
      scopeIdentifier(snapshot.owner_capsule_id, "owner_capsule_id");
      scopeIdentifier(snapshot.session_id, "session_id");
      optionalScopeIdentifier(snapshot.operation_id, "operation_id");
      optionalScopeIdentifier(snapshot.project_id, "project_id");
      token(snapshot.generation, "generation");
      token(snapshot.change_token, "change_token");
      boundedText(snapshot.name, "name", 256, { allowEmpty: false });
      if (!LIFECYCLES.has(snapshot.lifecycle)) throw new TypeError("lifecycle is invalid");
      boundedInteger(snapshot.revision, "revision", 1, MAX_CANVAS_INTEGER);
      positiveTimestamp(snapshot.created_at_ns, "created_at_ns");
      positiveTimestamp(snapshot.updated_at_ns, "updated_at_ns");
      if (snapshot.updated_at_ns < snapshot.created_at_ns) {
        throw new TypeError("Canvas snapshot timestamps are reversed");
      }
      normalizeViewport(snapshot.viewport);
      if (
        !Array.isArray(snapshot.nodes) || snapshot.nodes.length > MAX_CANVAS_NODES ||
        !Array.isArray(snapshot.edges) || snapshot.edges.length > MAX_CANVAS_EDGES ||
        !Array.isArray(snapshot.groups) || snapshot.groups.length > MAX_CANVAS_GROUPS
      ) {
        throw new TypeError("Canvas presentation collections are invalid");
      }
      const nodes = snapshot.nodes.map(normalizeNode);
      const edges = snapshot.edges.map(normalizeEdge);
      const groups = snapshot.groups.map(normalizeGroup);
      for (const [values, identity] of [
        [nodes, "node_id"], [edges, "edge_id"], [groups, "group_id"]
      ]) {
        const ids = values.map((item) => item[identity]);
        if (new Set(ids).size !== ids.length) throw new TypeError("Canvas identities repeat");
      }
      const nodeIds = new Set(nodes.map((item) => item.node_id));
      if (edges.some((item) => !nodeIds.has(item.source_node_id) || !nodeIds.has(item.target_node_id))) {
        throw new TypeError("Canvas edge references a missing node");
      }
      if (groups.some((item) => item.node_ids.some((nodeId) => !nodeIds.has(nodeId)))) {
        throw new TypeError("Canvas group references a missing node");
      }
      if (
        snapshot.lifecycle === "deleted" &&
        (nodes.length > 0 || edges.length > 0 || groups.length > 0)
      ) {
        throw new TypeError("Deleted Canvas retained presentation records");
      }
    }
  );
  return snapshot;
}

function validateEvent(event, canvasId) {
  strictObject(event, "Canvas event", [
    "event_id", "canvas_id", "revision", "command_id", "event_type", "lifecycle",
    "changed_node_ids", "changed_edge_ids", "changed_group_ids", "changes_truncated",
    "created_at_ns"
  ]);
  localIdentifier(event.event_id, "event_id");
  if (event.canvas_id !== canvasId) throw new TypeError("Canvas event crossed its boundary");
  boundedInteger(event.revision, "revision", 1, MAX_CANVAS_INTEGER);
  localIdentifier(event.command_id, "command_id");
  if (!EVENT_TYPES.has(event.event_type) || !LIFECYCLES.has(event.lifecycle)) {
    throw new TypeError("Canvas event kind is invalid");
  }
  for (const field of ["changed_node_ids", "changed_edge_ids", "changed_group_ids"]) {
    if (!Array.isArray(event[field]) || event[field].length > MAX_COMMAND_CHANGES) {
      throw new TypeError(`${field} is invalid`);
    }
    const ids = event[field].map((item) => localIdentifier(item, field));
    if (new Set(ids).size !== ids.length) throw new TypeError(`${field} repeats`);
  }
  if (typeof event.changes_truncated !== "boolean") {
    throw new TypeError("changes_truncated is invalid");
  }
  positiveTimestamp(event.created_at_ns, "created_at_ns");
}

function assertEventPage(
  page,
  canvasId,
  afterRevision,
  expectedGeneration,
  limit
) {
  responseValidation(
    "Canvas event page is invalid",
    "canvases.client_invalid_events",
    () => {
      strictObject(page, "Canvas event page", [
        "generation", "canvas_id", "current_revision", "after_revision",
        "oldest_available_revision", "events", "next_after_revision", "has_more",
        "resync_required"
      ]);
      if (page.canvas_id !== canvasId || page.after_revision !== afterRevision) {
        throw new TypeError("Canvas event page identity is invalid");
      }
      token(page.generation, "generation");
      boundedInteger(page.current_revision, "current_revision", 1, MAX_CANVAS_INTEGER);
      boundedInteger(page.oldest_available_revision, "oldest_available_revision", 1, MAX_CANVAS_INTEGER);
      boundedInteger(page.next_after_revision, "next_after_revision", 0, MAX_CANVAS_INTEGER);
      if (
        !Array.isArray(page.events) ||
        page.events.length > limit ||
        typeof page.has_more !== "boolean" ||
        typeof page.resync_required !== "boolean"
      ) {
        throw new TypeError("Canvas event page fields are invalid");
      }
      for (const event of page.events) validateEvent(event, canvasId);
      if (page.resync_required) {
        if (
          page.events.length !== 0 ||
          page.has_more ||
          page.next_after_revision !== page.current_revision
        ) {
          throw new TypeError("Canvas resync page is inconsistent");
        }
        return;
      }
      if (expectedGeneration !== null && page.generation !== expectedGeneration) {
        throw new TypeError("Canvas generation changed without resync");
      }
      if (
        page.oldest_available_revision > page.current_revision ||
        afterRevision < page.oldest_available_revision - 1 ||
        afterRevision > page.current_revision
      ) {
        throw new TypeError("Canvas event history requires an unreported resync");
      }
      let expectedRevision = afterRevision + 1;
      for (const event of page.events) {
        if (event.revision !== expectedRevision || event.revision > page.current_revision) {
          throw new TypeError("Canvas event revisions are not contiguous");
        }
        expectedRevision += 1;
      }
      const expectedNext = page.events.length > 0
        ? page.events[page.events.length - 1].revision
        : afterRevision;
      if (
        page.next_after_revision !== expectedNext ||
        (page.has_more && page.events.length !== limit) ||
        (!page.has_more && page.next_after_revision !== page.current_revision)
      ) {
        throw new TypeError("Canvas event cursor is inconsistent");
      }
    }
  );
  return page;
}

function assertReceipt(receipt, canvasId, commandId) {
  responseValidation(
    "Canvas mutation receipt is invalid",
    "canvases.client_invalid_receipt",
    () => {
      strictObject(receipt, "Canvas mutation receipt", [
        "canvas_id", "revision", "change_token", "lifecycle", "command_id", "replayed"
      ]);
      localIdentifier(receipt.canvas_id, "canvas_id");
      if (canvasId !== null && receipt.canvas_id !== canvasId) {
        throw new TypeError("Canvas mutation receipt crossed its Canvas boundary");
      }
      if (receipt.command_id !== commandId) {
        throw new TypeError("Canvas mutation receipt command differs");
      }
      boundedInteger(receipt.revision, "revision", 1, MAX_CANVAS_INTEGER);
      token(receipt.change_token, "change_token");
      if (!LIFECYCLES.has(receipt.lifecycle) || typeof receipt.replayed !== "boolean") {
        throw new TypeError("Canvas mutation receipt state is invalid");
      }
    }
  );
  return receipt;
}

function isConflict(error) {
  return error?.status === 409 || error?.code === "canvases.conflict";
}

export class CanvasClientError extends Error {
  constructor(message, { code = "canvases.client_error", cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "CanvasClientError";
    this.code = code;
  }
}

export class CanvasClient {
  constructor(
    applicationClient,
    { requestTimeoutMs = 5000, maxActiveRequests = MAX_ACTIVE_REQUESTS } = {}
  ) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") {
      throw new TypeError("applicationClient must provide invoke()");
    }
    this._applicationClient = applicationClient;
    this._requestTimeoutMs = boundedInteger(
      requestTimeoutMs,
      "requestTimeoutMs",
      1,
      15 * 60 * 1000
    );
    this._maxActiveRequests = boundedInteger(
      maxActiveRequests,
      "maxActiveRequests",
      1,
      MAX_ACTIVE_REQUESTS
    );
    this._activeControllers = new Set();
    this._documents = new Set();
    this._disposed = false;
  }

  get disposed() {
    return this._disposed;
  }

  directoryPage(
    {
      ownerCapsuleId,
      sessionId = null,
      afterCanvasId = null,
      limit = MAX_DIRECTORY_PAGE,
      includeDeleted = false,
      signal = null
    } = {}
  ) {
    const owner = scopeIdentifier(ownerCapsuleId, "ownerCapsuleId");
    const selectedLimit = boundedInteger(limit, "limit", 1, MAX_DIRECTORY_PAGE);
    if (typeof includeDeleted !== "boolean") throw new TypeError("includeDeleted must be boolean");
    const query = new URLSearchParams();
    query.set("action", "directory");
    query.set("owner_capsule_id", owner);
    const selectedSession = optionalScopeIdentifier(sessionId, "sessionId");
    const selectedAfter = optionalLocalIdentifier(afterCanvasId, "afterCanvasId");
    if (selectedSession !== null) query.set("session_id", selectedSession);
    if (selectedAfter !== null) query.set("after_canvas_id", selectedAfter);
    query.set("limit", String(selectedLimit));
    query.set("include_deleted", String(includeDeleted));
    return this._invoke(`${CANVAS_PATH}?${query.toString()}`, { signal })
      .then((page) => assertDirectoryPage(
        page,
        owner,
        selectedSession,
        selectedAfter,
        selectedLimit
      ));
  }

  async directory(
    {
      ownerCapsuleId,
      sessionId = null,
      includeDeleted = false,
      pageSize = MAX_DIRECTORY_PAGE,
      maxPages = MAX_DIRECTORY_PAGES,
      signal = null
    } = {}
  ) {
    const selectedPageSize = boundedInteger(
      pageSize,
      "pageSize",
      1,
      MAX_DIRECTORY_PAGE
    );
    const selectedMaxPages = boundedInteger(
      maxPages,
      "maxPages",
      1,
      MAX_DIRECTORY_PAGES
    );
    const owner = scopeIdentifier(ownerCapsuleId, "ownerCapsuleId");
    const summaries = [];
    let generation = null;
    let afterCanvasId = null;
    for (let pageIndex = 0; pageIndex < selectedMaxPages; pageIndex += 1) {
      const page = await this.directoryPage({
        ownerCapsuleId: owner,
        sessionId,
        afterCanvasId,
        limit: selectedPageSize,
        includeDeleted,
        signal
      });
      if (generation !== null && generation !== page.generation) {
        throw new CanvasClientError("Canvas directory generation changed during paging", {
          code: "canvases.client_directory_resync"
        });
      }
      generation = page.generation;
      summaries.push(...page.summaries);
      if (page.next_after_canvas_id === null) {
        return Object.freeze({
          generation,
          owner_capsule_id: owner,
          summaries,
          next_after_canvas_id: null,
          pages: pageIndex + 1,
          truncated: false
        });
      }
      if (page.next_after_canvas_id === afterCanvasId) {
        throw new CanvasClientError("Canvas directory cursor did not advance", {
          code: "canvases.client_directory_cursor_stalled"
        });
      }
      afterCanvasId = page.next_after_canvas_id;
    }
    return Object.freeze({
      generation,
      owner_capsule_id: owner,
      summaries,
      next_after_canvas_id: afterCanvasId,
      pages: selectedMaxPages,
      truncated: true
    });
  }

  snapshot(canvasId, { signal = null } = {}) {
    const selectedCanvasId = localIdentifier(canvasId, "canvasId");
    const query = new URLSearchParams();
    query.set("action", "snapshot");
    query.set("canvas_id", selectedCanvasId);
    return this._invoke(`${CANVAS_PATH}?${query.toString()}`, { signal })
      .then((snapshot) => assertSnapshot(snapshot, selectedCanvasId));
  }

  events(
    canvasId,
    {
      afterRevision,
      expectedGeneration = null,
      limit = MAX_EVENT_PAGE,
      signal = null
    } = {}
  ) {
    const selectedCanvasId = localIdentifier(canvasId, "canvasId");
    const selectedRevision = boundedInteger(
      afterRevision,
      "afterRevision",
      0,
      MAX_CANVAS_INTEGER
    );
    const selectedLimit = boundedInteger(limit, "limit", 1, MAX_EVENT_PAGE);
    const query = new URLSearchParams();
    query.set("action", "events");
    query.set("canvas_id", selectedCanvasId);
    query.set("after_revision", String(selectedRevision));
    const generation = optionalToken(expectedGeneration, "expectedGeneration");
    if (generation !== null) query.set("expected_generation", generation);
    query.set("limit", String(selectedLimit));
    return this._invoke(`${CANVAS_PATH}?${query.toString()}`, { signal })
      .then((page) => assertEventPage(
        page,
        selectedCanvasId,
        selectedRevision,
        generation,
        selectedLimit
      ));
  }

  create(
    {
      ownerCapsuleId,
      sessionId,
      name,
      commandId,
      operationId = null,
      projectId = null,
      canvasId = null,
      signal = null
    } = {}
  ) {
    const payload = {
      action: "create",
      owner_capsule_id: scopeIdentifier(ownerCapsuleId, "ownerCapsuleId"),
      session_id: scopeIdentifier(sessionId, "sessionId"),
      name: nonemptyText(name, "name", 256),
      command_id: localIdentifier(commandId, "commandId")
    };
    const optional = {
      operation_id: optionalScopeIdentifier(operationId, "operationId"),
      project_id: optionalScopeIdentifier(projectId, "projectId"),
      canvas_id: optionalLocalIdentifier(canvasId, "canvasId")
    };
    for (const [key, value] of Object.entries(optional)) {
      if (value !== null) payload[key] = value;
    }
    return this._invoke(CANVAS_ACTIONS_PATH, {
      method: "POST",
      body: payload,
      signal
    }).then((receipt) => assertReceipt(
      receipt,
      optional.canvas_id,
      payload.command_id
    ));
  }

  apply(
    canvasId,
    {
      expectedRevision,
      expectedChangeToken,
      commandId,
      changes,
      signal = null
    } = {}
  ) {
    const selectedCanvasId = localIdentifier(canvasId, "canvasId");
    const selectedCommandId = localIdentifier(commandId, "commandId");
    const payload = {
      action: "apply",
      canvas_id: selectedCanvasId,
      expected_revision: boundedInteger(
        expectedRevision,
        "expectedRevision",
        1,
        MAX_CANVAS_INTEGER
      ),
      expected_change_token: token(expectedChangeToken, "expectedChangeToken"),
      command_id: selectedCommandId,
      ...normalizeApplyChanges(changes)
    };
    return this._invoke(CANVAS_ACTIONS_PATH, {
      method: "POST",
      body: payload,
      signal
    }).then((receipt) => assertReceipt(receipt, selectedCanvasId, selectedCommandId));
  }

  transition(
    canvasId,
    {
      lifecycle,
      expectedRevision,
      expectedChangeToken,
      commandId,
      confirmation = null,
      signal = null
    } = {}
  ) {
    const selectedCanvasId = localIdentifier(canvasId, "canvasId");
    const selectedCommandId = localIdentifier(commandId, "commandId");
    if (!LIFECYCLES.has(lifecycle)) throw new TypeError("lifecycle is invalid");
    if (lifecycle === "deleted" && confirmation !== `delete:${selectedCanvasId}`) {
      throw new TypeError("Enter the deletion confirmation shown for this Canvas.");
    }
    const payload = {
      action: "transition",
      canvas_id: selectedCanvasId,
      lifecycle,
      expected_revision: boundedInteger(
        expectedRevision,
        "expectedRevision",
        1,
        MAX_CANVAS_INTEGER
      ),
      expected_change_token: token(expectedChangeToken, "expectedChangeToken"),
      command_id: selectedCommandId
    };
    if (confirmation !== null) {
      payload.confirmation = nonemptyText(confirmation, "confirmation", 256);
    }
    return this._invoke(CANVAS_ACTIONS_PATH, {
      method: "POST",
      body: payload,
      signal
    }).then((receipt) => assertReceipt(receipt, selectedCanvasId, selectedCommandId));
  }

  openDocument(canvasId, options = {}) {
    this._assertUsable();
    const documentClient = new CanvasDocumentClient(this, canvasId, options);
    this._documents.add(documentClient);
    documentClient._onDispose = () => this._documents.delete(documentClient);
    return documentClient;
  }

  dispose() {
    if (this._disposed) return false;
    this._disposed = true;
    for (const documentClient of [...this._documents]) documentClient.dispose();
    for (const controller of this._activeControllers) controller.abort();
    this._documents.clear();
    return true;
  }

  _invoke(path, { method = "GET", body = undefined, signal = null } = {}) {
    this._assertUsable();
    if (this._activeControllers.size >= this._maxActiveRequests) {
      throw new CanvasClientError("Canvas client concurrency limit reached", {
        code: "canvases.client_concurrency_limit"
      });
    }
    const controller = new AbortController();
    const relay = () => controller.abort();
    if (signal?.aborted) controller.abort();
    else signal?.addEventListener("abort", relay, { once: true });
    this._activeControllers.add(controller);
    return Promise.resolve().then(() => this._applicationClient.invoke(path, {
      method,
      body,
      timeoutMs: this._requestTimeoutMs,
      signal: controller.signal
    })).finally(() => {
      signal?.removeEventListener("abort", relay);
      this._activeControllers.delete(controller);
    });
  }

  _assertUsable() {
    if (this._disposed) {
      throw new CanvasClientError("Canvas client is disposed", {
        code: "canvases.client_disposed"
      });
    }
  }
}

export class CanvasDocumentClient {
  constructor(
    canvasClient,
    canvasId,
    {
      eventLimit = MAX_EVENT_PAGE,
      maxSubscribers = MAX_DOCUMENT_SUBSCRIBERS,
      maxMutationQueue = MAX_DOCUMENT_MUTATION_QUEUE,
      onSubscriberError = () => {}
    } = {}
  ) {
    if (!(canvasClient instanceof CanvasClient)) {
      throw new TypeError("canvasClient must be CanvasClient");
    }
    this._canvasClient = canvasClient;
    this.canvasId = localIdentifier(canvasId, "canvasId");
    this._eventLimit = boundedInteger(eventLimit, "eventLimit", 1, MAX_EVENT_PAGE);
    this._maxSubscribers = boundedInteger(
      maxSubscribers,
      "maxSubscribers",
      1,
      MAX_DOCUMENT_SUBSCRIBERS
    );
    this._maxMutationQueue = boundedInteger(
      maxMutationQueue,
      "maxMutationQueue",
      1,
      MAX_DOCUMENT_MUTATION_QUEUE
    );
    if (typeof onSubscriberError !== "function") {
      throw new TypeError("onSubscriberError must be a function");
    }
    this._onSubscriberError = onSubscriberError;
    this._snapshot = null;
    this._refreshPromise = null;
    this._eventPromise = null;
    this._mutationTail = Promise.resolve();
    this._queuedMutations = 0;
    this._activeControllers = new Set();
    this._subscribers = new Map();
    this._nextSubscriberId = 1;
    this._epoch = 0;
    this._disposed = false;
    this._onDispose = null;
  }

  get snapshotState() {
    return this._snapshot;
  }

  get disposed() {
    return this._disposed;
  }

  subscribe(listener, { emitCurrent = true } = {}) {
    this._assertUsable();
    if (typeof listener !== "function") throw new TypeError("listener must be a function");
    if (this._subscribers.size >= this._maxSubscribers) {
      throw new CanvasClientError("Canvas document subscriber limit reached", {
        code: "canvases.client_subscriber_limit"
      });
    }
    const id = this._nextSubscriberId++;
    this._subscribers.set(id, listener);
    if (emitCurrent && this._snapshot !== null) this._notify(listener, this._snapshot, null);
    let active = true;
    return () => {
      if (!active) return false;
      active = false;
      return this._subscribers.delete(id);
    };
  }

  refresh({ signal = null } = {}) {
    this._assertUsable();
    if (this._refreshPromise !== null) return this._refreshPromise;
    const epoch = this._epoch;
    const { controller, unlink } = this._ownedController(signal);
    const previous = this._snapshot;
    let run;
    try {
      run = this._canvasClient.snapshot(this.canvasId, {
        signal: controller.signal
      }).then((snapshot) => {
        if (this._disposed || epoch !== this._epoch) return this._snapshot;
        this._snapshot = snapshot;
        if (snapshot !== previous) this._notifyAll(snapshot, previous);
        return snapshot;
      });
    } catch (error) {
      unlink();
      this._activeControllers.delete(controller);
      return Promise.reject(error);
    }
    const tracked = run.finally(() => {
      unlink();
      this._activeControllers.delete(controller);
      if (this._refreshPromise === tracked) this._refreshPromise = null;
    });
    this._refreshPromise = tracked;
    return tracked;
  }

  checkForChanges({ signal = null } = {}) {
    this._assertUsable();
    if (this._eventPromise !== null) return this._eventPromise;
    const run = this._checkForChanges(signal);
    const tracked = run.finally(() => {
      if (this._eventPromise === tracked) this._eventPromise = null;
    });
    this._eventPromise = tracked;
    return tracked;
  }

  apply({ commandId, changes, signal = null } = {}) {
    return this._enqueueMutation(signal, async (ownedSignal) => {
      const current = this._snapshot ?? await this.refresh({ signal: ownedSignal });
      try {
        const receipt = await this._canvasClient.apply(this.canvasId, {
          expectedRevision: current.revision,
          expectedChangeToken: current.change_token,
          commandId,
          changes,
          signal: ownedSignal
        });
        await this._refreshAfterExternalChange(ownedSignal);
        return receipt;
      } catch (error) {
        if (isConflict(error)) await this._refreshAfterExternalChange(ownedSignal);
        throw error;
      }
    });
  }

  transition({ lifecycle, commandId, confirmation = null, signal = null } = {}) {
    return this._enqueueMutation(signal, async (ownedSignal) => {
      const current = this._snapshot ?? await this.refresh({ signal: ownedSignal });
      try {
        const receipt = await this._canvasClient.transition(this.canvasId, {
          lifecycle,
          expectedRevision: current.revision,
          expectedChangeToken: current.change_token,
          commandId,
          confirmation,
          signal: ownedSignal
        });
        await this._refreshAfterExternalChange(ownedSignal);
        return receipt;
      } catch (error) {
        if (isConflict(error)) await this._refreshAfterExternalChange(ownedSignal);
        throw error;
      }
    });
  }

  dispose() {
    if (this._disposed) return false;
    this._disposed = true;
    this._epoch += 1;
    for (const controller of this._activeControllers) controller.abort();
    this._activeControllers.clear();
    this._subscribers.clear();
    this._snapshot = null;
    this._onDispose?.();
    this._onDispose = null;
    return true;
  }

  async _checkForChanges(signal) {
    const current = this._snapshot ?? await this.refresh({ signal });
    const { controller, unlink } = this._ownedController(signal);
    try {
      const page = await this._canvasClient.events(this.canvasId, {
        afterRevision: current.revision,
        expectedGeneration: current.generation,
        limit: this._eventLimit,
        signal: controller.signal
      });
      if (this._disposed) return this._snapshot;
      const requiresSnapshot =
        page.generation !== current.generation ||
        page.resync_required ||
        page.has_more ||
        page.current_revision !== current.revision ||
        page.events.length > 0 ||
        page.events.some((event) => event?.changes_truncated === true);
      if (!requiresSnapshot) return this._snapshot ?? current;
      return this._refreshAfterExternalChange(controller.signal);
    } finally {
      unlink();
      this._activeControllers.delete(controller);
    }
  }

  _enqueueMutation(signal, task) {
    this._assertUsable();
    if (this._queuedMutations >= this._maxMutationQueue) {
      throw new CanvasClientError("Canvas document mutation queue is full", {
        code: "canvases.client_mutation_queue_full"
      });
    }
    this._queuedMutations += 1;
    const { controller, unlink } = this._ownedController(signal);
    const run = this._mutationTail.then(() => {
      this._assertUsable();
      return task(controller.signal);
    });
    const tracked = run.finally(() => {
      this._queuedMutations -= 1;
      unlink();
      this._activeControllers.delete(controller);
    });
    this._mutationTail = tracked.catch(() => {});
    return tracked;
  }

  async _refreshAfterExternalChange(signal) {
    const prior = this._refreshPromise;
    if (prior !== null) {
      try {
        await prior;
      } catch (error) {
        if (signal?.aborted || this._disposed) throw error;
        // A fresh authoritative read below supersedes the failed earlier read.
      }
    }
    this._assertUsable();
    return this.refresh({ signal });
  }

  _ownedController(signal) {
    const controller = new AbortController();
    const relay = () => controller.abort();
    if (signal?.aborted) controller.abort();
    else signal?.addEventListener("abort", relay, { once: true });
    this._activeControllers.add(controller);
    return {
      controller,
      unlink: () => signal?.removeEventListener("abort", relay)
    };
  }

  _notifyAll(snapshot, previous) {
    for (const listener of this._subscribers.values()) {
      this._notify(listener, snapshot, previous);
    }
  }

  _notify(listener, snapshot, previous) {
    try {
      listener(snapshot, previous);
    } catch (error) {
      try {
        this._onSubscriberError(error);
      } catch (_ignored) {
        // One presentation observer cannot break the document client.
      }
    }
  }

  _assertUsable() {
    if (this._disposed) {
      throw new CanvasClientError("Canvas document client is disposed", {
        code: "canvases.client_document_disposed"
      });
    }
  }
}

export const CANVAS_CLIENT_LIMITS = Object.freeze({
  maximumDirectoryPage: MAX_DIRECTORY_PAGE,
  maximumDirectoryPages: MAX_DIRECTORY_PAGES,
  maximumEventPage: MAX_EVENT_PAGE,
  maximumCommandChanges: MAX_COMMAND_CHANGES,
  maximumActiveRequests: MAX_ACTIVE_REQUESTS,
  maximumDocumentMutationQueue: MAX_DOCUMENT_MUTATION_QUEUE
});
