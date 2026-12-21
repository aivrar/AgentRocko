"use strict";
import { validateReviewCandidateIds } from "./isolated-build-options.js";

const ORCHESTRATOR_PATH = "/orchestrators";
const MAX_EXTERNAL_ID_CHARACTERS = 256;
const MAX_CAPSULE_PROJECTS = 256;
const OPAQUE_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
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
const MAX_CAPABILITY_ACTIONS = 128;

export class OrchestratorClientError extends Error {
  constructor(message, code = "orchestrator_client.invalid_response") {
    super(message);
    this.name = "OrchestratorClientError";
    this.code = code;
  }
}

export function validateExternalIdentifier(value, field) {
  if (typeof value !== "string" || !OPAQUE_ID.test(value)) {
    throw new TypeError(`${field} must be a bounded opaque identifier`);
  }
  return value;
}

export function validateWorkflowMessageTrigger(value) {
  requireObject(value, 'message trigger');
  if (Object.keys(value).sort().join(',') !== 'message_id,sender_capsule_id') {
    throw new TypeError('Message trigger fields differ from the exact contract');
  }
  for (const name of ['message_id', 'sender_capsule_id']) {
    const id = value[name];
    if (typeof id !== 'string' || id.length < 1 || id.length > 128 || /[^!-~]/.test(id)) {
      throw new TypeError(`${name} must be an exact ID of at most128 visible ASCII characters`);
    }
  }
  return value;
}

export function validateWorkflowInbox(value) {
  requireObject(value, 'inbox');
  workflowRequire(Object.keys(value).sort().join(',') === 'after_sequence,message_types,sender_capsule_id', 'Inbox fields differ from the exact contract');
  validateExternalIdentifier(value.sender_capsule_id, 'inbox sender');
  workflowRequire(value.sender_capsule_id.length <= 192, 'Inbox sender exceeds its bound');
  const kinds = ['assignment', 'question', 'status', 'artifact', 'evidence', 'blocker', 'proposal', 'completion'];
  workflowRequire(Array.isArray(value.message_types) && value.message_types.length >= 1 && value.message_types.length <= kinds.length &&
    new Set(value.message_types).size === value.message_types.length && value.message_types.every(kind => kinds.includes(kind)), 'Choose distinct supported inbox message types');
  workflowInteger(value.after_sequence, 0, 1000000);
  return value;
}

function requireObject(value, field) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new OrchestratorClientError(`${field} must be an object`);
  }
  return value;
}

function requireSafeNonnegativeInteger(value, field) {
  if (!Number.isSafeInteger(value) || value < 0) {
    throw new OrchestratorClientError(`${field} must be a safe nonnegative integer`);
  }
  return value;
}

function requireText(value, field, maximumBytes) {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    new TextEncoder().encode(value).byteLength > maximumBytes
  ) {
    throw new OrchestratorClientError(`${field} must be bounded nonempty text`);
  }
  return value;
}

function queryPath(parameters) {
  const query = new URLSearchParams(parameters);
  return `${ORCHESTRATOR_PATH}?${query.toString()}`;
}

function validateProjectIds(value) {
  if (!Array.isArray(value) || value.length > MAX_CAPSULE_PROJECTS) {
    throw new OrchestratorClientError("capsule.project_ids must be a bounded array");
  }
  const result = value.map((item) => validateExternalIdentifier(item, "project_id"));
  if (new Set(result).size !== result.length) {
    throw new OrchestratorClientError("capsule.project_ids must be unique");
  }
  return Object.freeze(result.slice().sort());
}

function validateCapabilityActions(value) {
  if (!Array.isArray(value) || value.length > MAX_CAPABILITY_ACTIONS) {
    throw new OrchestratorClientError("orchestrator actions must be a bounded array");
  }
  const actions = value.map((item) => validateExternalIdentifier(item, "action"));
  if (new Set(actions).size !== actions.length) {
    throw new OrchestratorClientError("orchestrator actions must be unique");
  }
  if (!actions.includes("capsule")) {
    throw new OrchestratorClientError(
      "orchestrator capabilities do not advertise capsule reads"
    );
  }
  return actions;
}

const WORKFLOW_ID = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;
const WORKFLOW_STATUSES = new Set([
  "ready", "active", "paused", "pausing", "stopping", "reviewing",
  "repair_pending", "waiting_resources", "waiting_children", "waiting", "busy", "accepted",
  "blocked", "cancelled", "cleanup_required"
]);
const WORKFLOW_TERMINAL = new Set(["accepted", "blocked", "cancelled"]);
const WORKFLOW_CONTROLS = new Set(["active", "paused", "cancelled"]);

function workflowRequire(condition, message) {
  if (!condition) throw new OrchestratorClientError(message);
}

function workflowIdentifier(value) {
  workflowRequire(typeof value === "string" && WORKFLOW_ID.test(value), "Workflow identifier is invalid");
  return value;
}

function workflowCursor(value) {
  workflowRequire(value === null || (typeof value === "string" && value.length <= 256), "Workflow cursor is invalid");
  return value;
}

function workflowInteger(value, minimum, maximum) {
  workflowRequire(Number.isSafeInteger(value) && value >= minimum && value <= maximum, "Workflow integer is outside its bounds");
}

function workflowText(value, maximum = 16384) {
  workflowRequire(typeof value === "string" && new TextEncoder().encode(value).byteLength <= maximum, "Workflow text is invalid");
}

// Copy only bounded plain JSON. Count its encoded size before domain validation,
// never invoke getters/toJSON, and never freeze transport-owned objects.
function workflowJson(value) {
  let bytes = 0;
  let nodes = 0;
  const ancestors = new Set();
  const encoder = new TextEncoder();
  function charge(amount) {
    bytes += amount;
    workflowRequire(bytes <= 1024 * 1024, "Workflow response exceeds 1 MiB");
  }
  function string(value) {
    workflowText(value, 65536);
    charge(encoder.encode(JSON.stringify(value)).byteLength);
  }
  function copy(item, depth) {
    workflowRequire(++nodes <= 65536 && depth <= 32, "Workflow JSON exceeds structural bounds");
    if (item === null || typeof item === "boolean") {
      charge(item === null ? 4 : item ? 4 : 5);
      return item;
    }
    if (typeof item === "string") {
      string(item);
      return item;
    }
    if (typeof item === "number") {
      workflowRequire(Number.isFinite(item), "Workflow JSON contains a nonfinite number");
      charge(JSON.stringify(item).length);
      return item;
    }
    workflowRequire(typeof item === "object" && item !== null, "Workflow response must contain only JSON");
    const array = Array.isArray(item);
    const prototype = Object.getPrototypeOf(item);
    workflowRequire(array ? prototype === Array.prototype : prototype === Object.prototype || prototype === null, "Workflow JSON must be plain");
    workflowRequire(!ancestors.has(item), "Workflow JSON contains a cycle");
    ancestors.add(item);
    const keys = Reflect.ownKeys(item);
    workflowRequire(keys.length <= 65536, "Workflow object exceeds structural bounds");
    const result = array ? [] : {};
    charge(2);
    let count = 0;
    if (array) workflowRequire(keys.length === item.length + 1, "Workflow arrays must be dense JSON arrays");
    for (const key of keys) {
      if (array && key === "length") continue;
      workflowRequire(typeof key === "string", "Workflow JSON keys must be strings");
      if (array) workflowRequire(key === String(count), "Workflow array contains a non-index property");
      const descriptor = Object.getOwnPropertyDescriptor(item, key);
      workflowRequire(descriptor && descriptor.enumerable && Object.prototype.hasOwnProperty.call(descriptor, "value"), "Workflow JSON contains an accessor or hidden property");
      if (count++) charge(1);
      if (!array) {
        string(key);
        charge(1);
      }
      Object.defineProperty(result, key, {
        value: copy(descriptor.value, depth + 1),
        enumerable: true, writable: true, configurable: true
      });
    }
    ancestors.delete(item);
    return Object.freeze(result);
  }
  return copy(value, 0);
}

export function validateWorkflowRecovery(value) {
  if(value===null)return value; // Recovery turned off.
  requireObject(value, 'failure recovery');
  const keys=['retry_once','fallback_capsules','minimum_context_tokens','privacy'];
  workflowRequire(Object.keys(value).length===keys.length&&keys.every(k=>Object.hasOwn(value,k)), 'Invalid recovery fields');
  workflowRequire(typeof value.retry_once==='boolean'&&['local_only','remote_allowed','route'].includes(value.privacy),'Invalid recovery policy');
  workflowInteger(value.minimum_context_tokens,512,2097152);
  requireObject(value.fallback_capsules,'backup agents');
  const ids=Object.entries(value.fallback_capsules), id=/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;
  workflowRequire(ids.length<=64,'Too many backup assignments');
  for(const [wid,refs] of ids) workflowRequire(id.test(wid)&&Array.isArray(refs)&&refs.length>=1&&refs.length<=4&&
    refs.every(ref=>typeof ref==='string'&&id.test(ref))&&new Set(refs).size===refs.length,'Invalid backup agent order');
  return value;
}

export function validateWorkflowFileScopes(scopes) {
  requireObject(scopes, "workflow file scopes");
  const entries = Object.entries(scopes);
  workflowRequire(entries.length >= 1 && entries.length <= 64, "File scopes require 1–64 editing assignments");
  for (const [id, paths] of entries) {
    workflowRequire(/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(id) &&
      Array.isArray(paths) && paths.length >= 1 && paths.length <= 64 &&
      new Set(paths).size === paths.length &&
      paths.every(path => typeof path === "string" && path.length > 0 &&
        new TextEncoder().encode(path).length <= 4096 && !/[\\:\u0000\r\n]/.test(path) &&
        path.split("/").every(part => !["", ".", "..", ".git", ".recovery", "__pycache__"].includes(part))),
      "Each editing task needs a list of different file paths within its workspace copy.");
  }
}

const MAX_WORKFLOW_ROUNDS = 17; // Source305: round indexes 0-16, the host's storage guard (MAX_ROUND_INDEX).
function workflowPolicy(policy) {
  requireObject(policy, "workflow.policy");
  const fields = ["max_repair_rounds", "max_workers", "deadline_seconds", "task_list_requested"];
  workflowRequire(Object.keys(policy).every(k=>fields.includes(k)||k==='failure_recovery'||k==='file_scopes'||k==='remove_paths') && fields.every((key) => Object.prototype.hasOwnProperty.call(policy, key)), "Workflow policy is invalid");
  if(Object.hasOwn(policy,'file_scopes'))validateWorkflowFileScopes(policy.file_scopes);
  if(Object.hasOwn(policy,'remove_paths'))workflowRequire(Array.isArray(policy.remove_paths)&&policy.remove_paths.length>=1&&policy.remove_paths.length<=64&&new Set(policy.remove_paths).size===policy.remove_paths.length&&policy.remove_paths.every(p=>typeof p==='string'&&Object.values(policy.file_scopes||{}).some(paths=>paths.includes(p))),"Workflow removal paths are invalid"); // Source232
  if(Object.hasOwn(policy,'failure_recovery'))validateWorkflowRecovery(policy.failure_recovery);
  if (policy.max_repair_rounds !== null) workflowInteger(policy.max_repair_rounds, 0, 4); // null: while progress
  workflowInteger(policy.max_workers, 1, 16);
  workflowInteger(policy.deadline_seconds, 30, 7200);
  workflowRequire(typeof policy.task_list_requested === "boolean", "Workflow task-list policy is invalid");
}

function executionArtifact(value) {
  requireObject(value, "output artifact");
  workflowRequire(/^[0-9a-f]{64}$/.test(value.sha256) && value.artifact_id === `sha256:${value.sha256}`, "Output artifact identity is invalid");
  workflowInteger(value.size_bytes, 0, 16 * 1024 * 1024);
  return value;
}

function executionEventReference(value, expected) {
  requireObject(value, "evidence event reference");
  requireObject(expected, "saved event reference");
  const keys = ["stream_id", "event_id", "event_hash"];
  validateExternalIdentifier(value.stream_id, "event stream");
  validateExternalIdentifier(value.event_id, "event ID");
  workflowRequire(Object.keys(value).length === keys.length && Object.keys(expected).length === keys.length &&
    /^[0-9a-f]{64}$/.test(value.event_hash) && keys.every(key => value[key] === expected[key]),
    "Child evidence event reference changed");
}

function executionPage(value, operationId, workloadId, artifact, offset, limit) {
  requireObject(value, "output page");
  workflowRequire(value.operation_id === operationId && value.workload_id === workloadId, "Output page crossed identity");
  executionArtifact(value.artifact);
  workflowRequire(value.artifact.sha256 === artifact.sha256 && value.artifact.size_bytes === artifact.size_bytes, "Output artifact changed during inspection");
  workflowRequire(value.offset === offset && value.offset_unit === "characters", "Output page offset is invalid");
  workflowText(value.content, limit * 4);
  const length = Array.from(value.content).length;
  workflowRequire(length <= limit && typeof value.complete === "boolean" &&
    (value.complete ? value.next_offset === null : length > 0 && value.next_offset === offset + length), "Output pagination is inconsistent");
  return value;
}

function executionProjection(payload, capsuleId, operationId) {
  const operation = requireObject(payload.operation, "execution");
  workflowRequire(operation.schema_version === 1 && operation.operation_id === operationId && operation.owner_capsule_id === capsuleId, "Execution crossed identity or schema");
  workflowRequire(["active", "paused", "completed", "failed", "cancelled"].includes(operation.status), "Execution status is invalid");
  workflowRequire(Array.isArray(operation.workloads) && operation.workloads.length <= 64, "Execution task bound exceeded");
  const tasks = new Map();
  for (const task of operation.workloads) {
    validateExternalIdentifier(task.workload_id, "workload_id");
    validateExternalIdentifier(task.owner_capsule_id, "task.owner_capsule_id");
    workflowRequire(!tasks.has(task.workload_id), "Execution repeats a task");
    workflowRequire(["pending", "admitted", "running", "verifying", "reviewing", "waiting_children", "cancel_requested", "completed", "failed", "cancelled"].includes(task.state), "Execution task state is invalid");
    workflowInteger(task.attempt, 0, 2147483647);
    if (task.failure_reason != null) workflowText(task.failure_reason);
    tasks.set(task.workload_id, task);
  }
  const outputs = requireObject(payload.outputs, "execution outputs");
  workflowRequire(Object.keys(outputs).length <= tasks.size, "Execution has excess outputs");
  for (const [id, receipt] of Object.entries(outputs)) {
    requireObject(receipt, "execution output");
    workflowRequire(tasks.has(id) && receipt.workload_id === id && receipt.operation_id === operationId &&
      receipt.capsule_id === tasks.get(id).owner_capsule_id && ["worker", "reviewer"].includes(receipt.role), "Execution output crossed task identity");
    executionArtifact(receipt.artifact);
    if (receipt.review != null) {
      requireObject(receipt.review, "review receipt");
      workflowRequire(["approved", "rejected"].includes(receipt.review.verdict), "Review verdict is invalid");
    }
  }
  if (payload.output_pages != null) {
    requireObject(payload.output_pages, "execution previews");
    workflowRequire(Object.keys(payload.output_pages).length <= 8, "Execution preview bound exceeded");
    let previewBytes = 0;
    for (const [id, page] of Object.entries(payload.output_pages)) {
      workflowRequire(Object.hasOwn(outputs, id), "Preview has no output receipt");
      executionPage(page, operationId, id, outputs[id].artifact, 0, 16000);
      previewBytes += new TextEncoder().encode(JSON.stringify(page)).byteLength;
      workflowRequire(previewBytes <= 16000, "Execution preview byte budget exceeded");
    }
  }
  if (payload.partial_work != null) {
    const partial = requireObject(payload.partial_work, "partial work");
    workflowRequire(partial.raw_worker_content_included === false, "Partial work cannot include private worker content");
    if (partial.notice != null) workflowRequire(typeof partial.notice === 'string' && partial.notice.length <= 4096, "Partial work notice is invalid");
    workflowRequire(Array.isArray(partial.tool_receipts) && partial.tool_receipts.length <= 8, "Partial work receipt bound exceeded");
    requireSafeNonnegativeInteger(partial.omitted_receipts, "omitted receipts");
    requireSafeNonnegativeInteger(partial.unverifiable_receipts, "unverifiable receipts");
    for (const row of partial.tool_receipts) {
      requireObject(row, "partial work receipt");
      workflowRequire(tasks.has(row.workload_id) && !Object.hasOwn(outputs, row.workload_id) &&
          ["running", "failed", "cancelled"].includes(tasks.get(row.workload_id).state), "Partial work crossed task identity");
      workflowInteger(row.attempt, 1, tasks.get(row.workload_id).attempt);
      validateExternalIdentifier(row.tool_id, "partial tool");
      workflowRequire(["succeeded", "failed", "indeterminate"].includes(row.status), "Partial tool status is invalid");
      for (const key of ["event_hash", "receipt_sha256", "content_sha256"]) {
        workflowRequire(typeof row[key] === "string" && /^[0-9a-f]{64}$/.test(row[key]), "Partial receipt hash is invalid");
      }
      if (row.observed_build_result != null) {
        requireObject(row.observed_build_result, "saved build result");
        if (row.observed_build_result.candidate_id != null) validateExternalIdentifier(row.observed_build_result.candidate_id, "saved candidate");
      }
    }
  }
  return payload;
}

function workflowProjection(payload, capsuleId, workflowId) {
  requireObject(payload, "workflow response");
  const workflow = requireObject(payload.workflow, "workflow");
  workflowRequire(workflow.schema_version === 1, "Workflow schema is unsupported");
  workflowRequire(workflowIdentifier(workflow.workflow_id) === workflowId && workflow.owner_capsule_id === capsuleId, "Workflow response crossed identity");
  workflowRequire(WORKFLOW_STATUSES.has(workflow.status), "Workflow status is unsupported");
  workflowRequire(WORKFLOW_CONTROLS.has(workflow.desired_control), "Workflow desired control is unsupported");
  workflowRequire(typeof workflow.has_run_request === "boolean", "Workflow run intent must be boolean");
  if (Object.hasOwn(workflow, 'revision_source')) {
    const receipt = requireObject(workflow.revision_source, 'revision source');
    const request = requireObject(receipt.request, 'revision request');
    workflowRequire(workflowIdentifier(request.workflow_id) !== workflowId, 'Revision cannot refer to itself');
    workflowInteger(request.revision, 1, 256); workflowText(request.rationale, 4096);
    workflowRequire(typeof receipt.source_config_sha256 === 'string' && /^[a-f0-9]{64}$/.test(receipt.source_config_sha256),
      'Revision source identity is invalid');
    workflowRequire(Array.isArray(request.accepted_suggestions) && request.accepted_suggestions.length <= 20
      && Array.isArray(receipt.accepted_suggestions) && receipt.accepted_suggestions.length === request.accepted_suggestions.length,
      'Revision suggestion receipt is inconsistent');
  }
  if (Object.hasOwn(workflow, 'follow_up')) {  // Source309b: follow-up work carries why it was started.
    const reason = requireObject(workflow.follow_up, 'follow-up').reason;
    workflowText(reason, 800); workflowRequire(reason.length >= 1 && reason.length <= 200, 'Follow-up reason is invalid');
  }
  if (Object.hasOwn(workflow, 'request_limits')) {  // Source309c: the request's caps and expiry as they stand.
    const limits = requireObject(workflow.request_limits, 'request limits');
    for (const key of ['workflows', 'max_workflows', 'automatic_turns', 'max_automatic_turns', 'agents',
      'max_agents', 'extensions']) {
      workflowInteger(limits[key], 0, 64);
    }
    workflowInteger(limits.expires_at_ms, 1, 253402300799999);
  }
  if (Object.hasOwn(workflow, 'not_before_at_ms')) {
    workflowRequire(workflow.has_run_request, 'Scheduled workflow lacks run intent');
    workflowInteger(workflow.not_before_at_ms, 1, 253402300799999);
  }
  if (Object.hasOwn(workflow, 'wait_for_message')) {
    workflowRequire(workflow.has_run_request && typeof workflow.message_received === 'boolean', 'Message trigger lacks execution intent or receipt state');
    validateWorkflowMessageTrigger(workflow.wait_for_message);
  } else workflowRequire(!Object.hasOwn(workflow, 'message_received'), 'Message receipt lacks a trigger');
  if (Object.hasOwn(workflow, 'repeat')) {
    const repeat = requireObject(workflow.repeat, 'repeat');
    if (Object.hasOwn(repeat, 'inbox')) validateWorkflowInbox(repeat.inbox);
    workflowInteger(repeat.count, Object.hasOwn(repeat, 'inbox') ? 1 : 2, 8);
    workflowInteger(repeat.interval_seconds, 1, 21600);
    workflowInteger(repeat.completed, 0, repeat.count);
    if (repeat.next_at_ms !== null) workflowInteger(repeat.next_at_ms, 1, 253402300799999);
    workflowRequire(Array.isArray(repeat.runs) && repeat.runs.length <= repeat.count, 'Repeated runs exceed their bound');
    const ids = new Set();
    repeat.runs.forEach((run, index) => {
      requireObject(run, 'repeated run');
      workflowRequire(run.index === index + 1 && WORKFLOW_STATUSES.has(run.status), 'Repeated run sequence is invalid');
      const id = workflowIdentifier(run.workflow_id);
      workflowRequire(id !== workflowId && !ids.has(id), 'Repeated workflow identity is invalid'); ids.add(id);
    });
    workflowRequire(repeat.completed === repeat.runs.filter(run => run.status === 'accepted').length,
      'Repeated completion count is inconsistent');
    if (Object.hasOwn(repeat, 'inbox')) {
      workflowRequire(Array.isArray(repeat.inputs) && repeat.inputs.length >= repeat.runs.length &&
        repeat.inputs.length <= Math.min(repeat.count, repeat.runs.length + 1), 'Inbox capture count is inconsistent');
      let sequence = repeat.inbox.after_sequence;
      repeat.inputs.forEach((item, index) => {
        requireObject(item, 'inbox input');
        workflowRequire(item.index === index + 1 && item.sender_capsule_id === repeat.inbox.sender_capsule_id, 'Inbox input identity differs');
        validateExternalIdentifier(item.message_id, 'inbox message');
        workflowInteger(item.sequence, sequence + 1, 1000000); sequence = item.sequence;
        workflowRequire(typeof item.message_sha256 === 'string' && /^[0-9a-f]{64}$/.test(item.message_sha256), 'Inbox input hash is invalid');
      });
    } else workflowRequire(!Object.hasOwn(repeat, 'inputs'), 'Inbox captures lack a policy');
  }
  if (Object.hasOwn(workflow, 'repeat_parent')) {
    const parent = requireObject(workflow.repeat_parent, 'repeat parent');
    workflowRequire(!Object.hasOwn(workflow, 'repeat') && workflowIdentifier(parent.workflow_id) !== workflowId,
      'Repetition parent identity is invalid');
    workflowInteger(parent.index, 1, 8);
  }
  workflowRequire(["clear", "active", "cleanup_required"].includes(workflow.resource_status), "Workflow resource status is unsupported");
  if (workflow.reason !== null) workflowText(workflow.reason);
  requireSafeNonnegativeInteger(workflow.revision, "workflow.revision");
  workflowPolicy(workflow.policy);
  let freeRestartRounds = 0;
  if (Array.isArray(workflow.rounds)) {
    const seen = new Map();
    for (const round of workflow.rounds) {
      const decisions = Array.isArray(round?.recovery?.decisions) ? round.recovery.decisions : [];
      let allFree = decisions.length > 0;
      for (const row of decisions) {
        const step = row?.workload_id;
        if (typeof step === "string" && row?.code === "cli_job_interrupted" && row?.action === "retry" && !Object.hasOwn(row, "to_route_ref")) {
          const next = (seen.get(step) ?? 0) + 1;
          seen.set(step, next);
          allFree = allFree && next <= 3;
        } else {
          allFree = false;
        }
      }
      if (allFree) freeRestartRounds += 1;
    }
  }
  const maxPolicyRounds = Math.min(MAX_WORKFLOW_ROUNDS, (workflow.policy.max_repair_rounds ?? MAX_WORKFLOW_ROUNDS - 1) + freeRestartRounds + 1);
  workflowRequire(Array.isArray(workflow.rounds) && workflow.rounds.length <= MAX_WORKFLOW_ROUNDS && workflow.rounds.length <= maxPolicyRounds, "Workflow rounds exceed policy");
  const operations = new Set();
  workflow.rounds.forEach((round, index) => {
    requireObject(round, "workflow round");
    workflowInteger(round.round_index, 0, MAX_WORKFLOW_ROUNDS - 1);
    workflowRequire(round.round_index === index, "Workflow rounds are not contiguous");
    const operationId = validateExternalIdentifier(round.operation_id, "round.operation_id");
    workflowRequire(!operations.has(operationId), "Workflow repeats an operation");
    operations.add(operationId);
    workflowRequire(["prepared", "active", "paused", "completed", "failed", "cancelled"].includes(round.operation_status), "Workflow operation status is unsupported");
    if (Object.prototype.hasOwnProperty.call(round, "supervisor_status")) workflowText(round.supervisor_status, 64);
    if(Object.hasOwn(round,'recovery')) {
      const recovery=round.recovery;requireObject(recovery,'recovery receipt');
      workflowRequire(index>0&&recovery.source_operation_id===workflow.rounds[index-1].operation_id&&
        Array.isArray(recovery.decisions)&&recovery.decisions.length>=1&&recovery.decisions.length<=64,'Invalid recovery source');
      for(const decision of recovery.decisions){requireObject(decision,'recovery decision');
        for(const key of ['workload_id','from_capsule_id','to_capsule_id','code'])validateExternalIdentifier(decision[key],key);
        workflowRequire(['retry','fallback'].includes(decision.action),'Invalid recovery action');}
    }
  });
  const currentOperationId = workflow.rounds.length ? workflow.rounds[workflow.rounds.length - 1].operation_id : null;
  workflowRequire(workflow.current_operation_id === currentOperationId, "Workflow current operation is inconsistent");
  const outputs = requireObject(workflow.outputs, "workflow.outputs");
  workflowRequire(Object.keys(outputs).length <= 64, "Workflow outputs exceed their bound");
  // Receipts remain opaque metadata; preserve every reference without fetching it.
  for (const receipt of Object.values(outputs)) requireObject(receipt, "workflow output receipt");
  workflowRequire(Array.isArray(workflow.suggested_tasks) && workflow.suggested_tasks.length <= 64, "Workflow suggestions exceed their bound");
  for (const suggestion of workflow.suggested_tasks) {
    requireObject(suggestion, "workflow suggestion");
    workflowText(suggestion.title, 160);
    workflowText(suggestion.reason, 1024);
    workflowRequire(Array.isArray(suggestion.workload_ids) && suggestion.workload_ids.length >= 1 && suggestion.workload_ids.length <= 64, "Workflow suggestion workload IDs exceed their bounds");
    const ids = suggestion.workload_ids.map((id) => validateExternalIdentifier(id, "suggestion.workload_id"));
    workflowRequire(new Set(ids).size === ids.length, "Workflow suggestion workload IDs repeat");
  }
  if (!workflow.policy.task_list_requested) {
    workflowRequire(workflow.task_list === null, "Unrequested workflow task list must be null");
  } else {
    workflowRequire(Array.isArray(workflow.task_list) && workflow.task_list.length <= 64, "Workflow task list exceeds its bound");
    const taskIds = new Set();
    for (const task of workflow.task_list) {
      requireObject(task, "workflow task");
      const taskId = validateExternalIdentifier(task.workload_id, "task.workload_id");
      workflowRequire(!taskIds.has(taskId), "Workflow repeats a task");
      taskIds.add(taskId);
      workflowText(task.prompt, 65536);
      workflowRequire(["worker", "reviewer"].includes(task.role), "Workflow task role is unsupported");
      requireText(task.status, "task.status", 64);
      workflowRequire(Array.isArray(task.depends_on) && task.depends_on.length <= 64, "Workflow task dependencies exceed their bound");
      const dependencies = task.depends_on.map((id) => validateExternalIdentifier(id, "task dependency"));
      workflowRequire(new Set(dependencies).size === dependencies.length, "Workflow task dependencies repeat");
    }
  }
  if (WORKFLOW_TERMINAL.has(workflow.status)) {
    workflowRequire(workflow.resource_status === "clear", "Terminal workflow resources are not clear");
  }
  const completion = payload.completion;
  if (completion !== null) {
    requireObject(completion, "workflow completion");
    workflowRequire(completion.schema_version === 1 && completion.workflow_id === workflowId && completion.owner_capsule_id === capsuleId, "Workflow completion crossed identity or schema");
    workflowInteger(completion.round_count, 0, MAX_WORKFLOW_ROUNDS); // Source305
    if (completion.reason !== null) workflowText(completion.reason);
    workflowRequire(WORKFLOW_TERMINAL.has(completion.status) && completion.status === workflow.status && workflow.resource_status === "clear" && completion.current_operation_id === currentOperationId && completion.round_count === workflow.rounds.length, "Workflow completion is inconsistent");
  }
  const dispatch = requireObject(payload.dispatch, "workflow dispatch");
  requireText(dispatch.state, "dispatch.state", 64);
  workflowRequire(typeof dispatch.active === "boolean", "Workflow dispatch activity is invalid");
  workflowRequire(dispatch.recovery_required === undefined || typeof dispatch.recovery_required === "boolean",
    "Workflow cleanup recovery state is invalid");
  const delivery = payload.delivery ?? null;
  if (delivery !== null) {
    requireObject(delivery, "workflow delivery");
    workflowRequire(delivery.workflow_id === workflowId, "Workflow delivery crossed identity");
    workflowRequire(["waiting_workflow", "waiting_parent", "pending", "delivering", "delivered", "deferred",
      "waiting_approval", "resume_requested", "failed", "cancelled", "indeterminate", "blocked",
      "cleanup_required"].includes(delivery.state), "Workflow delivery state is invalid");
    if (delivery.request_id !== null) validateExternalIdentifier(delivery.request_id, "delivery.request_id");
    workflowInteger(delivery.revision, 0, 256);
    workflowInteger(delivery.deferrals, 0, 64);
    workflowInteger(delivery.remaining_automatic_turns, 0, 32);
    workflowInteger(delivery.remaining_workflows, 0, 64);
    if (delivery.reason !== null) workflowText(delivery.reason);
    if (delivery.service !== undefined) {
      const service = requireObject(delivery.service, "delivery service health");
      workflowRequire(["running", "retrying", "failed", "stopping", "stopped"].includes(service.state),
        "Delivery service health is invalid");
      workflowInteger(service.retry_attempt, 0, 3);
      workflowInteger(service.retry_at_ms, 0, Number.MAX_SAFE_INTEGER);
      if (service.skipped_record_count !== undefined) workflowInteger(service.skipped_record_count, 0, 128);
      if (service.skipped_records !== undefined) {
        workflowRequire(Array.isArray(service.skipped_records) && service.skipped_records.length <= 16,
          "Skipped delivery records exceed their bound");
        for (const record of service.skipped_records) {
          workflowRequire(['root', 'workflow'].includes(record.kind), "Skipped delivery record kind is invalid");
          workflowText(record.id); workflowText(record.error_type);
        }
      }
      workflowRequire(typeof service.active === "boolean", "Delivery service activity is invalid");
      if (service.reason !== null) workflowText(service.reason);
      if (service.error_type !== null) workflowText(service.error_type);
    }
  }
  return Object.freeze({ workflow, completion, dispatch, ...(delivery === null ? {} : { delivery }) });
}

export function projectCapsuleIdentity(payload, capsuleId) {
  const selectedCapsuleId = validateExternalIdentifier(capsuleId, "capsule_id");
  requireObject(payload, "orchestrator capsule response");
  const capsule = requireObject(payload.capsule, "capsule");
  if (validateExternalIdentifier(capsule.capsule_id, "capsule.capsule_id") !== selectedCapsuleId) {
    throw new OrchestratorClientError("orchestrator capsule response crossed identity");
  }
  const session = requireObject(capsule.session, "capsule.session");
  if (session.schema_version !== 1) {
    throw new OrchestratorClientError("capsule.session schema version is unsupported");
  }
  const sessionId = validateExternalIdentifier(
    session.session_id,
    "capsule.session.session_id"
  );
  if (!CAPSULE_KINDS.has(capsule.capsule_kind)) {
    throw new OrchestratorClientError("capsule.capsule_kind is unsupported");
  }
  const revision = requireSafeNonnegativeInteger(capsule.revision, "capsule.revision");
  if (!CAPSULE_STATES.has(capsule.status)) {
    throw new OrchestratorClientError("capsule.status is unsupported");
  }
  const status = capsule.status;
  const name = requireText(capsule.name, "capsule.name", 16 * 1024);
  return Object.freeze({
    capsuleId: selectedCapsuleId,
    sessionId,
    capsuleKind: capsule.capsule_kind,
    status,
    revision,
    name,
    projectIds: validateProjectIds(capsule.project_ids)
  });
}

export class OrchestratorClient {
  constructor(applicationClient) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") {
      throw new TypeError("applicationClient must expose invoke()");
    }
    this._applicationClient = applicationClient;
  }

  async capabilities({ signal = null } = {}) {
    const payload = requireObject(
      await this._applicationClient.invoke(queryPath({ action: "capabilities" }), {
        method: "GET",
        signal
      }),
      "orchestrator capabilities"
    );
    const masterCapsuleId = validateExternalIdentifier(
      payload.master_capsule_id,
      "master_capsule_id"
    );
    const graphId = validateExternalIdentifier(payload.graph_id, "graph_id");
    validateCapabilityActions(payload.actions);
    return Object.freeze({ graphId, masterCapsuleId });
  }

  async resolveCapsule(capsuleId, { signal = null } = {}) {
    const selectedCapsuleId = validateExternalIdentifier(capsuleId, "capsule_id");
    const payload = requireObject(
      await this._applicationClient.invoke(
        queryPath({ action: "capsule", capsule_id: selectedCapsuleId, view: "identity" }),
        { method: "GET", signal }
      ),
      "orchestrator capsule response"
    );
    return projectCapsuleIdentity(payload, selectedCapsuleId);
  }

  async listWorkflowDirectory({ mode = 'newest', cursor = null, signal = null, limit = 16 } = {}) {
    workflowRequire(['newest', 'active'].includes(mode), 'Workflow directory mode is invalid');
    const validCursor = value => value === null || (typeof value === 'string' && value.length <= 256 &&
      (mode === 'newest' ? /^n1:[1-9][0-9]{0,18}:[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/.test(value)
        : /^a1:[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(value)));
    workflowRequire(validCursor(cursor), 'Workflow directory cursor is invalid');
    workflowInteger(limit, 1, 32);
    const parameters = { action: 'workflow_directory', mode, limit: String(limit) };
    if (cursor !== null) parameters.cursor = cursor;
    const payload = requireObject(workflowJson(await this._applicationClient.invoke(queryPath(parameters), {
      method: 'GET', signal
    })), 'global workflow directory');
    workflowRequire(payload.schema_version === 1 && payload.mode === mode && typeof payload.available === 'boolean',
      'Workflow directory scope or availability differs');
    workflowRequire(mode !== 'newest' || payload.available, 'Durable workflow directory cannot be unavailable');
    workflowRequire(Array.isArray(payload.workflows) && payload.workflows.length <= limit, 'Workflow page exceeds its bound');
    workflowInteger(payload.scanned_count, 0, limit); workflowInteger(payload.failed_count, 0, limit);
    workflowRequire(payload.scanned_count >= payload.workflows.length + payload.failed_count &&
      payload.incomplete === (payload.failed_count > 0), 'Workflow directory counts differ');
    workflowRequire(typeof payload.has_more === 'boolean' && validCursor(payload.next_cursor) &&
      (payload.next_cursor === null || payload.next_cursor !== cursor),
      'Workflow directory cursor did not advance');
    workflowRequire(payload.has_more === (payload.next_cursor !== null), 'Workflow directory continuation differs');
    workflowRequire(payload.available || (payload.scanned_count === 0 && !payload.has_more), 'Unavailable directory has current rows');
    const seen = new Set();
    const workflows = payload.workflows.map(row => {
      requireObject(row, 'workflow directory row');
      workflowIdentifier(row.workflow_id); validateExternalIdentifier(row.owner_capsule_id, 'workflow owner');
      workflowRequire(!seen.has(row.workflow_id), 'Workflow directory repeats identity'); seen.add(row.workflow_id);
      workflowInteger(row.created_at_ms, 0, 253402300799999);
      workflowRequire(row.terminal_status === null || WORKFLOW_TERMINAL.has(row.terminal_status), 'Workflow terminal status differs');
      workflowRequire(mode === 'newest' ? row.activity === null :
        ['queued', 'working', 'returning', 'cleanup_required'].includes(row.activity), 'Workflow activity differs');
      workflowRequire(typeof row.can_open === 'boolean', 'Workflow open permission is invalid');
      return Object.freeze({ ...row });
    });
    return Object.freeze({ mode, available: payload.available, workflows: Object.freeze(workflows),
      nextCursor: payload.next_cursor, hasMore: payload.has_more, scannedCount: payload.scanned_count,
      failedCount: payload.failed_count, incomplete: payload.incomplete });
  }

  async listWorkflows(capsuleId, { cursor = null, signal = null, limit = 16 } = {}) {
    validateExternalIdentifier(capsuleId, "capsule_id");
    workflowCursor(cursor);
    workflowInteger(limit, 1, 32);
    const parameters = { action: "workflows", capsule_id: capsuleId, limit: String(limit) };
    if (cursor !== null) parameters.cursor = cursor;
    const payload = requireObject(workflowJson(await this._applicationClient.invoke(queryPath(parameters), {
      method: "GET", signal
    })), "workflow directory");
    workflowRequire(payload.capsule_id === capsuleId && Array.isArray(payload.workflows) && payload.workflows.length <= limit, "Workflow directory crossed identity or item bounds");
    // The owner listing refills across at most four bounded backend pages.
    workflowInteger(payload.scanned_count, 0, 4 * limit);
    workflowInteger(payload.failed_count, 0, 4 * limit);
    workflowRequire(payload.scanned_count >= payload.workflows.length + payload.failed_count, "Workflow directory counts are inconsistent");
    workflowRequire(typeof payload.has_more === "boolean" && typeof payload.incomplete === "boolean", "Workflow directory flags are invalid");
    workflowRequire(payload.incomplete === (payload.failed_count > 0), "Workflow directory partial flag is inconsistent");
    const nextCursor = workflowCursor(payload.next_cursor);
    workflowRequire(nextCursor === null || nextCursor !== cursor, "Workflow cursor did not advance");
    workflowRequire(!payload.has_more || (nextCursor !== null && nextCursor.length > 0), "Workflow pagination is inconsistent");
    const seen = new Set();
    const workflows = payload.workflows.map((row) => {
      requireObject(row, "workflow directory row");
      const id = workflowIdentifier(row.workflow_id);
      workflowRequire(!seen.has(id) && row.owner_capsule_id === capsuleId, "Workflow directory repeats or crosses identity");
      seen.add(id);
      workflowRequire(["ready", "accepted", "blocked", "cancelled"].includes(row.status), "Workflow directory status is unsupported");
      workflowRequire(WORKFLOW_CONTROLS.has(row.desired_control) && typeof row.has_run_request === "boolean", "Workflow directory control or run flag is invalid");
      return row;
    });
    return Object.freeze({ workflows: Object.freeze(workflows), nextCursor, hasMore: payload.has_more,
      scannedCount: payload.scanned_count, incomplete: payload.incomplete, failedCount: payload.failed_count });
  }

  async readWorkflow(capsuleId, workflowId, { signal = null, poll = false } = {}) {  // poll1: a timer's read.
    validateExternalIdentifier(capsuleId, "capsule_id");
    workflowIdentifier(workflowId);
    const payload = workflowJson(await this._applicationClient.invoke(
      queryPath({ action: "workflow", workflow_id: workflowId }), { method: "GET", signal, poll: poll === true }
    ));
    return workflowProjection(payload, capsuleId, workflowId);
  }

  async readCampaign(capsuleId, workflowId, { signal = null, poll = false } = {}) {  // poll1: a timer's read.
    validateExternalIdentifier(capsuleId, 'capsule_id'); workflowIdentifier(workflowId);
    const value = requireObject(workflowJson(await this._applicationClient.invoke(
      queryPath({ action: 'campaign', workflow_id: workflowId }), { method: 'GET', signal, poll: poll === true }
    )), 'campaign');
    workflowRequire(value.schema_version === 1 && value.owner_capsule_id === capsuleId,
      'Campaign crossed owner identity');
    workflowIdentifier(value.campaign_id); workflowIdentifier(value.current_workflow_id);
    workflowInteger(value.version, 1, 16); workflowInteger(value.max_versions, value.version, 16);
    workflowRequire(Array.isArray(value.versions) && value.versions.length === value.version
      && value.versions.some(row => row.workflow_id === workflowId)
      && Array.isArray(value.workloads) && value.workloads.length <= 64
      && Array.isArray(value.suggestions) && value.suggestions.length <= 64,
      'Campaign plan bounds or workflow identity differ');
    workflowPolicy(value.policy);
    for (const row of value.suggestions) workflowRequire(/^[a-f0-9]{64}$/.test(row?.suggestion_id)
      && typeof row.title === 'string' && typeof row.reason === 'string', 'Campaign suggestion is invalid');
    return value;
  }

  async readWorkflowDraft(capsuleId, workflowId, { signal = null } = {}) {
    validateExternalIdentifier(capsuleId, 'capsule_id'); workflowIdentifier(workflowId);
    const value = requireObject(workflowJson(await this._applicationClient.invoke(
      queryPath({ action: 'workflow_draft', workflow_id: workflowId }), { method: 'GET', signal }
    )), 'workflow draft');
    workflowRequire(value.schema_version === 1 && value.workflow_id === workflowId && value.owner_capsule_id === capsuleId,
      'Workflow draft crossed identity');
    workflowInteger(value.revision, 1, 256);
    workflowRequire(typeof value.can_revise === 'boolean' && Array.isArray(value.workloads)
      && value.workloads.length >= 2 && value.workloads.length <= 64 && Array.isArray(value.suggestions)
      && value.suggestions.length <= 64, 'Workflow draft bounds are invalid');
    for (const row of value.workloads) {
      workflowRequire(['worker', 'reviewer'].includes(row?.role) && typeof row.prompt === 'string'
        && Array.isArray(row.depends_on), 'Workflow draft assignment is invalid');
      for (const key of ['workload_id', 'capsule_id', 'routing_phase']) validateExternalIdentifier(row[key], key);
      workflowInteger(row.max_output_tokens, 1, 262144);
    }
    workflowPolicy(value.policy);
    for (const row of value.suggestions) workflowRequire(/^[a-f0-9]{64}$/.test(row?.suggestion_id)
      && typeof row.title === 'string' && typeof row.reason === 'string', 'Workflow suggestion is invalid');
    return value;
  }

  async readWorkflowBuilds(capsuleId, workflowId, { signal = null, poll = false } = {}) {  // poll1: a timer's read.
    validateExternalIdentifier(capsuleId, "capsule_id");
    workflowIdentifier(workflowId);
    const payload = requireObject(workflowJson(await this._applicationClient.invoke(
      queryPath({ action: "workflow_builds", workflow_id: workflowId }), { method: "GET", signal,
        poll: poll === true }
    )), "workflow build permission");
    workflowRequire(payload.workflow_id === workflowId, "Build permission crossed workflow identity");
    const value = requireObject(payload.build_authorization, "build_authorization");
    workflowRequire(["available", "unavailable", "granted", "expired"].includes(value.state), "Invalid build permission state");
    workflowInteger(value.reserved_candidates, 0, 8);
    if (["granted", "expired"].includes(value.state)) {
      workflowInteger(value.max_candidates, 0, 8);
      workflowRequire(value.reserved_candidates <= value.max_candidates, "Build reservations exceed permission");
    } else {
      workflowRequire(value.max_candidates === null && value.reserved_candidates === 0, "Unissued build permission has reservations");
    }
    const normalized = { ...value };
    for (const key of ["review_candidate_ids", "qualify_candidate_ids"]) {
      if (!Object.hasOwn(value, key)) continue;
      workflowRequire(["granted", "expired"].includes(value.state), "Unissued permission has saved candidates");
      normalized[key] = Object.freeze(validateReviewCandidateIds(value[key]));
    }
    return Object.freeze(normalized);
  }

  async readExecution(capsuleId, operationId, { signal = null } = {}) {
    validateExternalIdentifier(capsuleId, "capsule_id");
    validateExternalIdentifier(operationId, "operation_id");
    const payload = workflowJson(await this._applicationClient.invoke(
      queryPath({ action: "operation", operation_id: operationId }), { method: "GET", signal }
    ));
    return executionProjection(payload, capsuleId, operationId);
  }

  async readExecutionOutput(operationId, workloadId, artifact, { offset = 0, signal = null } = {}) {
    validateExternalIdentifier(operationId, "operation_id");
    validateExternalIdentifier(workloadId, "workload_id");
    executionArtifact(artifact);
    workflowInteger(offset, 0, 2147483647);
    const limit = 8000;
    const payload = workflowJson(await this._applicationClient.invoke(queryPath({
      action: "output", operation_id: operationId, workload_id: workloadId, offset: String(offset), limit: String(limit)
    }), { method: "GET", signal }));
    return executionPage(payload, operationId, workloadId, artifact, offset, limit);
  }

  async readExecutionEvidence(operationId, workloadId, receipt, { signal = null } = {}) {
    validateExternalIdentifier(operationId, "operation_id");
    validateExternalIdentifier(workloadId, "workload_id");
    const expected = executionArtifact(receipt.nested_return?.evidence);
    workflowRequire(expected.size_bytes > 0 && expected.size_bytes <= 128 * 1024,
      "Child evidence exceeds its bound");
    const payload = workflowJson(await this._applicationClient.invoke(queryPath({
      action: "output_evidence", operation_id: operationId, workload_id: workloadId
    }), { method: "GET", signal }));
    workflowRequire(payload.schema_version === 1 && payload.scope === "parent_published_output" &&
      payload.operation_id === operationId && payload.workload_id === workloadId,
      "Child evidence crossed output identity");
    executionArtifact(payload.artifact);
    workflowRequire(payload.artifact.sha256 === expected.sha256 && payload.artifact.size_bytes === expected.size_bytes,
      "Child evidence artifact changed");
    const evidence = requireObject(payload.evidence, "child evidence");
    workflowRequire(evidence.schema_version === 1 && evidence.instruction_authority === false &&
      new TextEncoder().encode(JSON.stringify(evidence)).byteLength <= 128 * 1024,
      "Child evidence schema or size is invalid");
    const binding = requireObject(evidence.binding, "evidence binding");
    for (const key of ["operation_id", "workload_id", "capsule_id", "role", "routing_phase", "attempt"]) {
      workflowRequire(binding[key] === receipt[key], "Child evidence crossed receipt binding");
    }
    const nested = requireObject(binding.nested_return, "nested return binding");
    validateExternalIdentifier(nested.continuation_operation_id, "return operation ID");
    workflowRequire(binding.operation_id === operationId && binding.workload_id === workloadId &&
      binding.output_sha256 === receipt.artifact.sha256 &&
      /^[0-9a-f]{64}$/.test(nested.suspension_evidence_sha256) &&
      nested.suspension_evidence_sha256 === receipt.nested_return.suspension_evidence_sha256 &&
      nested.continuation_operation_id === receipt.nested_return.continuation_operation_id,
      "Child evidence return binding is invalid");
    for (const key of ["child_completion", "continuation_completed"]) {
      executionEventReference(nested[key], receipt.nested_return[key]);
    }
    executionEventReference(requireObject(evidence.continuation, "continuation").completed, nested.continuation_completed);
    const child = requireObject(evidence.child_workflow, "child workflow evidence");
    validateExternalIdentifier(child.workflow_id, "child workflow ID");
    validateExternalIdentifier(child.owner_capsule_id, "child owner");
    workflowRequire(Array.isArray(child.original_workloads) && child.original_workloads.length <= 64,
      "Child task bound exceeded");
    for (const task of child.original_workloads) {
      validateExternalIdentifier(task.workload_id, "child workload ID");
      validateExternalIdentifier(task.capsule_id, "child task owner");
      workflowRequire(["worker", "reviewer"].includes(task.role), "Child role is invalid");
    }
    workflowText(requireObject(requireObject(child.completion, "child completion").completion, "child result").status, 64);
    executionEventReference(child.completion.source, nested.child_completion);
    requireObject(child.outputs, "child outputs");
    workflowRequire(Object.keys(child.outputs).length <= 64, "Child output bound exceeded");
    for (const [id, output] of Object.entries(child.outputs)) {
      workflowRequire(output.workload_id === id && ["worker", "reviewer"].includes(output.role),
        "Child output identity is invalid");
      executionArtifact(output.artifact);
      if (output.review != null) workflowRequire(["approved", "rejected"].includes(output.review.verdict),
        "Child review verdict is invalid");
    }
    for (const key of ["first_segment", "continuation"]) {
      const tools = requireObject(requireObject(evidence[key], key).tools, "child tool evidence");
      workflowRequire(Array.isArray(tools.calls) && tools.calls.length <= 64, "Child tool bound exceeded");
      for (const call of tools.calls) {
        workflowText(call.tool_id, 256); workflowText(call.status, 64);
        if (call.error_code !== null) workflowText(call.error_code, 256);
      }
    }
    workflowText(evidence.coverage, 2048);
    return payload;
  }

  async listOperations(capsuleId, { cursor = null, signal = null } = {}) {
    validateExternalIdentifier(capsuleId, "capsule_id");
    if (cursor !== null) validateExternalIdentifier(cursor, "cursor");
    const parameters = { action: "operations", capsule_id: capsuleId, limit: "64" };
    if (cursor !== null) parameters.cursor = cursor;
    const payload = requireObject(await this._applicationClient.invoke(queryPath(parameters), {
      method: "GET", signal
    }), "operation directory");
    if (payload.capsule_id !== capsuleId || !Array.isArray(payload.operations) || payload.operations.length > 64) {
      throw new OrchestratorClientError("Operation directory crossed identity or item bounds");
    }
    if (!Number.isInteger(payload.scanned_count) || payload.scanned_count < payload.operations.length || payload.scanned_count > 64) {
      throw new OrchestratorClientError("Operation directory scan count is invalid");
    }
    const seen = new Set();
    const operations = payload.operations.map((row) => {
      requireObject(row, "operation");
      const operationId = validateExternalIdentifier(row.operation_id, "operation_id");
      if (seen.has(operationId)) throw new OrchestratorClientError("Operation directory repeats an identity");
      seen.add(operationId);
      if (!["active", "paused", "completed", "failed", "cancelled"].includes(row.status)) {
        throw new OrchestratorClientError("Operation status is invalid");
      }
      if (!Number.isInteger(row.created_at_ns) || row.created_at_ns < 1) throw new OrchestratorClientError("Operation timestamp is invalid");
      const workloadCount = requireSafeNonnegativeInteger(row.workload_count, "workload_count");
      if (workloadCount > 64) throw new OrchestratorClientError("Operation workload count exceeds its bound");
      return Object.freeze({ ...row });
    });
    const nextCursor = payload.next_cursor === null ? null : validateExternalIdentifier(payload.next_cursor, "next_cursor");
    if (nextCursor !== null && nextCursor === cursor) throw new OrchestratorClientError("Operation cursor did not advance");
    return Object.freeze({ operations: Object.freeze(operations), nextCursor });
  }
}

// Source271: a New chat on a long history reads every message event once; on a cold disk that took 51 s, past the
// client's 30 s default, while the server finished correctly. The button waits this long, and on a timeout asks again
// with the same command_id, which the server replays instead of building twice.
export const NEW_CHAT_TIMEOUT_MS = 10 * 60 * 1000;
export const NEW_CHAT_ATTEMPTS = 3;

export async function startNewChat(invoke, body, { timeoutMs = NEW_CHAT_TIMEOUT_MS, attempts = NEW_CHAT_ATTEMPTS } = {}) {
  if (typeof invoke !== "function") throw new TypeError("startNewChat needs an invoke function");
  if (body?.action !== "context_checkpoint" || body.retain_recent !== false || typeof body.command_id !== "string") {
    throw new TypeError("startNewChat needs a New chat checkpoint body with a command_id");
  }
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await invoke("/orchestrators/actions", { method: "POST", body, timeoutMs });
    } catch (error) {
      if (error?.code !== "ui.request_timeout" || attempt >= attempts) throw error;
    }
  }
}

export const ORCHESTRATOR_CLIENT_LIMITS = Object.freeze({
  maxExternalIdCharacters: MAX_EXTERNAL_ID_CHARACTERS,
  maxCapsuleProjects: MAX_CAPSULE_PROJECTS
});
