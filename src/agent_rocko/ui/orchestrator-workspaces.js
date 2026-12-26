"use strict";
import {errorState,loadingState} from "./ui-states.js";

import { createWorkflowPanel } from "./orchestration-workflow-panel.js";
import { createOrchestrationRunPanel } from "./orchestration-run-panel.js";
import { createExecutionHistoryPanel } from "./execution-history-panel.js";
import { createCapsuleMemoryPanel } from "./capsule-memory-panel.js";
import { projectCapsuleIdentity } from "./orchestrator-client.js";
import { createModelSwitchDialog } from "./model-switch-dialog.js";
import { sessionContextRows } from "./session-context-status.js";
import { artifactTitle, artifactReferenceTitle } from "./ui-presentation.js";

import {
  buildManageGovernanceControls,
  buildProcessGovernanceControls,
  buildTeamGovernanceControls
} from "./governance-workspaces.js";

const GRAPH_PATH = "/orchestrators?action=snapshot&view=directory&time_format=decimal";
const HARNESS_CHAT_CAPABILITY_ID = "harness.chat";
const ORCHESTRATORS_READ_CAPABILITY_ID = "orchestrators.read";
const GRAPH_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/;
const PRODUCT_ARTIFACT_ID = /^sha256:[0-9a-f]{64}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const CAPSULE_KINDS = new Set([
  "master_orchestrator", "sub_orchestrator", "worker", "verifier", "reviewer"
]);
const CAPSULE_STATES = new Set([
  "active", "waiting", "paused", "passivated", "completed", "failed",
  "cancelled", "archived"
]);
const MAXIMUMS = Object.freeze({
  capsules: 16384,
  grants: 8192,
  teams: 1024,
  goals: 4096,
  schedules: 4096,
  mailboxes: 16384,
  collection: 256,
  mailboxMessages: 128,
  canvasPages: 2,
  canvasPageSize: 24,
  visibleRecords: 100,
  visibleArtifacts: 256,
  visibleSourcesPerArtifact: 32,
  visibleJobs: 50,
  visibleEvents: 50,
  jsonCharacters: 12_000
});

export const ORCHESTRATOR_WORKSPACE_LIMITS = MAXIMUMS;

export class OrchestratorWorkspaceError extends Error {
  constructor(message, code = "orchestrator_workspace.invalid_response") {
    super(message);
    this.name = "OrchestratorWorkspaceError";
    this.code = code;
  }
}

function fail(message, code) {
  throw new OrchestratorWorkspaceError(message, code);
}

function object(value, field) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    fail(`${field} must be an object`);
  }
  return value;
}

function exactFields(value, fields, field) {
  const selected = object(value, field);
  const actual = Object.keys(selected).sort();
  const expected = [...fields].sort();
  if (actual.length !== expected.length || actual.some((name, index) => name !== expected[index])) {
    fail(`${field} fields differ from the durable graph contract`);
  }
  return selected;
}

function identifier(value, field) {
  if (typeof value !== "string" || !GRAPH_ID.test(value)) fail(`${field} is invalid`);
  return value;
}

function optionalIdentifier(value, field) {
  return value === null ? null : identifier(value, field);
}

function integer(value, field, minimum = 0) {
  if (typeof value !== "number" || !Number.isInteger(value) || !Number.isFinite(value) || value < minimum) {
    fail(`${field} is invalid`);
  }
  return value;
}

function editableNanoseconds(value, field) {
  if (typeof value === "number" && Number.isSafeInteger(value) && value > 0) return value;
  if (typeof value !== "string" || !/^[1-9][0-9]{0,18}$/.test(value) || BigInt(value) > 9223372036854775807n) {
    fail(`${field} must be an exact positive nanosecond decimal`);
  }
  return value;
}

function text(value, field, { empty = false, maximumBytes = 16 * 1024 } = {}) {
  if (
    typeof value !== "string" || (!empty && value.length === 0) ||
    new TextEncoder().encode(value).byteLength > maximumBytes
  ) fail(`${field} is invalid`);
  return value;
}

function uniqueIdentifiers(value, field, maximum = MAXIMUMS.collection) {
  if (!Array.isArray(value) || value.length > maximum) fail(`${field} exceeds its item bound`);
  const selected = value.map((item) => identifier(item, field));
  if (new Set(selected).size !== selected.length) fail(`${field} contains duplicates`);
  return selected;
}

function boundedArray(value, field, maximum) {
  if (!Array.isArray(value) || value.length > maximum) fail(`${field} exceeds its item bound`);
  return value;
}

function validateSession(value, field) {
  const session = exactFields(
    value,
    ["schema_version", "service_id", "build_id", "instance_id", "session_id"],
    field
  );
  if (session.schema_version !== 1) fail(`${field}.schema_version is unsupported`);
  for (const name of ["service_id", "build_id", "instance_id", "session_id"]) {
    text(session[name], `${field}.${name}`, { maximumBytes: 4096 });
  }
  return session;
}

function validateCapsule(value, graphId, index) {
  const field = `graph.capsules[${index}]`;
  const capsule = exactFields(value, [
    "schema_version", "graph_id", "capsule_id", "session", "capsule_kind",
    "origin", "parent_capsule_id", "name", "objective", "status",
    "isolation_level", "revision", "created_at_ns", "updated_at_ns",
    "checkpoint_id", "project_ids", "capability_ids", "can_create_children",
    "max_descendant_depth", "model_route_ref"
  ], field);
  if (capsule.schema_version !== 1 || capsule.graph_id !== graphId) fail(`${field} identity is invalid`);
  identifier(capsule.capsule_id, `${field}.capsule_id`);
  validateSession(capsule.session, `${field}.session`);
  if (!CAPSULE_KINDS.has(capsule.capsule_kind)) fail(`${field}.capsule_kind is unsupported`);
  if (!["system", "user", "delegated"].includes(capsule.origin)) fail(`${field}.origin is unsupported`);
  optionalIdentifier(capsule.parent_capsule_id, `${field}.parent_capsule_id`);
  if (capsule.parent_capsule_id === capsule.capsule_id) fail(`${field} cannot parent itself`);
  text(capsule.name, `${field}.name`);
  text(capsule.objective, `${field}.objective`);
  if (!CAPSULE_STATES.has(capsule.status)) fail(`${field}.status is unsupported`);
  identifier(capsule.isolation_level, `${field}.isolation_level`);
  integer(capsule.revision, `${field}.revision`);
  integer(capsule.created_at_ns, `${field}.created_at_ns`, 1);
  integer(capsule.updated_at_ns, `${field}.updated_at_ns`, 1);
  optionalIdentifier(capsule.checkpoint_id, `${field}.checkpoint_id`);
  uniqueIdentifiers(capsule.project_ids, `${field}.project_ids`);
  uniqueIdentifiers(capsule.capability_ids, `${field}.capability_ids`);
  if (typeof capsule.can_create_children !== "boolean") fail(`${field}.can_create_children is invalid`);
  integer(capsule.max_descendant_depth, `${field}.max_descendant_depth`);
  optionalIdentifier(capsule.model_route_ref, `${field}.model_route_ref`);
  return capsule;
}

function validateGrant(value, graphId, index) {
  const field = `graph.grants[${index}]`;
  const grant = exactFields(value, [
    "schema_version", "graph_id", "grant_id", "subject_capsule_id",
    "grantee_kind", "grantee_id", "scope_kind", "scope_id", "permissions",
    "created_at_ns", "expires_at_ns", "revoked_at_ns", "revision"
  ], field);
  if (grant.schema_version !== 1 || grant.graph_id !== graphId) fail(`${field} identity is invalid`);
  for (const name of ["grant_id", "subject_capsule_id", "grantee_id", "scope_kind", "scope_id"]) {
    identifier(grant[name], `${field}.${name}`);
  }
  if (!["user", "capsule"].includes(grant.grantee_kind)) fail(`${field}.grantee_kind is unsupported`);
  uniqueIdentifiers(grant.permissions, `${field}.permissions`, 32);
  integer(grant.created_at_ns, `${field}.created_at_ns`, 1);
  if (grant.expires_at_ns !== null) integer(grant.expires_at_ns, `${field}.expires_at_ns`, 1);
  if (grant.revoked_at_ns !== null) integer(grant.revoked_at_ns, `${field}.revoked_at_ns`, 1);
  integer(grant.revision, `${field}.revision`);
  return grant;
}

function validateTeam(value, graphId, index) {
  const field = `graph.teams[${index}]`;
  const team = exactFields(value, [
    "schema_version", "graph_id", "team_id", "name", "coordinator_capsule_id",
    "member_capsule_ids", "project_ids", "revision"
  ], field);
  if (team.schema_version !== 1 || team.graph_id !== graphId) fail(`${field} identity is invalid`);
  identifier(team.team_id, `${field}.team_id`);
  text(team.name, `${field}.name`);
  identifier(team.coordinator_capsule_id, `${field}.coordinator_capsule_id`);
  const members = uniqueIdentifiers(team.member_capsule_ids, `${field}.member_capsule_ids`);
  if (!members.includes(team.coordinator_capsule_id)) fail(`${field} omits its coordinator`);
  uniqueIdentifiers(team.project_ids, `${field}.project_ids`);
  integer(team.revision, `${field}.revision`);
  return team;
}

function validateGoal(value, graphId, index) {
  const field = `graph.goals[${index}]`;
  const goal = exactFields(value, [
    "schema_version", "graph_id", "goal_id", "owner_capsule_id", "parent_goal_id",
    "objective", "state", "acceptance_check_ids", "created_at_ns", "deadline_at_ns",
    "revision"
  ], field);
  if (goal.schema_version !== 1 || goal.graph_id !== graphId) fail(`${field} identity is invalid`);
  identifier(goal.goal_id, `${field}.goal_id`);
  identifier(goal.owner_capsule_id, `${field}.owner_capsule_id`);
  optionalIdentifier(goal.parent_goal_id, `${field}.parent_goal_id`);
  text(goal.objective, `${field}.objective`);
  if (!["planned", "active", "blocked", "completed", "cancelled"].includes(goal.state)) {
    fail(`${field}.state is unsupported`);
  }
  uniqueIdentifiers(goal.acceptance_check_ids, `${field}.acceptance_check_ids`);
  integer(goal.created_at_ns, `${field}.created_at_ns`, 1);
  if (goal.deadline_at_ns !== null) editableNanoseconds(goal.deadline_at_ns, `${field}.deadline_at_ns`);
  integer(goal.revision, `${field}.revision`);
  return goal;
}

function validateSchedule(value, graphId, index) {
  const field = `graph.schedules[${index}]`;
  const schedule = exactFields(value, [
    "schema_version", "graph_id", "schedule_id", "owner_capsule_id", "goal_id",
    "schedule_kind", "interval_ns", "next_due_at_ns", "enabled", "revision"
  ], field);
  if (schedule.schema_version !== 1 || schedule.graph_id !== graphId) fail(`${field} identity is invalid`);
  for (const name of ["schedule_id", "owner_capsule_id", "goal_id"]) identifier(schedule[name], `${field}.${name}`);
  if (!["once", "interval"].includes(schedule.schedule_kind)) fail(`${field}.schedule_kind is unsupported`);
  if (schedule.interval_ns !== null) editableNanoseconds(schedule.interval_ns, `${field}.interval_ns`);
  editableNanoseconds(schedule.next_due_at_ns, `${field}.next_due_at_ns`);
  if (typeof schedule.enabled !== "boolean") fail(`${field}.enabled is invalid`);
  integer(schedule.revision, `${field}.revision`);
  return schedule;
}

function validateMailbox(value, index, directory = false) {
  const field = `graph.mailboxes[${index}]`;
  const mailbox = exactFields(
    value,
    ["schema_version", "session", "owner_agent_id", "revision", "next_sequence", directory ? "message_count" : "messages"],
    field
  );
  if (mailbox.schema_version !== 1) fail(`${field}.schema_version is unsupported`);
  validateSession(mailbox.session, `${field}.session`);
  identifier(mailbox.owner_agent_id, `${field}.owner_agent_id`);
  integer(mailbox.revision, `${field}.revision`);
  integer(mailbox.next_sequence, `${field}.next_sequence`, 1);
  if (directory) {
    integer(mailbox.message_count, `${field}.message_count`);
    if (mailbox.message_count > MAXIMUMS.mailboxMessages) fail(`${field}.message_count exceeds its bound`);
  } else {
    boundedArray(mailbox.messages, `${field}.messages`, MAXIMUMS.mailboxMessages);
  }
  return mailbox;
}

function unique(values, field, identity) {
  const selected = values.map(identity);
  if (new Set(selected).size !== selected.length) fail(`${field} identities are not unique`);
}

export function validateOrchestratorGraphSnapshot(value) {
  const directory = value?.view === "directory";
  const graph = exactFields(value, [
    "schema_version", "graph_id", "revision", "capsules", "grants", "teams",
    "goals", "schedules", "mailboxes", "last_event_hash", ...(directory ? ["view"] : []),
    ...(directory && Object.hasOwn(value, "full_content_visible") ? ["full_content_visible"] : []),
    ...(directory && Object.hasOwn(value, "checkpoint") ? ["checkpoint"] : [])
  ], "graph");
  if (graph.schema_version !== 1) fail("graph.schema_version is unsupported");
  if (Object.hasOwn(graph, "full_content_visible") && typeof graph.full_content_visible !== "boolean") {
    fail("graph.full_content_visible must be boolean");
  }
  if (Object.hasOwn(graph, "checkpoint")) {
    const checkpoint = exactFields(graph.checkpoint, ["state", "revision", "restored", "verified_events", "replayed_events"], "checkpoint");
    if (!["missing", "disabled", "available", "captured", "busy", "write_failed", "unavailable"].includes(checkpoint.state) || typeof checkpoint.restored !== "boolean") fail("graph checkpoint state is invalid");
    for (const field of ["revision", "verified_events", "replayed_events"]) integer(checkpoint[field], `checkpoint.${field}`);
  }
  const graphId = identifier(graph.graph_id, "graph.graph_id");
  integer(graph.revision, "graph.revision");
  const capsules = boundedArray(graph.capsules, "graph.capsules", MAXIMUMS.capsules)
    .map((item, index) => validateCapsule(item, graphId, index));
  const grants = boundedArray(graph.grants, "graph.grants", MAXIMUMS.grants)
    .map((item, index) => validateGrant(item, graphId, index));
  const teams = boundedArray(graph.teams, "graph.teams", MAXIMUMS.teams)
    .map((item, index) => validateTeam(item, graphId, index));
  const goals = boundedArray(graph.goals, "graph.goals", MAXIMUMS.goals)
    .map((item, index) => validateGoal(item, graphId, index));
  const schedules = boundedArray(graph.schedules, "graph.schedules", MAXIMUMS.schedules)
    .map((item, index) => validateSchedule(item, graphId, index));
  const mailboxes = boundedArray(graph.mailboxes, "graph.mailboxes", MAXIMUMS.mailboxes)
    .map((item, index) => validateMailbox(item, index, directory));
  if (graph.last_event_hash !== null && (typeof graph.last_event_hash !== "string" || !SHA256.test(graph.last_event_hash))) {
    fail("graph.last_event_hash is invalid");
  }
  unique(capsules, "capsule", (item) => item.capsule_id);
  unique(grants, "grant", (item) => item.grant_id);
  unique(teams, "team", (item) => item.team_id);
  unique(goals, "goal", (item) => item.goal_id);
  unique(schedules, "schedule", (item) => item.schedule_id);
  unique(mailboxes, "mailbox", (item) => item.owner_agent_id);
  const capsuleIds = new Set(capsules.map((item) => item.capsule_id));
  if (mailboxes.length !== capsules.length || mailboxes.some((item) => !capsuleIds.has(item.owner_agent_id))) {
    fail("graph mailboxes do not match capsule identities");
  }
  return graph;
}

export function projectSelectedOrchestrator(graphValue, capsuleId) {
  const graph = validateOrchestratorGraphSnapshot(graphValue);
  const selectedId = identifier(capsuleId, "capsuleId");
  const capsule = graph.capsules.find((item) => item.capsule_id === selectedId);
  if (!capsule) fail("selected capsule is absent from the durable graph", "orchestrator_workspace.capsule_missing");
  const parent = capsule.parent_capsule_id === null
    ? null
    : graph.capsules.find((item) => item.capsule_id === capsule.parent_capsule_id) ?? null;
  return Object.freeze({
    graphId: graph.graph_id,
    graphRevision: graph.revision,
    graphEventHash: graph.last_event_hash,
    capsule,
    parent,
    children: Object.freeze(graph.capsules.filter((item) => item.parent_capsule_id === selectedId)),
    teams: Object.freeze(graph.teams.filter((item) => item.member_capsule_ids.includes(selectedId))),
    goals: Object.freeze(graph.goals.filter((item) => item.owner_capsule_id === selectedId)),
    schedules: Object.freeze(graph.schedules.filter((item) => item.owner_capsule_id === selectedId)),
    grants: Object.freeze(graph.grants.filter((item) =>
      item.subject_capsule_id === selectedId ||
      (item.grantee_kind === "capsule" && item.grantee_id === selectedId)
    ))
  });
}

export function operationIdsFromCanvasDirectory(directory, maximum = MAXIMUMS.visibleRecords) {
  if (!directory || !Array.isArray(directory.summaries)) return Object.freeze({ items: [], omitted: 0 });
  const identities = [];
  const seen = new Set();
  for (const summary of directory.summaries) {
    const value = summary?.operation_id;
    if (typeof value !== "string" || !GRAPH_ID.test(value) || seen.has(value)) continue;
    seen.add(value);
    identities.push(value);
  }
  identities.sort();
  return Object.freeze({
    items: Object.freeze(identities.slice(0, maximum)),
    omitted: Math.max(0, identities.length - maximum)
  });
}

export function collectSelectedArtifactReferences(
  { canvasSnapshots = [], inbox = null } = {},
  maximum = MAXIMUMS.visibleArtifacts
) {
  if (!Number.isSafeInteger(maximum) || maximum < 1 || maximum > MAXIMUMS.visibleArtifacts) {
    throw new RangeError(`maximum must be within [1, ${MAXIMUMS.visibleArtifacts}]`);
  }
  const records = new Map();
  const add = (artifactId, source) => {
    if (typeof artifactId !== "string" || artifactId.length === 0 || artifactId.length > 4096) return;
    const current = records.get(artifactId) ?? {
      artifactId,
      native: PRODUCT_ARTIFACT_ID.test(artifactId),
      sources: [],
      sourceKeys: new Set(),
      sourceOmitted: 0
    };
    const sourceKey = `${source.kind}\0${source.identity}`;
    if (!current.sourceKeys.has(sourceKey)) {
      current.sourceKeys.add(sourceKey);
      if (current.sources.length < MAXIMUMS.visibleSourcesPerArtifact) {
        current.sources.push(Object.freeze(source));
      } else {
        current.sourceOmitted += 1;
      }
    }
    records.set(artifactId, current);
  };
  for (const snapshot of canvasSnapshots) {
    for (const node of Array.isArray(snapshot?.nodes) ? snapshot.nodes : []) {
      if (node?.node_kind === "artifact") {
        add(node.reference_id, { kind: "canvas", identity: snapshot.canvas_id, label: node.label || null });
      }
    }
  }
  for (const message of Array.isArray(inbox?.messages) ? inbox.messages : []) {
    for (const reference of Array.isArray(message?.artifact_refs) ? message.artifact_refs : []) {
      add(reference?.artifact_id, { kind: "inbox", identity: message.message_id, label: message.message_type });
    }
  }
  const all = Array.from(records.values()).sort((left, right) => left.artifactId.localeCompare(right.artifactId));
  return Object.freeze({
    items: Object.freeze(all.slice(0, maximum).map((item) => Object.freeze({
      artifactId: item.artifactId,
      native: item.native,
      sources: Object.freeze(item.sources),
      sourceOmitted: item.sourceOmitted
    }))),
    omitted: Math.max(0, all.length - maximum)
  });
}

export function createOrchestratorViewRequestGroup(reportError = () => {}) {
  if (typeof reportError !== "function") throw new TypeError("reportError must be a function");
  let active = true;
  let suspended = false;
  let sequence = 0;
  const lanes = new Map();

  const abort = (lane) => {
    const record = lanes.get(lane);
    if (!record) return false;
    lanes.delete(lane);
    record.controller.abort();
    return true;
  };

  const abortAll = () => {
    for (const lane of Array.from(lanes.keys())) abort(lane);
  };

  return {
    run(lane, context, operation, onSuccess, onFailure = () => {}) {
      if (typeof lane !== "string" || !lane) throw new TypeError("lane must be nonempty text");
      if (typeof operation !== "function" || typeof onSuccess !== "function" || typeof onFailure !== "function") {
        throw new TypeError("request callbacks must be functions");
      }
      if (!active || suspended) return Promise.resolve(null);
      abort(lane);
      const controller = new AbortController();
      const record = { controller, sequence: ++sequence };
      lanes.set(lane, record);
      const current = () => active && !suspended && lanes.get(lane) === record;
      return Promise.resolve()
        .then(() => operation(controller.signal))
        .then((value) => {
          if (current()) onSuccess(value);
          return current() ? value : null;
        })
        .catch((error) => {
          if (controller.signal.aborted || !current() || error?.name === "AbortError") return null;
          reportError(context, error);
          onFailure(error);
          return null;
        })
        .finally(() => {
          if (lanes.get(lane) === record) lanes.delete(lane);
        });
    },
    abort,
    busy: (lane) => lanes.has(lane),
    isVisible: () => active && !suspended,
    suspend() {
      if (!active || suspended) return false;
      suspended = true;
      abortAll();
      return true;
    },
    resume() {
      if (!active || !suspended) return false;
      suspended = false;
      return true;
    },
    dispose() {
      if (!active) return false;
      active = false;
      suspended = false;
      abortAll();
      return true;
    }
  };
}

function element(tagName, className = "", value = null) {
  const node = document.createElement(tagName);
  if (className) node.className = className;
  if (value !== null && value !== undefined) node.textContent = String(value);
  return node;
}

function button(label, className = "button secondary") {
  const node = element("button", className, label);
  node.type = "button";
  return node;
}

function chip(label, tone = "") {
  return element("span", `status-chip${tone ? ` ${tone}` : ""}`, label);
}

function readable(value) {
  if (value === "master_orchestrator") return "Main agent";
  if (value === "sub_orchestrator") return "Team leader";
  return String(value ?? "unknown").replaceAll("_", " ");
}

function boundedJson(value, maximum = MAXIMUMS.jsonCharacters) {
  let serialized;
  try {
    serialized = JSON.stringify(value, null, 2);
  } catch (_error) {
    return "Value could not be represented as finite JSON.";
  }
  return serialized.length > maximum ? `${serialized.slice(0, maximum)}\n... bounded display` : serialized;
}

function formatTimestamp(value, unit = "ns") {
  const milliseconds = unit === "ns" ? Number(value) / 1_000_000 : Number(value);
  if (!Number.isFinite(milliseconds)) return "unknown";
  const date = new Date(milliseconds);
  return Number.isNaN(date.valueOf()) ? "unknown" : date.toLocaleString();
}

function stateTone(value) {
  if (["active", "ready", "completed", "available", "fresh", "delivered", "acknowledged"].includes(value)) return "ready";
  if (["failed", "cancelled", "unavailable", "blocked", "revoked"].includes(value)) return "danger";
  if (["paused", "waiting", "passivated", "partial", "stale", "indeterminate"].includes(value)) return "warning";
  return "";
}

function definitionList(rows) {
  const list = element("dl", "state-list");
  for (const [label, value, className = ""] of rows) {
    const row = element("div", className);
    const term = element("dt", "", label);
    const detail = element("dd", "", value === null || value === undefined || value === "" ? "None" : value);
    row.append(term, detail);
    list.append(row);
  }
  return list;
}

function summaryGrid(rows) {
  const grid = element("section", "metric-grid");
  for (const [label, value, note] of rows) {
    const card = element("article", "metric-card");
    card.append(element("span", "", label), element("strong", "", value), element("small", "", note));
    grid.append(card);
  }
  return grid;
}

function recordCard(title, status, rows = []) {
  const card = element("article", "work-card");
  const heading = element("div", "work-card-header");
  heading.append(element("strong", "", title));
  if (status) heading.append(chip(readable(status), stateTone(status)));
  card.append(heading);
  if (rows.length) card.append(definitionList(rows));
  return card;
}

function recordGrid(records, emptyMessage) {
  if (!records.length) return element("p", "work-empty-state", emptyMessage);
  const grid = element("div", "work-list");
  records.forEach((record) => grid.append(record));
  return grid;
}

function sectionPanel(kicker, title, description = "") {
  const panel = element("section", "panel");
  panel.append(element("span", "panel-kicker", kicker), element("h3", "", title));
  if (description) panel.append(element("p", "", description));
  return panel;
}

function workspaceHeader(title, description, projection, productTruth, onRefresh = null) {
  const header = element("header", "creator-workspace-header orchestrator-workspace-header");
  const copy = element("div", "creator-workspace-heading");
  copy.append(element("span", "panel-kicker", "SELECTED AGENT"), element("h2", "", title), element("p", "", description));
  const chips = element("div", "creator-chip-row");
  if (projection) {
    chips.append(
      chip(readable(projection.capsule.status), stateTone(projection.capsule.status))
    );
  }
  const live = chip(productTruth?.label || "Connecting", stateTone(productTruth?.state));
  live.dataset.productTruth = "orchestrator";
  live.hidden = productTruth?.state === "ready" && productTruth?.label?.toLowerCase() === "ready / fresh";
  chips.append(live);
  if (typeof onRefresh === "function") {
    const refresh = button("Refresh");
    refresh.dataset.focusKey = "orchestrator.workspace.refresh";
    refresh.addEventListener("click", onRefresh);
    chips.append(refresh);
  }
  header.append(copy, chips);
  return header;
}

function errorPanel(error, retry) {
  return errorState(error,{element,fallback:"This agent’s information could not be loaded.",onRetry:retry,focusKey:"orchestrator.workspace.refresh"});
}

function loadingPanel(message) {
  return loadingState(message,{element});
}

function unavailablePanel(title, message) {
  return sectionPanel("NOT EXPOSED", title, message);
}

function replacePreservingFocus(target, ...nodes) {
  const activeKey = target.contains?.(document.activeElement)
    ? document.activeElement?.dataset?.focusKey ?? null
    : null;
  const key = activeKey ?? target.dataset.restoreFocusKey ?? null;
  target.replaceChildren(...nodes);
  if (key !== null) {
    queueMicrotask(() => {
      const replacement = Array.from(target.querySelectorAll?.("[data-focus-key]") ?? [])
        .find((item) => item.dataset.focusKey === key);
      if (replacement) {
        delete target.dataset.restoreFocusKey;
        replacement.focus?.();
      } else {
        target.dataset.restoreFocusKey = key;
      }
    });
  }
}

function updateProductIndicator(target, value) {
  const indicator = target?.querySelector?.('[data-product-truth="orchestrator"]');
  if (!indicator) return false;
  indicator.textContent = value.label;
  indicator.hidden = value.state === "ready" && value.label?.toLowerCase() === "ready / fresh";
  indicator.className = `status-chip ${stateTone(value.state)}`;
  return true;
}

function mountFrame(deps) {
  const stack = element("section", "orchestrator-workspace-stack");
  if (deps.orchestratorSelector) {
    const selector = deps.orchestratorSelector();
    if (selector) stack.append(selector);
  }
  const target = element("div", "work-stack");
  stack.append(target);
  deps.panel().replaceChildren(stack);
  return target;
}

function productTruth(state, capsuleId) {
  const section = state?.snapshot?.supplemental?.["orchestrator-graph"] ?? null;
  const capsule = section?.items?.find?.((item) => item?.entity_kind === "capsule" && item.capsule_id === capsuleId) ?? null;
  const health = section?.health ?? null;
  const status = state?.status ?? "idle";
  const healthState = health?.state ?? "unknown";
  const freshness = health?.freshness ?? "unknown";
  return Object.freeze({
    state: healthState === "available" ? status : healthState,
    label: `${readable(status)} / ${readable(freshness)}`,
    capsule,
    updatedAtMs: state?.updatedAtMs ?? null
  });
}

function productTruthSignature(value) {
  return JSON.stringify([
    value.state, value.label,
    value.capsule?.capsule_id ?? null,
    value.capsule?.revision ?? null,
    value.capsule?.state ?? null
  ]);
}

function subscribeProductTruth(deps, capsuleId, onValue) {
  return deps.productStateClient.subscribe(
    (state) => productTruth(state, capsuleId),
    onValue,
    { isEqual: (left, right) => productTruthSignature(left) === productTruthSignature(right), emitCurrent: true }
  );
}

async function readBundle(deps, capsuleId, signal) {
  const rawGraph = await deps.applicationClient.invoke(GRAPH_PATH, { method: "GET", signal });
  const projection = projectSelectedOrchestrator(rawGraph, capsuleId);
  const resolved = projectCapsuleIdentity({ capsule: projection.capsule }, capsuleId);
  return Object.freeze({ resolved, graph: rawGraph, projection });
}

function readCanvasDirectory(deps, resolved, signal) {
  return deps.canvasClient.directory({
    ownerCapsuleId: resolved.capsuleId,
    sessionId: resolved.sessionId,
    includeDeleted: false,
    pageSize: MAXIMUMS.canvasPageSize,
    maxPages: MAXIMUMS.canvasPages,
    signal
  });
}

export function orchestratorRoutingAvailability(value) {
  const catalog = object(value, "API capability catalog");
  if (!Array.isArray(catalog.capabilities) || catalog.capabilities.length > 256) {
    fail("API capability catalog is invalid", "orchestrator_workspace.routing_discovery_invalid");
  }
  const capability = catalog.capabilities.find(
    (item) => item?.capability_id === HARNESS_CHAT_CAPABILITY_ID
  );
  if (!capability) {
    return Object.freeze({
      available: false,
      state: "not_composed",
      reason: "The optional model harness is not composed for orchestrator routing in this Agent Rocko session."
    });
  }
  if (typeof capability.authorized !== "boolean" || !capability.status ||
      typeof capability.status !== "object" || Array.isArray(capability.status)) {
    fail("harness.chat discovery is invalid", "orchestrator_workspace.routing_discovery_invalid");
  }
  const status = capability.status;
  if (!["available", "degraded", "unavailable"].includes(status.availability) ||
      typeof status.lifecycle_state !== "string" || typeof status.accepts_requests !== "boolean" ||
      (status.reason !== null && typeof status.reason !== "string")) {
    fail("harness.chat status is invalid", "orchestrator_workspace.routing_discovery_invalid");
  }
  if (status.availability === "unavailable" &&
      status.lifecycle_state === "not_installed" && status.accepts_requests === false &&
      status.reason === "Capability contract is declared but has no runtime binding") {
    return Object.freeze({
      available: false,
      state: "declared_unbound",
      reason: "The optional model harness is not composed for orchestrator routing in this Agent Rocko session."
    });
  }
  if (status.availability === "available" &&
      status.lifecycle_state === "ready" && status.accepts_requests === true) {
    const routingCapability = catalog.capabilities.find(
      (item) => item?.capability_id === ORCHESTRATORS_READ_CAPABILITY_ID
    );
    if (!routingCapability || typeof routingCapability.authorized !== "boolean" ||
        !routingCapability.status || typeof routingCapability.status !== "object" ||
        Array.isArray(routingCapability.status)) {
      fail("orchestrators.read discovery is invalid", "orchestrator_workspace.routing_discovery_invalid");
    }
    const routingStatus = routingCapability.status;
    if (!["available", "degraded", "unavailable"].includes(routingStatus.availability) ||
        typeof routingStatus.lifecycle_state !== "string" ||
        typeof routingStatus.accepts_requests !== "boolean" ||
        (routingStatus.reason !== null && typeof routingStatus.reason !== "string")) {
      fail("orchestrators.read status is invalid", "orchestrator_workspace.routing_discovery_invalid");
    }
    if (routingCapability.authorized !== true || routingStatus.availability !== "available" ||
        routingStatus.lifecycle_state !== "ready" || routingStatus.accepts_requests !== true) {
      fail(
        routingStatus.reason || "orchestrators.read is not authorized, available, and accepting requests",
        "orchestrator_workspace.routing_unavailable"
      );
    }
    return Object.freeze({
      available: true,
      state: "ready",
      reason: status.reason
    });
  }
  fail(
    status.reason || "harness.chat is not authorized, available, and accepting requests",
    "orchestrator_workspace.routing_unavailable"
  );
}

export async function loadOrchestratorRouting(
  apiClient,
  applicationClient,
  capsuleId,
  signal = null
) {
  const availability = orchestratorRoutingAvailability(await apiClient.discover({
    includeUnavailable: true,
    signal
  }));
  if (!availability.available) {
    return Object.freeze({
      available: false,
      value: null,
      error: null,
      reason: availability.reason
    });
  }
  const selectedCapsuleId = identifier(capsuleId, "capsule_id");
  const query = new URLSearchParams({ action: "routing", capsule_id: selectedCapsuleId });
  try {
    const value = await applicationClient.invoke(`/orchestrators?${query}`, { method: "GET", signal });
    return Object.freeze({ available: true, value, error: null, reason: availability.reason });
  } catch (error) {
    if (signal?.aborted || error?.name === "AbortError") throw error;
    return Object.freeze({ available: false, value: null, error, reason: null });
  }
}

function readRouting(deps, capsuleId, signal) {
  return loadOrchestratorRouting(
    deps.apiClient,
    deps.applicationClient,
    capsuleId,
    signal
  );
}

function sortedNewest(values, field = "updated_at_ns") {
  return [...values].sort((left, right) => Number(right?.[field] ?? 0) - Number(left?.[field] ?? 0));
}

function boundedRecords(values, maximum = MAXIMUMS.visibleRecords) {
  return { items: values.slice(0, maximum), omitted: Math.max(0, values.length - maximum) };
}

function omittedNote(count, noun) {
  return count > 0 ? element("p", "inline-notice", `${count.toLocaleString()} additional ${noun} remain outside this bounded view.`) : null;
}

function addOmitted(parent, count, noun) {
  const note = omittedNote(count, noun);
  if (note) parent.append(note);
}

function disabledActions(labels, explanation) {
  const panel = sectionPanel("CONTRACT BOUNDARY", "Controls unavailable in the current contract", explanation);
  const actions = element("div", "operation-detail-actions");
  for (const label of labels) {
    const control = button(label);
    control.disabled = true;
    control.title = explanation;
    actions.append(control);
  }
  panel.append(actions);
  return panel;
}

function baseMount(deps, render) {
  const target = mountFrame(deps);
  const requests = createOrchestratorViewRequestGroup(deps.reportError);
  const capsuleId = deps.getSelectedCapsuleId();
  if (capsuleId === null) {
    target.append(unavailablePanel(
      "Choose an agent first.",
      "Choose Rocko or a team coordinator to open this workspace."
    ));
    return {
      dispose: () => requests.dispose(),
      suspend: () => requests.suspend(),
      resume: () => requests.resume(),
      onProductState: null,
      target,
      requests,
      capsuleId: null
    };
  }
  identifier(capsuleId, "selected capsule id");
  let unsubscribeProduct = null;
  const bindProduct = () => {
    unsubscribeProduct?.();
    unsubscribeProduct = subscribeProductTruth(deps, capsuleId, (value) => render({ product: value, productOnly: true }));
  };
  bindProduct();
  const mount = {
    dispose() {
      unsubscribeProduct?.();
      unsubscribeProduct = null;
      requests.dispose();
    },
    suspend() {
      unsubscribeProduct?.();
      unsubscribeProduct = null;
      requests.suspend();
    },
    resume() {
      if (!requests.resume()) return;
      bindProduct();
      mount.load?.();
    },
    // The scoped subscription above already updates product truth in place.
    // Acknowledge shell notifications so its lazy wrapper does not replace
    // this mount and discard controls during the first background refresh.
    onProductState() {},
    target,
    requests,
    capsuleId,
    load: null
  };
  return mount;
}

function createProcessRenderer(deps) {
  // Session-only, data-only LRU. Never keep mounted views, subscriptions or approvals.
  const drafts = new Map();
  const maximumDraftBytes = 8 * 1024 * 1024;
  const saveDraft = (owner, value) => {
    const json = JSON.stringify(value), bytes = json.length * 2;
    drafts.delete(owner);
    if (bytes > maximumDraftBytes) {
      deps.notify?.(`Process draft for ${owner} exceeds the 8 MiB session limit and was not retained.`);
      return;
    }
    drafts.set(owner, { json, bytes });
    let total = [...drafts.values()].reduce((sum, entry) => sum + entry.bytes, 0);
    while (drafts.size > 8 || total > maximumDraftBytes) {
      const oldest = drafts.keys().next().value;
      total -= drafts.get(oldest).bytes; drafts.delete(oldest);
      deps.notify?.(`Old Process draft for ${oldest} was released from the session cache.`);
    }
  };
  return function renderProcess() {
    const owner = deps.getSelectedCapsuleId();
    const saved = drafts.has(owner) ? JSON.parse(drafts.get(owner).json) : null;
    const state = {
      status: "loading", error: null, refreshError: null, bundle: null, directory: null, product: null,
      runsStatus: "loading", runsError: null, directoryStatus: "loading", directoryError: null,
      runs: { operations: [], nextCursor: null }, runCursor: saved?.runCursor ?? null,
      operationId: saved?.operationId ?? null, operationNative: saved?.operationNative === true, operation: null, nativeDetail: null, detailStatus: "idle", detailError: null,
      runDetailsOpen: saved?.runDetailsOpen === true, stagesOpen: saved?.stagesOpen === true
    };
    let target = null;
    let disclosures = [];
    let workflowPanel = null, governanceControls = null, controlsProjection = null;
    let governanceDraft = saved?.governance ?? null;
    let processDisposed = false;
    let processSuspended = false;
    let loadGeneration = 0;

    const captureDisclosures = () => {
      for (const { node, operationId, stateKey } of disclosures) {
        if (operationId === state.operationId && target.contains(node)) {
          state[stateKey] = node.open;
        }
      }
      disclosures = [];
    };

    const inspectOperation = (requests, operationId, native = operationId === state.operationId
      ? state.operationNative : state.runs.operations.some(row => row.operation_id === operationId)) => {
      requests.abort("detail-output");
      if (state.operationId !== operationId) {
        state.runDetailsOpen = false;
        state.stagesOpen = false;
      }
      state.operationId = operationId;
      state.operationNative = native;
      state.operation = null;
      state.nativeDetail = null;
      state.detailStatus = "loading";
      state.detailError = null;
      draw();
      const readNative = native && typeof deps.orchestratorClient.readExecution === "function";
      requests.run("detail", "orchestrator Process operation read", (signal) => readNative
        ? deps.orchestratorClient.readExecution(state.bundle.resolved.capsuleId, operationId, { signal })
        : deps.operationsClient.readOperation(operationId, { limit: MAXIMUMS.visibleEvents, signal }),
      (value) => {
        if ((readNative ? value.operation.owner_capsule_id : value.snapshot.owner_id) !== state.bundle.resolved.capsuleId ||
            (readNative ? value.operation.operation_id : value.snapshot.operation_id) !== operationId) {
          state.operation = null;
          state.detailStatus = "unavailable";
          state.detailError = new OrchestratorWorkspaceError(
            "The operation does not report this capsule as its owner; its detail was withheld.",
            "orchestrator_workspace.operation_owner_crossed"
          );
        } else if (readNative) {
          state.nativeDetail = createOrchestrationRunPanel(value, (workloadId, artifact, offset) => {
            let failure;
            return requests.run("detail-output", "orchestrator saved output read", signal =>
              deps.orchestratorClient.readExecutionOutput(operationId, workloadId, artifact, { offset, signal }),
            () => {}, error => { failure = error; }).then(result => {
              if (failure) throw failure;
              return result;
            });
          }, typeof deps.orchestratorClient.readExecutionEvidence === "function" ? (workloadId, receipt) => {
            let failure;
            return requests.run("detail-output", "orchestrator child evidence read", signal =>
              deps.orchestratorClient.readExecutionEvidence(operationId, workloadId, receipt, { signal }),
            () => {}, error => { failure = error; }).then(result => {
              if (failure) throw failure;
              return result;
            });
          } : null);
          state.detailStatus = "ready";
        } else {
          state.operation = value;
          state.detailStatus = "ready";
        }
        draw();
      }, (error) => {
        state.detailStatus = "error";
        state.detailError = error;
        draw();
      });
    };

    function draw(update = null) {
      if (update?.product) state.product = update.product;
      if (update?.productOnly && updateProductIndicator(target, update.product)) return;
      if (!target) return;
      // Native open changes precede queued toggle events. Capture before any replacement.
      captureDisclosures();
      if (state.status === "loading") return replacePreservingFocus(target, loadingPanel("Loading this agent's plans and runs…"));
      if (state.status === "error") return replacePreservingFocus(target, errorPanel(state.error, () => mount.load()));
      const { projection } = state.bundle;
      // These two components deliberately keep their controls during secondary reads.
      // Moving a focused node between parents blurs it in Chromium; restore that exact
      // live control only after the synchronous move, never after an async response.
      const focused = document.activeElement;
      const retainedFocus = focused && (workflowPanel?.element.contains?.(focused) || governanceControls?.contains?.(focused))
        ? focused : null;
      const selection = retainedFocus && typeof retainedFocus.selectionStart === "number"
        ? [retainedFocus.selectionStart, retainedFocus.selectionEnd, retainedFocus.selectionDirection] : null;
      const root = element("div", "work-stack");
      root.append(workspaceHeader(
        `${projection.capsule.name} Process`,
        "Plan work, run tasks, and follow this agent's progress.",
        projection,
        state.product,
        () => mount.load()
      ));
      if (state.refreshError) {
        const warning = element("div", "inline-notice");
        warning.setAttribute("role", "status");
        warning.append(element("span", "", "Refresh failed. Showing saved details. "));
        const retry = button("Retry refresh");
        retry.addEventListener("click", () => mount.load({ background: true }));
        warning.append(retry);
        root.append(warning);
      }
      if (workflowPanel) root.append(workflowPanel.element);
      const canvasOperations = operationIdsFromCanvasDirectory(state.directory);
      const operations = { items: [...new Set([
        ...state.runs.operations.map((row) => row.operation_id), ...canvasOperations.items,
        ...(state.operationId ? [state.operationId] : [])
      ])], omitted: canvasOperations.omitted };
      root.append(summaryGrid([
        ["Goals", projection.goals.length, "Belongs to this agent"],
          ["Reminders", projection.schedules.length, "Inbox reminders only"],
        ["Runs on this page", state.runsStatus === "ready" && state.directoryStatus === "ready" ? operations.items.length : "Not confirmed",
          state.runsStatus === "loading" || state.directoryStatus === "loading" ? "Reading secondary details" : state.runs.nextCursor ? "More runs available" : "Owned plans and linked work"],
        ["Canvases", state.directoryStatus === "ready" ? state.directory.summaries.length : "Not confirmed",
          state.directoryStatus === "ready" ? state.directory.truncated ? "More canvases available" : "All available canvases" : state.directoryStatus === "loading" ? "Reading canvases" : "Directory unavailable"]
      ]));

      const goalsPanel = sectionPanel("OBJECTIVES", "Saved goals");
      const goals = boundedRecords(sortedNewest(projection.goals, "created_at_ns"));
      goalsPanel.append(recordGrid(goals.items.map((goal) => recordCard(goal.goal_id, goal.state, [
        ["Objective", goal.objective],
        ["Parent", goal.parent_goal_id || "Root goal"],
        ["Acceptance checks", goal.acceptance_check_ids.length],
        ["Deadline", goal.deadline_at_ns === null ? "None" : formatTimestamp(goal.deadline_at_ns)]
      ])), "This agent has no saved goals."));
      addOmitted(goalsPanel, goals.omitted, "goals");

      const schedulesPanel = sectionPanel("TIMING", "Inbox reminders");
      const schedules = boundedRecords(sortedNewest(projection.schedules, "next_due_at_ns"));
      schedulesPanel.append(recordGrid(schedules.items.map((schedule) => recordCard(schedule.schedule_id, schedule.enabled ? "active" : "paused", [
        ["Goal", schedule.goal_id],
        ["Kind", readable(schedule.schedule_kind)],
        ["Next due", formatTimestamp(schedule.next_due_at_ns)],
        ["Interval", schedule.interval_ns === null ? "One time" : `${schedule.interval_ns} ns`]
      ])), "No schedules are assigned to this orchestrator."));
      addOmitted(schedulesPanel, schedules.omitted, "schedules");

      const operationsPanel = sectionPanel(
        "EXECUTION",
        "Runs",
        "Choose a run to see its tasks, status and results."
      );
      for (const [kind, label] of [["runs", "Runs"], ["directory", "Canvas links"]]) {
        if (state[`${kind}Status`] === "ready") continue;
        const notice = element("div", "inline-notice"); notice.setAttribute("role", "status");
        notice.append(element("span", "", state[`${kind}Status`] === "loading" ? `Reading ${label.toLowerCase()}...` :
          `${label} unavailable. ${state[`${kind}Error`]?.message || "Read failed."} Previously loaded entries may be shown.`));
        if (state[`${kind}Status`] === "error") {
          const retry = button(`Retry ${label.toLowerCase()}`);
          retry.addEventListener("click", () => loadSecondary(kind)); notice.append(retry);
        }
        operationsPanel.append(notice);
      }
      if (operations.items.length) {
        const controls = element("div", "creator-actions process-run-picker");
        const select = element("select", "creator-input");
        select.setAttribute("aria-label", "Run to inspect");
        select.dataset.focusKey = "orchestrator.process.run";
        for (const operationId of operations.items) {
          const row = state.runs.operations.find((item) => item.operation_id === operationId);
          const option = element("option", "", row ? `${readable(row.status)} · ${operationId}` : operationId);
          option.value = operationId;
          select.append(option);
        }
        select.value = operations.items.includes(state.operationId) ? state.operationId : operations.items[0];
        const inspect = button(state.detailStatus === "loading" ? "Reading..." : "Inspect run");
        inspect.disabled = state.detailStatus === "loading";
        inspect.addEventListener("click", () => inspectOperation(mount.requests, select.value));
        controls.append(select, inspect);
        operationsPanel.append(controls);
      } else if (state.runsStatus === "ready" && state.directoryStatus === "ready") operationsPanel.append(element("p", "inline-notice", "No runs for this agent on this page."));
      if (state.runs.nextCursor) {
        const next = button("Next page");
        next.addEventListener("click", () => { state.runCursor = state.runs.nextCursor; loadSecondary("runs"); });
        operationsPanel.append(next);
      }
      if (state.runCursor) {
        const first = button("First page");
        first.addEventListener("click", () => { state.runCursor = null; loadSecondary("runs"); });
        operationsPanel.append(first);
      }
      addOmitted(operationsPanel, operations.omitted, "operation identities");
      if (state.detailError) operationsPanel.append(element("p", "inline-error", state.detailError.message || String(state.detailError)));
      if (state.nativeDetail) operationsPanel.append(state.nativeDetail);
      if (state.operation) {
        const snapshot = state.operation.snapshot;
        const detail = sectionPanel("EXACT OPERATION", snapshot.operation_id);
        detail.append(definitionList([
          ["State", readable(snapshot.state)], ["Updated", formatTimestamp(snapshot.updated_at_ns)]
        ]));
        const jobs = boundedRecords(snapshot.jobs, MAXIMUMS.visibleJobs);
        detail.append(element("h4", "", "Jobs"), recordGrid(jobs.items.map((job) => recordCard(job.job_id, job.state, [
          ["Phase", readable(job.phase)], ["Attempt", job.attempt],
          ["Progress", job.progress.truth === "known" ? `${Math.round(job.progress.fraction * 100)}%` : readable(job.progress.truth)],
          ["Cleanup", job.cleanup_truth === "unknown" ? "Not confirmed" : readable(job.cleanup_truth)],
          ["Outputs", job.output_artifact_ids.length]
        ])), "This operation reports no jobs."));
        addOmitted(detail, jobs.omitted, "jobs");
        detail.append(element("p", "inline-notice",
          "Stages marked unknown have no recorded outcome. Unconfirmed cleanup does not mean a job is running."
        ));
        const disclosure = (label, stateKey, focusKey) => {
          const container = element("details", "work-stack");
          container.open = state[stateKey];
          disclosures.push({ node: container, operationId: snapshot.operation_id, stateKey });
          const heading = element("summary", "", label);
          heading.dataset.focusKey = `orchestrator.process.${snapshot.operation_id}.${focusKey}`;
          container.append(heading);
          container.addEventListener("toggle", () => {
            // Ignore queued events from a disclosure replaced by a redraw.
            if (state.operationId === snapshot.operation_id && target.contains(container)) {
              state[stateKey] = container.open;
            }
          });
          return container;
        };
        const runDetails = disclosure("Run details", "runDetailsOpen", "details");
        runDetails.append(definitionList([
          ["Operation", snapshot.operation_id], ["Owner", snapshot.owner_id],
          ["State", readable(snapshot.state)], ["Phase", readable(snapshot.phase)],
          ["Mode", readable(snapshot.mode)], ["Source", snapshot.source_authority], ["Revision", snapshot.source_revision],
          ["Updated", formatTimestamp(snapshot.updated_at_ns)], ["Event cursor", snapshot.event_cursor]
        ]));
        const stages = disclosure("Stages", "stagesOpen", "stages");
        stages.append(element("p", "inline-notice",
          "Times show when status was checked. They may differ from when a stage actually finished."
        ));
        const lifecycle = element("div", "operation-lifecycle-list");
        snapshot.lifecycle.forEach((step) => {
          const rows = [
            ["Observed", step.observed_at_ns === null ? "Not observed" : formatTimestamp(step.observed_at_ns)]
          ];
          if (step.reason_code) rows.push(["Reason", readable(step.reason_code)]);
          lifecycle.append(recordCard(readable(step.phase), step.state, rows));
        });
        stages.append(lifecycle);
        detail.append(runDetails, stages);
        operationsPanel.append(detail);
      }
      if (controlsProjection !== projection) {
        governanceDraft = governanceControls?.exportDraft() ?? governanceDraft;
        governanceControls = buildProcessGovernanceControls({
        governanceClient: deps.governanceClient,
        projection,
        graph: state.bundle.graph,
        makeIdentity: deps.makeIdentity,
        onCommitted: () => { state.runCursor = null; mount.load(); },
        notify: deps.notify,
        reportError: deps.reportError,
        initialDraft: governanceDraft
        });
        controlsProjection = projection;
      }
      if (projection.goals.length) root.append(goalsPanel);
      if (projection.schedules.length) root.append(schedulesPanel);
      if (operations.items.length || state.runCursor || state.runs.nextCursor || state.operation || state.detailError ||
          state.runsStatus !== "ready" || state.directoryStatus !== "ready") root.append(operationsPanel);
      root.append(governanceControls);
      replacePreservingFocus(target, root);
      if (retainedFocus && target.contains(retainedFocus)) {
        retainedFocus.focus({ preventScroll: true });
        if (selection) retainedFocus.setSelectionRange?.(...selection);
      }
    }

    const mount = baseMount(deps, draw);
    if (mount.capsuleId === null) return mount;
    const baseDispose = mount.dispose.bind(mount);
    const baseSuspend = mount.suspend.bind(mount);
    const baseResume = mount.resume.bind(mount);
    mount.dispose = () => {
      if (processDisposed) return;
      processDisposed = true;
      loadGeneration++;
      captureDisclosures();
      workflowPanel?.dispose();
      // Disposing first records an in-flight mutation as unconfirmed and aborts reads.
      if (workflowPanel) saveDraft(mount.capsuleId, {
        workflow: workflowPanel.exportState(), governance: governanceControls?.exportDraft() ?? governanceDraft,
        runCursor: state.runCursor, operationId: state.operationId, operationNative: state.operationNative,
        runDetailsOpen: state.runDetailsOpen, stagesOpen: state.stagesOpen,
        scroll: deps.getProcessScroll?.() ?? 0
      });
      baseDispose();
    };
    mount.suspend = () => {
      if (processDisposed || processSuspended) return;
      processSuspended = true;
      loadGeneration++;
      workflowPanel?.suspend();
      baseSuspend();
    };
    mount.resume = () => {
      if (processDisposed || !processSuspended) return;
      processSuspended = false;
      baseResume();
    };
    function loadSecondary(kind) {
      if (processDisposed || processSuspended || state.status !== "ready") return;
      const generation = loadGeneration;
      state[`${kind}Status`] = "loading"; state[`${kind}Error`] = null; draw();
      return mount.requests.run(`process-${kind}`, `orchestrator Process ${kind} read`, signal => kind === "runs"
        ? deps.orchestratorClient.listOperations(mount.capsuleId, { cursor: state.runCursor, signal })
        : readCanvasDirectory(deps, state.bundle.resolved, signal), value => {
          if (generation !== loadGeneration) return;
          state[kind] = value; state[`${kind}Status`] = "ready"; draw();
        }, error => {
          if (generation !== loadGeneration) return;
          state[`${kind}Status`] = "error"; state[`${kind}Error`] = error; draw();
        });
    }
    mount.load = ({ background = false } = {}) => {
        if (processDisposed || processSuspended) return;
        const generation = ++loadGeneration;
        mount.requests.abort("process-runs"); mount.requests.abort("process-directory");
        const current = () => !processDisposed && !processSuspended && generation === loadGeneration;
        const retain = background && state.status === "ready" && state.bundle !== null;
        if (!retain) {
          workflowPanel?.suspend();
          state.status = "loading";
          state.operation = null;
          state.nativeDetail = null;
          mount.requests.abort("detail");
          mount.requests.abort("detail-output");
          state.detailStatus = "idle";
        }
        state.error = null;
        state.refreshError = null;
        draw();
        mount.requests.run("base", "orchestrator Process load", async (signal) => {
          const bundle = await readBundle(deps, mount.capsuleId, signal);
          if (bundle.resolved.capsuleId !== mount.capsuleId || bundle.projection.capsule.capsule_id !== mount.capsuleId) {
            throw new OrchestratorWorkspaceError(
              "The Process context does not belong to the selected capsule.",
              "orchestrator_workspace.process_owner_crossed"
            );
          }
          return bundle;
        }, (bundle) => {
          if (!current()) return;
          const firstMount = workflowPanel === null;
          if (firstMount) {
            workflowPanel = createWorkflowPanel({
              orchestratorClient: deps.orchestratorClient,
              governanceClient: deps.governanceClient,
              projection: bundle.projection,
              graph: bundle.graph,
              makeIdentity: deps.makeIdentity,
              initialWorkflowId: deps.getSelectedWorkflowId?.(mount.capsuleId) ?? '',
              initialViewState: saved?.workflow,
              onOpenWorkflow: (owner, workflowId) => {
                if (!processDisposed && !processSuspended) deps.openWorkflow?.(owner, workflowId);
              },
              onSelectionChange: (workflowId) => {
                if (!processDisposed && !processSuspended) deps.selectWorkflow?.(mount.capsuleId, workflowId);
              },
              onInspect: (id) => {
                if (!processDisposed && !processSuspended && state.status === "ready") {
                  inspectOperation(mount.requests, id, true);
                }
              }
            });
          }
          workflowPanel.updateContext(bundle.projection, bundle.graph);
          state.bundle = bundle;
          state.status = "ready";
          draw();
          if (firstMount) {
            void workflowPanel.refresh();
            if (saved?.operationId) inspectOperation(mount.requests, saved.operationId, saved.operationNative);
            if (Number.isFinite(saved?.scroll)) deps.setProcessScroll?.(saved.scroll);
          } else if (!retain) workflowPanel.resume();
          void loadSecondary("runs"); void loadSecondary("directory");
        }, (error) => {
          if (!current()) return;
          if (retain) state.refreshError = error;
          else { state.status = "error"; state.error = error; }
          draw();
        });
    };
    mount.onProductState = (_state, _previous, change) => {
      if (change?.capsuleDirectoryChanged) mount.load({ background: true });
    };
    target = mount.target;
    mount.load();
    return mount;
  };
}

function createTeamRenderer(deps) {
  return function renderTeam() {
    const state = { status: "loading", error: null, bundle: null, inbox: null, product: null,
      childQuery: "", childPage: 0, childScope: "active", memoryOwner: null, memoryNotice: "" };
    let target = null;
    let memoryPanel = null;
    function draw(update = null) {
      if (update?.product) state.product = update.product;
      if (update?.productOnly && updateProductIndicator(target, update.product)) return;
      if (!target) return;
      if (state.status === "loading") return replacePreservingFocus(target, loadingPanel("Loading this agent’s team and inbox…"));
      if (state.status === "error") return replacePreservingFocus(target, errorPanel(state.error, () => mount.load()));
      const { projection } = state.bundle;
      const root = element("div", "work-stack");
      root.append(workspaceHeader(
        `${projection.capsule.name} Team`,
        "Agents this agent manages, its teams and messages it has received.",
        projection,
        state.product,
        () => mount.load()
      ));
      root.append(summaryGrid([
        ["Managed agents", projection.children.length, "Includes stopped and archived agents"],
        ["Team memberships", projection.teams.length, "Saved team members"],
        ["Inbox messages", state.inbox.messages.length, state.inbox.page.has_older ? "Most recent messages" : "All messages on this page"],
      ]));

      const ownership = sectionPanel("OWNERSHIP", "Direct reports");
      if (projection.parent) ownership.append(recordCard(projection.parent.name, projection.parent.status, [
        ["Relationship", "Parent"], ["Agent", projection.parent.capsule_id], ["Kind", readable(projection.parent.capsule_kind)]
      ]));
      const filter = element("form", "creator-actions");
      const search = element("input", "creator-input"); search.type = "search"; search.maxLength = 192;
      search.setAttribute("aria-label", "Search team"); search.placeholder = "Find an agent by name or ID";
      search.value = state.childQuery; search.dataset.focusKey = "team.search";
      const find = button("Find agent"); find.type = "submit";
      // Archived agents stay one choice away; the list opens on the agents still in use.
      const scope = element("select", "creator-input"); scope.setAttribute("aria-label", "Show agents");
      scope.dataset.focusKey = "team.scope";
      for (const [value, label] of [["active", "Active"], ["all", "All"]]) {
        const option = element("option", "", label); option.value = value; option.selected = state.childScope === value; scope.append(option);
      }
      scope.value = state.childScope;
      scope.addEventListener("change", () => { state.childScope = scope.value === "all" ? "all" : "active"; state.childPage = 0; draw(); });
      filter.append(search, scope, find);
      filter.addEventListener("submit", event => {
        event.preventDefault(); state.childQuery = search.value.trim().slice(0, 192); state.childPage = 0; draw();
      });
      ownership.append(filter);
      const query = state.childQuery.toLocaleLowerCase();
      const matching = projection.children.filter(child => (state.childScope === "all" || child.status !== "archived") &&
        (!query || child.capsule_id.toLocaleLowerCase().includes(query) || child.name.toLocaleLowerCase().includes(query)));
      const pageSize = 12;
      state.childPage = Math.min(state.childPage, Math.max(0, Math.ceil(matching.length / pageSize) - 1));
      const start = state.childPage * pageSize;
      ownership.append(recordGrid(matching.slice(start, start + pageSize).map(capsule => {
        const card = recordCard(capsule.name, capsule.status, [
          ["Agent", capsule.capsule_id], ["Kind", readable(capsule.capsule_kind)],
          ["Objective", capsule.objective], ["Capabilities", capsule.capability_ids.length]
        ]);
        const open = button("Memory"); open.setAttribute("aria-label", `Memory for ${capsule.capsule_id}`);
        open.addEventListener("click", () => {
          if (state.memoryOwner?.capsule_id !== capsule.capsule_id && memoryPanel?.hasPendingChanges()) {
            state.memoryNotice = "Finish or discard the current note or policy change before opening another agent’s memory.";
          } else {
            state.memoryOwner = capsule; state.memoryNotice = "";
            memoryPanel ??= createCapsuleMemoryPanel({ applicationClient: deps.applicationClient, capsuleId: capsule.capsule_id });
            memoryPanel.setCapsule(capsule.capsule_id); memoryPanel.element.open = true;
          }
          draw(); memoryPanel?.element.scrollIntoView?.({ block: "start" });
        });
        card.append(open); return card;
      }), query ? "No direct reports match this search." : "This agent has no direct reports."));
      const paging = element("div", "creator-actions");
      const previous = button("Previous agents"), next = button("Next agents");
      previous.disabled = state.childPage === 0; next.disabled = start + pageSize >= matching.length;
      previous.dataset.focusKey = "team.previous"; next.dataset.focusKey = "team.next";
      previous.addEventListener("click", () => { if (state.childPage > 0) { state.childPage -= 1; draw(); } });
      next.addEventListener("click", () => { if (start + pageSize < matching.length) { state.childPage += 1; draw(); } });
      paging.append(element("span", "", matching.length ? `${start + 1}–${Math.min(start + pageSize, matching.length)} of ${matching.length} agents` : "0 agents"));
      if (matching.length > pageSize) paging.append(previous, next);
      ownership.append(paging);
      if (memoryPanel) {
        const memory = sectionPanel("TEAM MEMORY", `${state.memoryOwner.name} memory`, state.memoryOwner.capsule_id);
        memory.className = "wo-stack";
        if (state.memoryNotice) { const notice = element("p", "inline-notice", state.memoryNotice); notice.setAttribute("role", "status"); memory.append(notice); }
        memory.append(memoryPanel.element); ownership.append(memory);
      }

      const teams = sectionPanel("TEAMS", "Team memberships");
      const teamRows = boundedRecords(projection.teams);
      teams.append(recordGrid(teamRows.items.map((team) => recordCard(team.name, team.coordinator_capsule_id === projection.capsule.capsule_id ? "coordinator" : "member", [
        ["Team", team.team_id], ["Coordinator", team.coordinator_capsule_id],
        ["Members", team.member_capsule_ids.length], ["Projects", team.project_ids.length], ["Revision", team.revision]
      ])), "This agent has not joined a team."));
      addOmitted(teams, teamRows.omitted, "team memberships");

      const inbox = sectionPanel(
        "MAILBOX",
        "Assignments and coordination",
        "These are this agent’s most recent messages. Other agents have separate inboxes."
      );
      const messages = boundedRecords([...state.inbox.messages].reverse(), 50);
      inbox.append(recordGrid(messages.items.map((message) => {
        const card = recordCard(`${message.message_type} #${message.sequence}`, message.state, [
          ["Message", message.message_id], ["Sender", message.sender_agent_id],
          ["Visibility", readable(message.visibility)], ["Created", formatTimestamp(message.created_at_ms, "ms")],
          ["Artifacts", message.artifact_refs.length]
        ]);
        const details = element("details", "inbox-payload");
        details.append(element("summary", "", "Message details"), element("pre", "media-json", boundedJson(message.payload, 4096)));
        card.append(details);
        return card;
      }), "The selected capsule's newest Inbox page is empty."));
      addOmitted(inbox, messages.omitted, "messages");
      if (state.inbox.page.has_older) inbox.append(element("p", "inline-notice", "Older messages are available in Work > Inbox."));

      root.append(ownership, teams, inbox, buildTeamGovernanceControls({
        governanceClient: deps.governanceClient,
        projection,
        graph: state.bundle.graph,
        inbox: state.inbox,
        makeIdentity: deps.makeIdentity,
        onCommitted: () => mount.load(),
        notify: deps.notify,
        reportError: deps.reportError
      }));
      replacePreservingFocus(target, root);
    }

    const mount = baseMount(deps, draw);
    if (mount.capsuleId === null) return mount;
    mount.load = () => {
        memoryPanel?.resume();
        state.status = "loading";
        state.error = null;
        draw();
        mount.requests.run("base", "orchestrator Team load", async (signal) => {
          const [bundle, inbox] = await Promise.all([
            readBundle(deps, mount.capsuleId, signal),
            deps.operationsClient.readInbox(mount.capsuleId, { limit: 50, signal })
          ]);
          return { bundle, inbox };
        }, ({ bundle, inbox }) => {
          state.bundle = bundle;
          state.inbox = inbox;
          state.status = "ready";
          draw();
        }, (error) => {
          state.status = "error";
          state.error = error;
          draw();
        });
    };
    target = mount.target;
    mount.load();
    const dispose = mount.dispose.bind(mount), suspend = mount.suspend.bind(mount);
    mount.dispose = () => { memoryPanel?.dispose(); dispose(); };
    mount.suspend = () => { memoryPanel?.suspend(); suspend(); };
    return mount;
  };
}

function createContextRenderer(deps) {
  return function renderContext() {
    const state = {
      status: "loading", error: null, bundle: null, directory: null, routing: null,
      conversation: null, product: null,
      historyQuery: "", historySearchQuery: "", historyPage: null, historyBusy: false, historyError: null,
      historyDocument: null, historyRecallBusy: false
    };
    let target = null;
    let unsubscribeConversation = null;
    let executionHistory = null;
    let memoryPanel = null;

    function draw(update = null) {
      if (update?.product) state.product = update.product;
      if (update?.productOnly && updateProductIndicator(target, update.product)) return;
      if (!target) return;
      if (state.status === "loading") return replacePreservingFocus(target, loadingPanel("Loading this agent’s saved conversation, model settings and Canvas access…"));
      if (state.status === "error") return replacePreservingFocus(target, errorPanel(state.error, () => mount.load()));
      const { projection, resolved } = state.bundle;
      const capsule = projection.capsule;
      const root = element("div", "work-stack");
      root.append(workspaceHeader(
        `${capsule.name} Context`,
        "See what this agent knows and search its saved conversations.",
        projection,
        state.product,
        () => mount.load()
      ));
      root.append(summaryGrid([
        ["Projects", capsule.project_ids.length, "Saved connections"],
        ["Capabilities", capsule.capability_ids.length, "Provided by"],
        ["Canvases", state.directory.summaries.length, state.directory.truncated ? "More canvases available" : "This agent’s canvases"],
        ["Conversation", state.conversation ? state.conversation.messageCount : "Unknown", state.conversation ? readable(state.conversation.phase) : "Not exposed"]
      ]));

      const identity = sectionPanel("DURABLE CONTEXT", "Identity and objective");
      identity.append(definitionList([
        ["Agent", capsule.capsule_id], ["Session", resolved.sessionId], ["Kind", readable(capsule.capsule_kind)],
        ["Objective", capsule.objective], ["Origin", readable(capsule.origin)], ["Isolation", capsule.isolation_level === "logical" ? "Separate session (not a full OS sandbox)" : `Requested: ${readable(capsule.isolation_level)}; enforcement not verified`],
        ["Model route", capsule.model_route_ref || "Unbound"], ["Checkpoint", capsule.checkpoint_id || "No checkpoint identity"],
        ["Updated", formatTimestamp(capsule.updated_at_ns)]
      ]));

      const projects = sectionPanel("SCOPE", "Projects and capabilities");
      const projectList = element("div", "creator-chip-row");
      (capsule.project_ids.length ? capsule.project_ids : ["No project associations"]).forEach((value) => projectList.append(chip(value)));
      const capabilityList = element("div", "creator-chip-row");
      (capsule.capability_ids.length ? capsule.capability_ids : ["No explicit capability assignments"]).forEach((value) => capabilityList.append(chip(value)));
      projects.append(element("h4", "", "Projects"), projectList, element("h4", "", "Capabilities"), capabilityList);

      const conversation = sectionPanel("WORKING CONTEXT", "Current conversation",
        "The model receives a limited selection of conversation history and saved context. Older messages stay in the searchable archive. The count below is messages shown in Chat, not tokens sent to the model.");
      if (state.conversation) {
        conversation.append(definitionList([
          ["Phase", readable(state.conversation.phase)], ["Retained messages", state.conversation.messageCount],
          ["Has older", state.conversation.hasOlder ? "Yes" : "No"], ["Stream sequence", state.conversation.streamSequence],
          ["Stream head", state.conversation.streamHeadSha256 || "No retained event hash"],
          ["Active turn", state.conversation.activeTurn?.requestId || "None"]
        ]));
      } else {
        conversation.append(element("p", "inline-notice", "The retained transcript summary could not be opened. Chat remains the content authority."));
      }
      const contextStatus = state.routing?.value?.session_context;
      if (contextStatus) {
        conversation.append(definitionList(sessionContextRows(contextStatus)),
          element("p", "execution-history-note", "Token and cache measurements describe the last completed chat call. Task results are in Execution history. AR keeps this agent’s history when you switch models; the whole archive is not sent on every call."));
      }

      const canvas = sectionPanel("CANVAS CONTEXT", "This agent’s reference canvases");
      const canvases = boundedRecords(sortedNewest(state.directory.summaries));
      canvas.append(recordGrid(canvases.items.map((summary) => recordCard(summary.name, summary.lifecycle, [
        ["Canvas", summary.canvas_id], ["Operation", summary.operation_id || "Capsule-wide"],
        ["Project", summary.project_id || "Capsule-wide"], ["Revision", summary.revision],
        ["Updated", formatTimestamp(summary.updated_at_ns)]
      ])), "No Canvas currently exists for this capsule and canonical session."));
      addOmitted(canvas, canvases.omitted, "Canvases");

      const routing = sectionPanel("ROUTING POLICY", "This conversation’s connection");
      if (state.routing?.available) routing.append(element("pre", "media-json", boundedJson(state.routing.value)));
      else routing.append(element("p", "inline-notice", state.routing?.reason || state.routing?.error?.message || "The optional harness route policy is not currently available."));

      const history = sectionPanel("SAVED HISTORY", "Search conversations",
        "Search saved messages, including those outside working context. Opening a result does not add it to the model's context. Search uses matching words, not semantic similarity.");
      const form = element("form", "creator-actions");
      const query = element("input", "creator-input");
      query.type = "search";
      query.maxLength = 1024;
      query.value = state.historyQuery;
      query.setAttribute("aria-label", "Search conversation history");
      query.placeholder = "Find a decision, phrase, or topic";
      query.dataset.focusKey = "history.query";
      query.addEventListener("input", () => { state.historyQuery = query.value; });
      const search = button(state.historyBusy ? "Searching..." : "Search", "button primary");
      search.type = "submit";
      search.disabled = state.historyBusy;
      search.dataset.focusKey = "history.search";
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        searchHistory(null);
      });
      form.append(query, search);
      history.append(form);
      history.setAttribute("aria-busy", String(state.historyBusy || state.historyRecallBusy));
      if (state.historyError) history.append(element("p", "inline-error", state.historyError.message || "History could not be read. Try Search again."));
      if (state.historyPage) {
        const page = state.historyPage;
        if (page.index_behind) {
          history.append(element("p", "inline-notice", "The history index is still catching up. Search again to continue."));
        }
        if (page.hits.length || !page.index_behind) {
          history.append(element("p", "inline-notice", page.hits.length
            ? `${page.hits.length} results on this page${page.next_cursor ? " · More available" : ""}`
            : "No matching messages. Try fewer or different words."));
        }
        for (const hit of page.hits) {
          const card = element("article", "history-result panel");
          card.append(element("p", "panel-kicker", `${hit.event_type === "chat.user.message" ? "You" : hit.event_type === "chat.assistant.message" ? capsule.name : "Context"} · ${formatTimestamp(hit.occurred_at_ns)}`),
            element("p", "history-excerpt", hit.excerpt));
          const open = button("Open message");
          open.disabled = state.historyRecallBusy;
          open.dataset.focusKey = `history.open.${hit.sequence}`;
          open.addEventListener("click", () => recallHistory(hit));
          card.append(open);
          history.append(card);
        }
        if (page.next_cursor) {
          const next = button("Next results");
          next.disabled = state.historyBusy;
          next.dataset.focusKey = "history.next";
          next.addEventListener("click", () => searchHistory(page.next_cursor));
          history.append(next);
        }
      }
      if (state.historyDocument) {
        const message = sectionPanel("ARCHIVED MESSAGE", "Saved message");
        message.dataset.historyOpenMessage = "1";
        const close = button("Close message");
        close.addEventListener("click", () => { state.historyDocument = null; draw(); });
        message.append(element("pre", "media-json history-message", state.historyDocument.content), close);
        const proof = element("details", "inbox-payload");
        proof.append(element("summary", "", "Source verification"), definitionList([
          ["Event", state.historyDocument.sequence], ["Receipt", state.historyDocument.receipt_sha256]
        ]));
        message.append(proof);
        history.append(message);
      }
      const technical = element("details", "panel");
      technical.append(element("summary", "", "Identity, scope, and routing"), identity, projects, canvas, routing);
      executionHistory ??= createExecutionHistoryPanel({ applicationClient: deps.applicationClient, capsuleId: mount.capsuleId });
      executionHistory.setCapsule(mount.capsuleId);
      memoryPanel ??= createCapsuleMemoryPanel({ applicationClient: deps.applicationClient, capsuleId: mount.capsuleId });
      memoryPanel.setCapsule(mount.capsuleId);
      root.append(conversation, memoryPanel.element, history, executionHistory.element, technical);
      replacePreservingFocus(target, root);
    }

    function searchHistory(cursor) {
      const query = cursor ? state.historySearchQuery : state.historyQuery.trim();
      if (!query || state.historyBusy) return;
      state.historyBusy = true;
      state.historyError = null;
      state.historyDocument = null;
      mount.requests.abort("history-recall");
      state.historyRecallBusy = false;
      if (!cursor) { state.historyPage = null; state.historySearchQuery = query; }
      draw();
      mount.requests.run("history", "conversation history search", async (signal) => {
        const parameters = new URLSearchParams({ action: "search", query, limit: "20", capsule_id: mount.capsuleId });
        if (cursor) parameters.set("cursor", cursor);
        const page = object(await deps.applicationClient.invoke(`/history?${parameters}`, { signal, timeoutMs: 30000 }), "history page");
        boundedArray(page.hits, "history hits", 20).forEach((hit) => {
          if (hit.capsule_id !== mount.capsuleId) fail("History crossed the selected orchestrator");
          text(hit.stream_id, "history stream", { maximumBytes: 256 });
          integer(hit.sequence, "history sequence", 1);
          text(hit.excerpt, "history excerpt", { maximumBytes: 2048 });
          text(hit.event_type, "history event type", { maximumBytes: 256 });
          integer(hit.occurred_at_ns, "history timestamp", 1);
        });
        if (page.next_cursor !== null) text(page.next_cursor, "history cursor", { maximumBytes: 4096 });
        return page;
      }, (page) => { state.historyPage = page; state.historyBusy = false; draw(); },
      (error) => { state.historyError = error; state.historyBusy = false; draw(); });
    }

    function recallHistory(hit) {
      state.historyRecallBusy = true;
      state.historyDocument = null;
      state.historyError = null;
      draw();
      mount.requests.run("history-recall", "conversation history recall", async (signal) => {
        const parameters = new URLSearchParams({ action: "recall", stream_id: hit.stream_id, sequence: String(hit.sequence) });
        const doc = object(await deps.applicationClient.invoke(`/history?${parameters}`, { signal }), "history message");
        if (doc.capsule_id !== mount.capsuleId || doc.stream_id !== hit.stream_id || doc.sequence !== hit.sequence || doc.receipt_sha256 !== hit.receipt_sha256) fail("Recalled history differs from the selected message");
        text(doc.content, "history content", { maximumBytes: 1048576 });
        return doc;
      }, (doc) => {
        state.historyDocument = doc;
        state.historyRecallBusy = false;
        draw();
        target?.querySelector?.('[data-history-open-message]')?.scrollIntoView?.({ block: "start" });
      },
      (error) => { state.historyError = error; state.historyRecallBusy = false; draw(); });
    }

    const mount = baseMount(deps, draw);
    if (mount.capsuleId === null) return mount;
    mount.load = () => {
        mount.requests.abort("history");
        executionHistory?.resume();
        memoryPanel?.resume();
        mount.requests.abort("history-recall");
        state.historyBusy = false;
        state.historyRecallBusy = false;
        unsubscribeConversation?.();
        unsubscribeConversation = null;
        state.status = "loading";
        state.error = null;
        state.conversation = null;
        draw();
        mount.requests.run("base", "orchestrator Context load", async (signal) => {
          const bundle = await readBundle(deps, mount.capsuleId, signal);
          const [directory, routing, handle] = await Promise.all([
            readCanvasDirectory(deps, bundle.resolved, signal),
            readRouting(deps, mount.capsuleId, signal),
            deps.conversationClient.open(mount.capsuleId, { signal }).catch((error) => {
              if (signal.aborted || error?.name === "AbortError") throw error;
              return null;
            })
          ]);
          return { bundle, directory, routing, handle };
        }, ({ bundle, directory, routing, handle }) => {
          state.bundle = bundle;
          state.directory = directory;
          state.routing = routing;
          state.status = "ready";
          if (handle) {
            state.conversation = deps.conversationClient.state(handle);
            unsubscribeConversation = deps.conversationClient.subscribe(handle, (value) => {
              state.conversation = value;
              draw();
            });
          }
          draw();
        }, (error) => {
          state.status = "error";
          state.error = error;
          draw();
        });
    };
    target = mount.target;
    mount.load();
    const dispose = mount.dispose.bind(mount);
    const suspend = mount.suspend.bind(mount);
    mount.dispose = () => {
      unsubscribeConversation?.();
      unsubscribeConversation = null;
      executionHistory?.dispose();
      memoryPanel?.dispose();
      dispose();
    };
    mount.suspend = () => {
      unsubscribeConversation?.();
      unsubscribeConversation = null;
      executionHistory?.suspend();
      memoryPanel?.suspend();
      suspend();
    };
    return mount;
  };
}

function artifactDetailPanel(detail) {
  const manifest = detail.manifest;
  const panel = sectionPanel("FILE DETAILS", artifactTitle(manifest));
  panel.title=`Artifact ID: ${manifest.artifact_id}`;
  panel.append(definitionList([
    ["Media type", manifest.media_type], ["Bytes", manifest.size_bytes.toLocaleString()],
    ["Producer", manifest.producer], ["Operation", manifest.operation_id || "None"],
    ["Job", manifest.job_id || "None"], ["Parents", manifest.parent_artifact_ids.length],
    ["Pinned", detail.curation.pinned ? "Yes" : "No"], ["Curation revision", detail.curation.revision]
  ]));
  const provenance = element("details", "inbox-payload");
  provenance.append(element("summary", "", "Sources and file details"), element("pre", "media-json", boundedJson({
    provenance: manifest.provenance,
    metadata: manifest.metadata,
    parents: manifest.parent_artifact_ids
  })));
  panel.append(provenance);
  return panel;
}

function createArtifactsRenderer(deps) {
  return function renderArtifacts() {
    const state = {
      status: "loading", error: null, bundle: null, directory: null, inbox: null,
      selectedCanvasId: null, canvasStatus: "idle", canvas: null, canvasError: null,
      selectedArtifactId: null, detailStatus: "idle", detail: null, detailError: null,
      product: null, fileNames: new Map()
    };
    let target = null;

    const loadCanvas = (requests, canvasId) => {
      requests.abort("detail");
      state.selectedCanvasId = canvasId;
      state.canvasStatus = "loading";
      state.canvas = null;
      state.canvasError = null;
      state.selectedArtifactId = null;
      state.detail = null;
      state.detailError = null;
      draw();
      if (!canvasId) {
        state.canvasStatus = "ready";
        draw();
        return;
      }
      requests.run("canvas", "orchestrator Artifacts Canvas read", (signal) => deps.canvasClient.snapshot(canvasId, { signal }), (value) => {
        if (value.owner_capsule_id !== state.bundle.resolved.capsuleId || value.session_id !== state.bundle.resolved.sessionId) {
          state.canvasStatus = "error";
          state.canvasError = new OrchestratorWorkspaceError("Canvas detail crossed the selected capsule or session.");
        } else {
          state.canvas = value;
          state.canvasStatus = "ready";
        }
        draw();
      }, (error) => {
        state.canvasStatus = "error";
        state.canvasError = error;
        draw();
      });
    };

    const inspectArtifact = (requests, record) => {
      state.selectedArtifactId = record.artifactId;
      state.detail = null;
      state.detailError = null;
      if (!record.native) {
        state.detailStatus = "unavailable";
        state.detailError = new OrchestratorWorkspaceError("This donor artifact reference is not a native immutable Agent Rocko artifact identity.");
        draw();
        return;
      }
      state.detailStatus = "loading";
      draw();
      requests.run("detail", "orchestrator Artifacts detail read", (signal) => deps.artifactClient.readDetail(record.artifactId, { signal }), (value) => {
        state.detail = value;
        if (state.fileNames.size >= 128) state.fileNames.delete(state.fileNames.keys().next().value);
        state.fileNames.set(record.artifactId,artifactTitle(value.manifest));
        state.detailStatus = "ready";
        draw();
      }, (error) => {
        state.detailStatus = "error";
        state.detailError = error;
        draw();
      });
    };

    function draw(update = null) {
      if (update?.product) state.product = update.product;
      if (update?.productOnly && updateProductIndicator(target, update.product)) return;
      if (!target) return;
      if (state.status === "loading") return replacePreservingFocus(target, loadingPanel("Loading this agent's saved files and Canvas…"));
      if (state.status === "error") return replacePreservingFocus(target, errorPanel(state.error, () => mount.load()));
      const { projection } = state.bundle;
      const references = collectSelectedArtifactReferences({
        canvasSnapshots: state.canvas ? [state.canvas] : [],
        inbox: state.inbox
      });
      const root = element("div", "work-stack");
      root.append(workspaceHeader(
        `Files used by ${projection.capsule.name}`,
        "Files referenced by this agent’s canvases and messages. Open Media to find other saved files.",
        projection,
        state.product,
        () => mount.load()
      ));
      root.append(summaryGrid([
        ["References", references.items.length + references.omitted, "Repeated file references counted once"],
        ["Saved files", references.items.filter((item) => item.native).length, "Stored in Agent Rocko"],
        ["Canvases", state.directory.summaries.length, state.directory.truncated ? "More canvases available" : "This agent’s canvases"],
        ["Messages checked", state.inbox.messages.length, state.inbox.page.has_older ? "Latest messages" : "All messages"]
      ]));

      const source = sectionPanel("FILE SOURCES", "Show files from");
      const field = element("label", "media-filter-field");
      field.append(element("span", "", "Canvas source"));
      const select = element("select", "media-filter-control");
      const noCanvas = element("option", "", "Inbox references only");
      noCanvas.value = "";
      select.append(noCanvas);
      sortedNewest(state.directory.summaries).forEach((summary) => {
        const duplicate=state.directory.summaries.filter(row=>row.name === summary.name).length>1;
        const option = element("option", "", duplicate ? `${summary.name} (${summary.canvas_id})` : summary.name);
        option.value = summary.canvas_id;
        select.append(option);
      });
      select.value = state.selectedCanvasId || "";
      select.disabled = state.canvasStatus === "loading";
      select.dataset.focusKey = "orchestrator.artifacts.canvas";
      select.addEventListener("change", () => loadCanvas(mount.requests, select.value || null));
      field.append(select);
      source.append(field);
      if (state.canvasStatus === "loading") source.append(element("p", "inline-notice", "Loading the selected Canvas..."));
      if (state.canvasError) source.append(element("p", "inline-error", state.canvasError.message || String(state.canvasError)));

      const list = sectionPanel("REFERENCES", "Files used by this agent");
      const cards = references.items.map((record) => {
        const card = recordCard(state.fileNames.get(record.artifactId) || artifactReferenceTitle(record), record.native ? "available" : "unavailable", [
          ["Identity", record.native ? "Saved in Agent Rocko" : "External file reference"],
          ["Sources", [
            ...record.sources.map((item) => `${item.kind}: ${item.identity}`),
            ...(record.sourceOmitted > 0 ? [`+${record.sourceOmitted} more bounded sources`] : [])
          ].join(", ")]
        ]);
        card.title=`Artifact ID: ${record.artifactId}`;
        const identity=element("details","wo-details");identity.append(element("summary","","File ID"),element("code","",record.artifactId));card.append(identity);
        const inspect = button(state.selectedArtifactId === record.artifactId && state.detailStatus === "loading" ? "Reading..." : "View sources");
        inspect.disabled = state.detailStatus === "loading" && state.selectedArtifactId === record.artifactId;
        inspect.dataset.focusKey = `orchestrator.artifacts.${record.artifactId}`;
        inspect.addEventListener("click", () => inspectArtifact(mount.requests, record));
        card.append(inspect);
        return card;
      });
      list.append(recordGrid(cards, "No artifact references appear in the selected Canvas or newest authorized Inbox page."));
      addOmitted(list, references.omitted, "artifact references");
      if (state.detailError) list.append(element("p", "inline-error", state.detailError.message || String(state.detailError)));
      if (state.detail) {
        const detail = artifactDetailPanel(state.detail);
        const open = button("Open in Media");
        open.disabled = !deps.navigate;
        open.addEventListener("click", () => deps.navigate?.("media", "library", { artifactId: state.detail.manifest.artifact_id }));
        detail.append(open);
        list.append(detail);
      }
      root.append(source, list, unavailablePanel(
        "This page lists files linked to this agent’s Canvas or inbox.",
        "Other job outputs are available in Media. They are not automatically linked to this agent."
      ));
      replacePreservingFocus(target, root);
    }

    const mount = baseMount(deps, draw);
    if (mount.capsuleId === null) return mount;
    mount.load = () => {
        mount.requests.abort("canvas");
        mount.requests.abort("detail");
        state.status = "loading";
        state.error = null;
        state.canvas = null;
        state.detail = null;
        draw();
        mount.requests.run("base", "orchestrator Artifacts load", async (signal) => {
          const bundle = await readBundle(deps, mount.capsuleId, signal);
          const [directory, inbox] = await Promise.all([
            readCanvasDirectory(deps, bundle.resolved, signal),
            deps.operationsClient.readInbox(mount.capsuleId, { limit: 50, signal })
          ]);
          return { bundle, directory, inbox };
        }, ({ bundle, directory, inbox }) => {
          state.bundle = bundle;
          state.directory = directory;
          state.inbox = inbox;
          state.status = "ready";
          const eligible = sortedNewest(directory.summaries);
          const selected = eligible.some((item) => item.canvas_id === state.selectedCanvasId)
            ? state.selectedCanvasId
            : eligible[0]?.canvas_id ?? null;
          draw();
          loadCanvas(mount.requests, selected);
        }, (error) => {
          state.status = "error";
          state.error = error;
          draw();
        });
    };
    target = mount.target;
    mount.load();
    return mount;
  };
}

function operationEvidencePanel(value) {
  const snapshot = value.snapshot;
  const panel = sectionPanel("OPERATION EVIDENCE", snapshot.operation_id);
  panel.append(definitionList([
    ["Owner", snapshot.owner_id], ["State", readable(snapshot.state)], ["Phase", readable(snapshot.phase)],
    ["Source", snapshot.source_authority], ["Revision", snapshot.source_revision],
    ["Receipt", snapshot.final_receipt === null ? "No final receipt" : "Present"],
    ["Failure", snapshot.failure?.code || "None"], ["Event cursor", snapshot.event_cursor]
  ]));
  const details = element("details", "inbox-payload");
  details.append(element("summary", "", "Receipt, failure, and donor provenance"), element("pre", "media-json", boundedJson({
    final_receipt: snapshot.final_receipt,
    failure: snapshot.failure,
    donor_provenance: snapshot.donor_provenance
  })));
  panel.append(details);
  const events = boundedRecords(value.event_page.events, MAXIMUMS.visibleEvents);
  panel.append(element("h4", "", "Events"), recordGrid(events.items.map((event) => recordCard(event.event_type, event.phase, [
    ["Event", event.event_id], ["Cursor", event.cursor], ["Job", event.job_id || "Operation"],
    ["Observed", formatTimestamp(event.occurred_at_ns)], ["Source", event.source_authority]
  ])), "No events on this page."));
  addOmitted(panel, events.omitted, "events");
  return panel;
}

function createEvidenceRenderer(deps) {
  return function renderEvidence() {
    const state = {
      status: "loading", error: null, bundle: null, directory: null, inbox: null, logs: null,
      operation: null, operationError: null, operationStatus: "idle",
      artifact: null, artifactError: null, artifactStatus: "idle", product: null,
      archive: null, archiveError: null, archiveStatus: "idle"
    };
    let target = null;

    const inspectOperation = (requests, operationId) => {
      state.operation = null;
      state.operationError = null;
      state.operationStatus = "loading";
      draw();
      requests.run("operation", "orchestrator Evidence operation read", (signal) => deps.operationsClient.readOperation(operationId, {
        limit: MAXIMUMS.visibleEvents,
        signal
      }), (value) => {
        if (value.snapshot.owner_id !== state.bundle.resolved.capsuleId) {
          state.operationError = new OrchestratorWorkspaceError("The operation does not report this capsule as owner; evidence detail was withheld.");
          state.operationStatus = "unavailable";
        } else {
          state.operation = value;
          state.operationStatus = "ready";
        }
        draw();
      }, (error) => {
        state.operationError = error;
        state.operationStatus = "error";
        draw();
      });
    };

    const inspectArtifact = (requests, artifactId) => {
      state.artifact = null;
      state.artifactError = null;
      if (!PRODUCT_ARTIFACT_ID.test(artifactId)) {
        state.artifactStatus = "unavailable";
        state.artifactError = new OrchestratorWorkspaceError("This evidence reference is not a native immutable Agent Rocko artifact identity.");
        draw();
        return;
      }
      state.artifactStatus = "loading";
      draw();
      requests.run("artifact", "orchestrator Evidence artifact read", (signal) => deps.artifactClient.readDetail(artifactId, { signal }), (value) => {
        state.artifact = value;
        state.artifactStatus = "ready";
        draw();
      }, (error) => {
        state.artifactError = error;
        state.artifactStatus = "error";
        draw();
      });
    };

    function draw(update = null) {
      if (update?.product) state.product = update.product;
      if (update?.productOnly && updateProductIndicator(target, update.product)) return;
      if (!target) return;
      if (state.status === "loading") return replacePreservingFocus(target, loadingPanel("Loading checks and activity logs…"));
      if (state.status === "error") return replacePreservingFocus(target, errorPanel(state.error, () => mount.load()));
      const { projection } = state.bundle;
      const evidenceMessages = state.inbox.messages.filter((message) => ["evidence", "completion", "blocker", "proposal"].includes(message.message_type));
      const logs = state.logs.records.filter((record) => record.correlation?.capsule_id === projection.capsule.capsule_id);
      const operationIds = operationIdsFromCanvasDirectory(state.directory);
      const references = collectSelectedArtifactReferences({ inbox: state.inbox });
      const root = element("div", "work-stack");
      root.append(workspaceHeader(
        `${projection.capsule.name} checks`,
        "Recorded checks, completion messages, saved files and related log summaries for this agent.",
        projection,
        state.product,
        () => mount.load()
      ));
      root.append(summaryGrid([
        ["Check and result messages", evidenceMessages.length, "On the latest Inbox page"],
        ["Related activity", logs.length, "Sensitive values hidden"],
        ["Linked jobs", operationIds.items.length + operationIds.omitted, "Referenced in this agent’s Canvas"],
        ["Saved agent state", projection.graphEventHash ? "Recorded" : "Not recorded", "Verification details below"]
      ]));

      const anchor = element("details", "panel creator-advanced");
      anchor.append(element("summary", "", "Saved state and technical details"));
      anchor.append(definitionList([
        ["Graph", projection.graphId], ["Graph revision", projection.graphRevision],
        ["Last event hash", projection.graphEventHash || "No committed event hash"],
        ["Agent version", projection.capsule.revision],
        ["Checkpoint", projection.capsule.checkpoint_id || "No checkpoint identity"]
      ]));
      if (state.bundle.graph.checkpoint) {
        const checkpoint = state.bundle.graph.checkpoint;
        anchor.append(definitionList([
          ["Graph restore", checkpoint.restored ? "Checkpoint and verified journal" : "Verified journal"],
          ["Graph checkpoint", `${readable(checkpoint.state)} · revision ${checkpoint.revision}`],
          ["Startup replay", `${checkpoint.replayed_events} graph changes · ${checkpoint.verified_events} journal events checked`]
        ]));
      }
      const saveArchive = button(state.archiveStatus === "loading" ? "Saving…" : "Save graph");
      saveArchive.dataset.focusKey = "orchestrator.evidence.archive";
      const archiveAllowed = state.bundle.graph.full_content_visible === true;
      saveArchive.disabled = !archiveAllowed || state.archiveStatus === "loading";
      saveArchive.addEventListener("click", () => {
        state.archiveStatus = "loading";
        state.archiveError = null;
        state.archive = null;
        draw();
        mount.requests.run("archive", "save graph snapshot", (signal) =>
          deps.applicationClient.invoke("/orchestrators/actions", {
            method: "POST", body: { action: "archive_graph" }, signal
          }), (value) => {
          state.archive = value;
          state.archiveStatus = "ready";
          draw();
        }, (error) => {
          state.archiveError = error;
          state.archiveStatus = "error";
          draw();
        });
      });
      anchor.append(element("p", "muted", "Save all agents’ graph data locally. Requires access to every agent. Conversation archives remain separate."), saveArchive);
      if (!archiveAllowed) anchor.append(element("p", "muted", "Full graph save is unavailable for this account. Access to every agent’s content is required."));
      if (state.archiveStatus === "loading") {
        const status = element("p", "muted", "Saving the plan…");
        status.setAttribute("role", "status");
        anchor.append(status);
      }
      if (state.archiveError) anchor.append(element("p", "inline-error", state.archiveError.message || String(state.archiveError)));
      if (state.archive) {
        const status = element("p", "muted", `Saved revision ${state.archive.revision} · ${state.archive.capsules} agents. Restoring this data does not restart work.`);
        status.setAttribute("role", "status");
        const details = element("details", "inbox-payload");
        details.append(element("summary", "", "Archive reference"),
          element("pre", "media-json", boundedJson(state.archive.archive, 4096)));
        anchor.append(status, details);
      }

      const messages = sectionPanel("CHECKS & RESULTS", "Recent check and result messages");
      const boundedMessages = boundedRecords([...evidenceMessages].reverse(), 50);
      messages.append(recordGrid(boundedMessages.items.map((message) => {
        const card = recordCard(`${readable(message.message_type)} message`, message.state);
        const identity=element("details","inbox-payload");
        identity.append(element("summary","","Message details"),definitionList([
          ["Message", message.message_id], ["Sender", message.sender_agent_id],
          ["Visibility", readable(message.visibility)], ["Artifacts", message.artifact_refs.length]
        ]));
        const summary=message.payload?.summary||message.payload?.message||message.payload?.reason;
        if(typeof summary==="string")card.append(element("p","",summary.slice(0,300)));
        const details = element("details", "inbox-payload");
        details.append(element("summary", "", "View request details"), element("pre", "media-json", boundedJson(message.payload, 4096)));
        card.append(identity,details);
        return card;
      }), "No checks, completion messages, blockers or proposals appear on the latest Inbox page."));
      addOmitted(messages, boundedMessages.omitted, "evidence messages");

      const operationPanel = sectionPanel("JOB RESULTS", "Recorded job checks");
      operationPanel.append(recordGrid(operationIds.items.map((operationId,index) => {
        const card = recordCard(`Linked job ${index+1}`, "Saved");
        card.title=`Job ID: ${operationId}`;
        const inspect = button("View job details");
        inspect.dataset.focusKey = `orchestrator.evidence.operation.${operationId}`;
        inspect.disabled = state.operationStatus === "loading";
        inspect.addEventListener("click", () => inspectOperation(mount.requests, operationId));
        card.append(inspect);
        return card;
      }), "No jobs are linked through this agent’s Canvas summaries."));
      addOmitted(operationPanel, operationIds.omitted, "operation identities");
      if (state.operationError) operationPanel.append(element("p", "inline-error", state.operationError.message || String(state.operationError)));
      if (state.operation) operationPanel.append(operationEvidencePanel(state.operation));

      const artifacts = sectionPanel("SAVED FILES", "Files linked in messages");
      artifacts.append(recordGrid(references.items.map((record,index) => {
        const card = recordCard(`Saved file ${index+1}`, record.native ? "available" : "unavailable");
        card.title=`File ID: ${record.artifactId}`;
        const inspect = button("View sources");
        inspect.dataset.focusKey = `orchestrator.evidence.artifact.${record.artifactId}`;
        inspect.disabled = state.artifactStatus === "loading";
        inspect.addEventListener("click", () => inspectArtifact(mount.requests, record.artifactId));
        card.append(inspect);
        return card;
      }), "No artifact reference appears in the newest evidence-bearing Inbox page."));
      addOmitted(artifacts, references.omitted, "artifact references");
      if (state.artifactError) artifacts.append(element("p", "inline-error", state.artifactError.message || String(state.artifactError)));
      if (state.artifact) artifacts.append(artifactDetailPanel(state.artifact));

      const trace = sectionPanel("CORRELATED TRACE", "Sanitized logs");
      if ((state.logs?.skipped_records ?? 0) > 0) {
        const skipped = state.logs.skipped_records;
        trace.append(element("p", "operations-inline-warning", `This scan encountered ${skipped} unreadable ${skipped === 1 ? "entry" : "entries"}. Counts may be incomplete. The original log is unchanged.`));
      }
      trace.append(recordGrid(logs.map((record) => recordCard(record.event_type, record.outcome || record.level, [
        ["Event", record.event_id], ["Component", record.component], ["Level", record.level],
        ["Occurred", record.occurred_at], ["Operation", record.correlation.operation_id || "None"],
        ["Redactions", record.redactions.length], ["Content", record.content_included ? "Included" : "Not included"]
      ])), state.logs.state === "unavailable" ? "Activity logs are unavailable." : "No recent activity logs match this agent."));

      root.append(messages,operationPanel,artifacts,anchor,trace);
      replacePreservingFocus(target, root);
    }

    const mount = baseMount(deps, draw);
    if (mount.capsuleId === null) return mount;
    mount.load = () => {
        mount.requests.abort("operation");
        mount.requests.abort("artifact");
        state.status = "loading";
        state.error = null;
        state.operation = null;
        state.artifact = null;
        draw();
        mount.requests.run("base", "orchestrator Evidence load", async (signal) => {
          const bundle = await readBundle(deps, mount.capsuleId, signal);
          const [directory, inbox, logs] = await Promise.all([
            readCanvasDirectory(deps, bundle.resolved, signal),
            deps.operationsClient.readInbox(mount.capsuleId, { limit: 50, signal }),
            deps.operationsClient.readLogs({ limit: 50, signal })
          ]);
          return { bundle, directory, inbox, logs };
        }, ({ bundle, directory, inbox, logs }) => {
          state.bundle = bundle;
          state.directory = directory;
          state.inbox = inbox;
          state.logs = logs;
          state.status = "ready";
          draw();
        }, (error) => {
          state.status = "error";
          state.error = error;
          draw();
        });
    };
    target = mount.target;
    mount.load();
    return mount;
  };
}

function createManageRenderer(deps) {
  return function renderManage() {
    const state = { status: "loading", error: null, bundle: null, routing: null, product: null };
    let target = null, modelSwitch = null, detailsOpen = false;
    function changeModelButton(name = "this agent") {
      const control = button("Change model");
      control.dataset.focusKey = "orchestrator.manage.change-model";
      control.addEventListener("click", () => {
        modelSwitch ||= createModelSwitchDialog({
          invoke: (path, options) => deps.applicationClient.invoke(path, options),
          makeIdentity: deps.makeIdentity, reportError: deps.reportError, onSelected: () => mount.load()
        });
        modelSwitch.open(mount.capsuleId, name);
      });
      return control;
    }
    function draw(update = null) {
      if (update?.product) state.product = update.product;
      if (update?.productOnly && updateProductIndicator(target, update.product)) return;
      if (!target) return;
      if (state.status === "loading") {
        const pending = loadingPanel("Loading this agent's settings…");
        pending.append(element("p", "creator-help", "The first read after a restart can take longer. You can choose a model while these details load."), changeModelButton());
        return replacePreservingFocus(target, pending);
      }
      if (state.status === "error") return replacePreservingFocus(target, errorPanel(state.error, () => mount.load()));
      const { projection, resolved } = state.bundle;
      const capsule = projection.capsule;
      const root = element("div", "work-stack");
      root.append(workspaceHeader(
        `${capsule.name} settings`,
        "Change this agent’s status or permissions and review its model connection.",
        projection,
        state.product,
        () => mount.load()
      ));
      const summary = summaryGrid([
        ["Status", readable(capsule.status), "Current agent status"],
        ["Capabilities", capsule.capability_ids.length, "Assigned tools"],
        ["Access permissions", projection.grants.length, "Access rules for this agent"],
        ["Delegation depth", capsule.can_create_children ? capsule.max_descendant_depth : 0, "How many levels of agents it can create"]
      ]);

      if (deps.openRolePacks) {
        const distill = button("Distill Skills & Role Pack");
        distill.addEventListener("click", () => deps.openRolePacks(capsule.capsule_id));
        root.append(distill);
      }

      const identity = sectionPanel("IDENTITY", "Agent information");
      identity.append(definitionList([
        ["Agent", capsule.capsule_id], ["Session", resolved.sessionId], ["Name", capsule.name],
        ["Kind", readable(capsule.capsule_kind)], ["Origin", readable(capsule.origin)],
        ["Parent", capsule.parent_capsule_id || "Graph root"], ["Isolation", capsule.isolation_level === "logical" ? "Separate session (not a full OS sandbox)" : `Requested: ${readable(capsule.isolation_level)}; enforcement not verified`],
        ["Revision", capsule.revision], ["Created", formatTimestamp(capsule.created_at_ns)],
        ["Updated", formatTimestamp(capsule.updated_at_ns)], ["Checkpoint", capsule.checkpoint_id || "None"],
        ["Model route", capsule.model_route_ref || "Unbound"]
      ]));

      identity.append(element("p", "muted", "Conversations, memory and account permissions are separate. Workers can share an assigned project. Offline test commands use a Linux sandbox; native CLI tools follow their provider’s restrictions."));

      const authority = sectionPanel("AUTHORITY", "Capabilities and projects");
      const capabilities = element("div", "creator-chip-row");
      (capsule.capability_ids.length ? capsule.capability_ids : ["No explicit capability assignments"]).forEach((value) => capabilities.append(chip(value)));
      const projects = element("div", "creator-chip-row");
      (capsule.project_ids.length ? capsule.project_ids : ["No project associations"]).forEach((value) => projects.append(chip(value)));
      authority.append(element("h4", "", "Capabilities"), capabilities, element("h4", "", "Projects"), projects);

      const grants = sectionPanel("VISIBILITY", "Current and previous access permissions");
      const grantRows = boundedRecords(projection.grants);
      grants.append(recordGrid(grantRows.items.map((grant) => recordCard(grant.grant_id, grant.revoked_at_ns === null ? "active" : "revoked", [
        ["Subject", grant.subject_capsule_id], ["Grantee", `${grant.grantee_kind}:${grant.grantee_id}`],
        ["Scope", `${grant.scope_kind}:${grant.scope_id}`], ["Permissions", grant.permissions.join(", ")],
        ["Expires", grant.expires_at_ns === null ? "Never" : formatTimestamp(grant.expires_at_ns)]
      ])), "No access permissions are listed for this agent."));
      addOmitted(grants, grantRows.omitted, "visibility grants");

      const routing = sectionPanel("MODEL CONNECTION", "Model connection and instructions");
      routing.className += " agent-model-settings";
      if (state.routing.available) {
        const value = state.routing.value;
        const blockers = Array.isArray(value.blockers) ? value.blockers : [];
        routing.append(element("p", "inline-notice", value.system_policy_match === false
          ? "This agent uses older system instructions. Use New agent to start another conversation; this agent's history stays saved."
          : value.status === "current"
            ? "Agent instructions are up to date."
          : value.status === "uninitialized"
            ? "This agent will use the current instructions when it first starts."
          : blockers.length || value.rebind_allowed === false
            ? "Update blocked · Resolve the conditions below before updating this agent."
            : value.rebind_required === true
              ? "Update available · Use Update model routing below to apply the installed instructions."
              : "Routing status is not confirmed. Refresh or inspect the technical details."));
        for (const blocker of blockers) routing.append(element("p", "inline-notice", typeof blocker === 'string' ? readable(blocker) : boundedJson(blocker)));
        const proof = element("details", "governance-section");
        proof.append(element("summary", "", "Technical details"), element("pre", "media-json", boundedJson(value)));
        routing.append(proof);
      }
      else routing.append(element("p", "inline-notice", state.routing.reason || state.routing.error?.message || "The optional harness route policy is unavailable."));

      const changeModel = changeModelButton(capsule.name);
      routing.append(changeModel, element("p", "governance-scope-note",
        "Choose a model for future work. Running requests and workflow rounds keep their model; later rounds use the new selection. This page refreshes after a successful change."));

      const lifecycle = buildManageGovernanceControls({
        governanceClient: deps.governanceClient,
        projection,
        routing: state.routing,
        makeIdentity: deps.makeIdentity,
        onCommitted: () => mount.load(),
        notify: deps.notify,
        reportError: deps.reportError
      });
      const unavailable = disabledActions(
        ["Clone", "Export"],
        "Copying or exporting an agent is not available here yet."
      );
      const api = button("Open agent API documentation");
      api.disabled = !deps.navigate;
      api.addEventListener("click", () => deps.navigate?.("api", "documentation", { capabilityId: "orchestrators.manage" }));
      lifecycle.append(api);
      const details = element("details", "agent-settings-details panel");
      details.open = detailsOpen;
      details.addEventListener("toggle", () => { if (details.isConnected) detailsOpen = details.open; });
      details.append(element("summary", "", "Agent details, tools and access permissions"), summary, identity, authority, grants);
      root.append(routing, lifecycle, details, unavailable);
      replacePreservingFocus(target, root);
    }

    const mount = baseMount(deps, draw);
    if (mount.capsuleId === null) return mount;
    const dispose = mount.dispose, suspend = mount.suspend;
    mount.dispose = () => { modelSwitch?.dispose(); dispose(); };
    mount.suspend = () => { modelSwitch?.dispose(); suspend(); };
    mount.load = () => {
        state.status = "loading";
        state.error = null;
        draw();
        mount.requests.run("base", "orchestrator Manage load", async (signal) => {
          const [bundle, routing] = await Promise.all([
            readBundle(deps, mount.capsuleId, signal),
            readRouting(deps, mount.capsuleId, signal)
          ]);
          return { bundle, routing };
        }, ({ bundle, routing }) => {
          state.bundle = bundle;
          state.routing = routing;
          state.status = "ready";
          draw();
        }, (error) => {
          state.status = "error";
          state.error = error;
          draw();
        });
    };
    target = mount.target;
    mount.load();
    return mount;
  };
}

function assertMethod(value, method, field) {
  if (!value || typeof value[method] !== "function") throw new TypeError(`${field} must expose ${method}()`);
}

export function createOrchestratorWorkspaceRenderers(dependencies) {
  const deps = object(dependencies, "dependencies");
  if (typeof deps.panel !== "function") throw new TypeError("panel must be a function");
  if (typeof deps.getSelectedCapsuleId !== "function") throw new TypeError("getSelectedCapsuleId must be a function");
  if (deps.orchestratorSelector !== undefined && deps.orchestratorSelector !== null && typeof deps.orchestratorSelector !== "function") {
    throw new TypeError("orchestratorSelector must be a function or null");
  }
  if (deps.navigate !== undefined && deps.navigate !== null && typeof deps.navigate !== "function") throw new TypeError("navigate must be a function or null");
  if (deps.reportError !== undefined && typeof deps.reportError !== "function") throw new TypeError("reportError must be a function");
  assertMethod(deps.applicationClient, "invoke", "applicationClient");
  assertMethod(deps.apiClient, "discover", "apiClient");
  assertMethod(deps.orchestratorClient, "resolveCapsule", "orchestratorClient");
  for (const method of ["open", "state", "subscribe"]) assertMethod(deps.conversationClient, method, "conversationClient");
  for (const method of ["directory", "snapshot"]) assertMethod(deps.canvasClient, method, "canvasClient");
  for (const method of ["readOperation", "readInbox", "readLogs"]) assertMethod(deps.operationsClient, method, "operationsClient");
  assertMethod(deps.artifactClient, "readDetail", "artifactClient");
  assertMethod(deps.productStateClient, "subscribe", "productStateClient");
  assertMethod(deps.governanceClient, "manageOrchestrator", "governanceClient");
  if (typeof deps.makeIdentity !== "function") throw new TypeError("makeIdentity must be a function");
  if (deps.notify !== undefined && typeof deps.notify !== "function") throw new TypeError("notify must be a function");
  const normalized = Object.freeze({
    ...deps,
    orchestratorSelector: deps.orchestratorSelector ?? null,
    navigate: deps.navigate ?? null,
    reportError: deps.reportError ?? (() => {}),
    notify: deps.notify ?? (() => {})
  });
  return Object.freeze({
    process: createProcessRenderer(normalized),
    team: createTeamRenderer(normalized),
    context: createContextRenderer(normalized),
    artifacts: createArtifactsRenderer(normalized),
    evidence: createEvidenceRenderer(normalized),
    manage: createManageRenderer(normalized)
  });
}
