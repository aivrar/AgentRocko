"use strict";
import { validateReviewCandidateIds } from "./isolated-build-options.js";
import { validateWorkflowMessageTrigger, validateWorkflowInbox, validateWorkflowRecovery, validateWorkflowFileScopes } from './orchestrator-client.js';

const ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const MAX_TEXT_BYTES = 16 * 1024;
const MAX_ARRAY = 512;
const CAPSULE_KINDS = new Set(["master_orchestrator", "sub_orchestrator", "worker", "verifier", "reviewer"]);
const CAPSULE_ORIGINS = new Set(["system", "user", "delegated"]);
const CAPSULE_STATES = new Set(["active", "waiting", "paused", "passivated", "completed", "failed", "cancelled", "archived"]);
const ISOLATION_LEVELS = new Set(["logical", "dedicated_process", "sandbox", "remote_node"]);
const GOAL_STATES = new Set(["planned", "active", "blocked", "completed", "cancelled"]);
const MESSAGE_TYPES = new Set(["assignment", "status", "question", "artifact", "evidence", "blocker", "proposal", "completion", "control"]);
const MESSAGE_VISIBILITY = new Set(["private", "resource_metadata", "summary", "read", "collaborative", "delegated_control"]);
const MESSAGE_STATES = new Set(["delivered", "acknowledged", "rejected", "expired", "cancelled"]);
const OPERATION_CONTROLS = new Set(["pause", "resume", "cancel", "steer"]);
const WORKLOAD_ROLES = new Set(["worker", "reviewer"]);
const CHECKPOINT_TRIGGERS = new Set(["manual", "high_watermark", "provider_switch", "passivation", "handoff", "recovery"]);
const ROLE_LINK_PRESETS = new Set(["message", "message_read", "message_read_archive"]);
const GRANTEE_KINDS = new Set(["user", "capsule"]);
const VISIBILITY_SCOPE_KINDS = new Set(["capsule", "project", "operation", "artifact"]);
const VISIBILITY_PERMISSIONS = new Set([
  "discover", "view_resource_metadata", "receive_summary", "read_content",
  "send_messages", "publish_content", "delegate_objective", "adjust_budget",
  "control_lifecycle", "change_authority", "archive_export"
]);
const SELF_BUILD_ACTIONS = new Set([
  "assess", "propose", "prepare", "candidate", "qualify", "review",
  "promotion_readiness", "promotion_handoff"
]);
const SELF_BUILD_ACTION_FIELDS = Object.freeze({
  assess: ["assessment_id", "capability_id", "requirement_ids", "evidence_sha256"],
  propose: ["operation_id", "proposer_capsule_id", "gap_assessment_sha256", "changes"],
  prepare: ["proposal", "expected_request_sha256", "approval_id"],
  candidate: ["candidate_id"],
  qualify: ["candidate_id"],
  review: ["candidate_id", "review_id", "verdict", "evidence_ids"],
  promotion_readiness: ["candidate_id"],
  promotion_handoff: ["candidate_id", "checkpoint_id"]
});
const SKILL_LIFECYCLE_ACTIONS = new Set(["admit_failure_case", "evaluate_skill_candidate", "qualify_skill_candidate",
  "begin_skill_canary", "record_skill_canary_result", "activate_skill", "publish_active_skill"]);
const FAILURE_CURRICULUM_SPLITS = new Set(["development", "held_out"]);
const SKILL_RUN_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const SKILL_LOWER_ID = /^[a-z0-9][a-z0-9._-]{0,127}$/;
const SKILL_TOOL = /^[A-Za-z0-9_.-]{1,128}$/;
const SKILL_ROUTE_PREFIX = "model-route:";
const SKILL_RESERVED_REVIEWERS = new Set(["rocko", "user"]);
// Optional independent-review fields: sent only when filled in, never as null.
const SKILL_OPTIONAL_FIELDS = new Set(["reviewer_capsule_id", "review_operation_id", "review_workload_id"]);
const ORCHESTRATOR_ACTION_FIELDS = Object.freeze({
  archive_skill_candidate: ["capsule_id", "package_id", "expected_package_sha256"],
  delete_skill_candidate: ["capsule_id", "package_id", "expected_package_sha256"],
  propose_skill_candidate: ["capsule_id", "package_id", "expected_package_sha256"],
  admit_failure_case: ["capsule_id", "workflow_id", "expected_revision", "split"],
  evaluate_skill_candidate: ["capsule_id", "artifact_id", "model_route_ref", "run_id", "reviewer_capsule_id"],
  qualify_skill_candidate: ["capsule_id", "artifact_id", "run_id", "failure_case_ids", "review_operation_id", "review_workload_id"],
  begin_skill_canary: ["capsule_id", "artifact_id", "assignment_ids"],
  record_skill_canary_result: ["capsule_id", "artifact_id", "assignment_id", "passed", "evidence_sha256"],
  activate_skill: ["capsule_id", "artifact_id"],
  publish_active_skill: ["capsule_id", "package_id", "artifact_id", "allowed_roles", "required_authorities", "approved_tools", "review_operation_id", "review_workload_id"],
  capture_skill_candidate: ["capsule_id", "workflow_id", "expected_revision", "workload_id", "expected_output_sha256", "name", "description", "procedure"],
  profiles_save: ["profiles", "default_profile_id", "expected_revision", "command_id"],
  transition: ["capsule_id", "status", "checkpoint_id", "command_id"],
  retire_capsules: ["capsule_ids", "command_id"],
  create: ["capsule_id", "parent_capsule_id", "capsule_kind", "origin", "name", "objective", "isolation_level", "project_ids", "capability_ids", "can_create_children", "max_descendant_depth", "command_id"],
  create_team: ["team_id", "name", "coordinator_capsule_id", "member_capsule_ids", "project_ids", "command_id"],
  update_team: ["team_id", "name", "coordinator_capsule_id", "member_capsule_ids", "project_ids", "command_id"],
  create_goal: ["goal_id", "owner_capsule_id", "parent_goal_id", "objective", "acceptance_check_ids", "deadline_at_ns", "command_id"],
  update_goal: ["goal_id", "objective", "acceptance_check_ids", "deadline_at_ns", "command_id"],
  goal_transition: ["goal_id", "state", "command_id"],
  create_schedule: ["schedule_id", "owner_capsule_id", "goal_id", "schedule_kind", "interval_ns", "next_due_at_ns", "enabled", "command_id"],
  update_schedule: ["schedule_id", "interval_ns", "next_due_at_ns", "enabled", "command_id"],
  message: ["message_id", "sender_capsule_id", "recipient_capsule_id", "message_type", "visibility", "payload", "deadline_at_ns", "command_id"],
  message_transition: ["owner_capsule_id", "message_id", "state", "command_id"],
  context_checkpoint: ["capsule_id", "checkpoint_id", "trigger", "summary", "max_projected_bytes", "observed_at_ns", "command_id"],
  routing_rebind: ["capsule_id", "expected_previous_policy_sha256", "observed_at_ns", "command_id"],
  grant: ["grant_id", "subject_capsule_id", "grantee_kind", "grantee_id", "scope_kind", "scope_id", "permissions", "expires_at_ns", "command_id"],
  connect_roles: ["capsule_a", "capsule_b", "preset", "command_id"],
  disconnect_roles: ["capsule_a", "capsule_b", "command_id"],
  revoke: ["grant_id", "command_id"],
  reconcile: ["reason"],
  create_operation: ["operation_id", "owner_capsule_id", "workloads", "attached_client_ids", "command_id"],
  run_operation: ["operation_id", "run_id", "max_workers"],
  create_workflow: ["workflow_id", "owner_capsule_id", "workloads", "policy", "command_id"],
  run_workflow: ["workflow_id", "run_id"],
  control_workflow: ["workflow_id", "control", "command_id"],
  recover_workflow: ["workflow_id"],
  authorize_workflow_builds: ["workflow_id", "isolated_builds"],
  control_operation: ["operation_id", "control", "command_id", "steering_id", "instruction"],
  dispatch_schedules: ["observed_at_ns", "max_dispatches"]
});

export class GovernanceClientError extends Error {
  constructor(message, code = "governance.client_invalid_response") {
    super(message);
    this.name = "GovernanceClientError";
    this.code = code;
  }
}

function object(value, field) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new GovernanceClientError(`${field} must be an object`);
  }
  return value;
}

function text(value, field, { empty = false, maximum = MAX_TEXT_BYTES } = {}) {
  if (typeof value !== "string" || (!empty && value.length === 0) || new TextEncoder().encode(value).byteLength > maximum) {
    throw new TypeError(`${field} must be bounded${empty ? "" : " nonempty"} text`);
  }
  return value;
}

function identifier(value, field) {
  if (typeof value !== "string" || !ID.test(value)) throw new TypeError(`${field} must be a bounded opaque identifier`);
  return value;
}

function optionalIdentifier(value, field) {
  return value === null ? null : identifier(value, field);
}

function integer(value, field, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) {
  if (!Number.isSafeInteger(value) || value < minimum || value > maximum) throw new TypeError(`${field} is outside its integer bound`);
  return value;
}

function wireInteger(value, field, minimum = 0n, maximum = 9_223_372_036_854_775_807n) {
  let selected;
  if (typeof value === "string" && value.length <= 19 && /^\d+$/.test(value)) selected = BigInt(value);
  else if (Number.isSafeInteger(value)) selected = BigInt(value);
  else throw new TypeError(`${field} must be an exact decimal integer`);
  if (selected < minimum || selected > maximum) throw new TypeError(`${field} is outside its integer bound`);
  return value;
}

function bool(value, field) {
  if (typeof value !== "boolean") throw new TypeError(`${field} must be boolean`);
  return value;
}

function array(value, field, { maximum = MAX_ARRAY, item = (selected) => selected } = {}) {
  if (!Array.isArray(value) || value.length > maximum) throw new TypeError(`${field} must be a bounded array`);
  return value.map((selected, index) => item(selected, `${field}[${index}]`));
}

function exactPayload(value, fields, field) {
  const selected = object(value, field);
  const expected = [...fields].sort();
  const actual = Object.keys(selected).sort();
  if (actual.length !== expected.length || actual.some((name, index) => name !== expected[index])) {
    throw new TypeError(`${field} fields differ from the exact contract`);
  }
  return selected;
}

function finiteJson(value, field, maximumBytes = 4 * 1024 * 1024) {
  let encoded;
  try { encoded = JSON.stringify(value); } catch (_error) { throw new TypeError(`${field} must be finite JSON`); }
  if (encoded === undefined || new TextEncoder().encode(encoded).byteLength > maximumBytes) throw new TypeError(`${field} exceeds its JSON bound`);
  return value;
}

function signal(value) {
  if (value === null) return null;
  if (!value || typeof value.aborted !== "boolean" || typeof value.addEventListener !== "function") throw new TypeError("signal must be an AbortSignal or null");
  return value;
}

function validateIdentifierArray(value, field, maximum = MAX_ARRAY) {
  const selected = array(value, field, { maximum, item: identifier });
  if (new Set(selected).size !== selected.length) throw new TypeError(`${field} must not contain duplicates`);
  return selected;
}

function validateOperationWorkloads(value) {
  const rows = array(value, "workloads", { maximum: 64, item: object });
  if (rows.length < 2) throw new TypeError("workloads must contain a worker and an independent reviewer");
  const expected = ["workload_id", "capsule_id", "role", "routing_phase", "prompt", "depends_on", "max_output_tokens"];
  const identities = new Set();
  for (const [index, row] of rows.entries()) {
    exactPayload(row, [...expected, ...["reasoning_effort", "test_command"].filter(key => Object.hasOwn(row, key))], `workloads[${index}]`);
    if (Object.hasOwn(row, "reasoning_effort") && !["none", "low", "medium", "high"].includes(row.reasoning_effort)) throw new TypeError("Invalid reasoning_effort");
    if (Object.hasOwn(row, "test_command")) {
      const command = object(row.test_command, 'test_command');
      exactPayload(command, ['runtime', 'arguments', 'timeout_seconds'], 'test_command');
      if (row.role !== 'worker' || row.routing_phase !== 'operation.workspace-edit.worker' ||
          !['python', 'bash'].includes(command.runtime) || Object.hasOwn(row, 'reasoning_effort')) throw new TypeError('Host tests need the workspace worker phase and no model thinking option');
      const args = array(command.arguments, 'arguments', {maximum:32});
      if (!args.length || args.some(arg => typeof arg !== 'string' || arg.includes('\0') || new TextEncoder().encode(arg).length > 4096) ||
          args.reduce((sum,arg) => sum + new TextEncoder().encode(arg).length, 0) > 16384) throw new TypeError('Invalid exact Python or Bash arguments');
      integer(command.timeout_seconds, 'timeout_seconds', 1, 1800);
    }
    identifier(row.workload_id, `workloads[${index}].workload_id`);
    identifier(row.capsule_id, `workloads[${index}].capsule_id`);
    if (!WORKLOAD_ROLES.has(row.role)) throw new TypeError(`workloads[${index}].role is unsupported`);
    identifier(row.routing_phase, `workloads[${index}].routing_phase`);
    if (!row.routing_phase.endsWith(row.role === "worker" ? ".worker" : ".reviewer")) {
      throw new TypeError(`workloads[${index}].routing_phase differs from its role`);
    }
    text(row.prompt, `workloads[${index}].prompt`, { maximum: 256 * 1024 });
    validateIdentifierArray(row.depends_on, `workloads[${index}].depends_on`, 64);
    integer(row.max_output_tokens, `workloads[${index}].max_output_tokens`, 1, 48 * 1024);
    if (identities.has(row.workload_id)) throw new TypeError("workload IDs must be unique");
    identities.add(row.workload_id);
  }
  const workerIds = new Set(rows.filter((row) => row.role === "worker").map((row) => row.workload_id));
  const reviewers = rows.filter((row) => row.role === "reviewer");
  if (!workerIds.size || !reviewers.length) throw new TypeError("workloads require worker and reviewer roles");
  for (const [index, row] of rows.entries()) {
    if (row.depends_on.some((dependency) => !identities.has(dependency) || dependency === row.workload_id)) {
      throw new TypeError(`workloads[${index}].depends_on is invalid`);
    }
    if (row.role === "reviewer" && (!row.depends_on.length || row.depends_on.some((dependency) => !workerIds.has(dependency)))) {
      throw new TypeError(`workloads[${index}] must review worker workloads directly`);
    }
  }
  const reviewed = new Set(reviewers.flatMap((row) => row.depends_on));
  if ([...workerIds].some((workloadId) => !reviewed.has(workloadId))) throw new TypeError("every worker needs independent reviewer coverage");
  return rows;
}

function validateOrchestratorAction(payload) {
  const source = object(payload, "orchestrator action");
  const action = text(source.action, "action", { maximum: 32 });
  const listed = ORCHESTRATOR_ACTION_FIELDS[action];
  if (!listed) throw new TypeError("orchestrator action is not exposed by this client");
  const fields = SKILL_LIFECYCLE_ACTIONS.has(action) ? listed.filter((name) => !SKILL_OPTIONAL_FIELDS.has(name) || Object.hasOwn(source, name)) : listed;
  const hasModelRoute = Object.prototype.hasOwnProperty.call(source, "model_route_ref");
  exactPayload(source, ["action", ...fields, ...(action === "create" && hasModelRoute ? ["model_route_ref"] : []),
    ...(action === 'create' && Object.hasOwn(source, 'share_with_creator') ? ['share_with_creator'] : []),
    ...(action === 'create' && Object.hasOwn(source, 'conversation') ? ['conversation'] : []),
    ...(action === 'run_workflow' && Object.hasOwn(source, 'not_before_at_ms') ? ['not_before_at_ms'] : []),
    ...(action === 'run_workflow' && Object.hasOwn(source, 'wait_for_message') ? ['wait_for_message'] : []),
    ...(action === "create_workflow" && Object.prototype.hasOwnProperty.call(source, "notify_owner") ? ["notify_owner"] : []),
    ...(action === "retire_capsules" && Object.hasOwn(source, "include_descendants") ? ["include_descendants"] : []),
    ...(action === "create_workflow" && Object.hasOwn(source, "repeat") ? ["repeat"] : []),
    ...(action === "create_workflow" && Object.hasOwn(source, "revision_source") ? ["revision_source"] : []),
    ...(action === 'create_workflow' && Object.hasOwn(source, 'campaign') ? ['campaign'] : []),
    ...(action === 'control_workflow' && source.control === 'finish_campaign' ? ['expected_version', 'decisions', 'rationale'] : [])], "orchestrator action");
  if (action === "retire_capsules") {
    // Wave 17: archive 1..128 exact agents (and, unless include_descendants is false, their idle children).
    const ids = source.capsule_ids;
    if (!Array.isArray(ids) || ids.length < 1 || ids.length > 128) throw new TypeError("capsule_ids must list 1 to 128 agents");
    for (let index = 0; index < ids.length; index++) {
      if (!Object.hasOwn(ids, index)) throw new TypeError("capsule_ids must not have missing entries");
      identifier(ids[index], `capsule_ids[${index}]`);
    }
    if (new Set(ids).size !== ids.length) throw new TypeError("capsule_ids must not repeat an agent");
    if (Object.hasOwn(source, "include_descendants")) bool(source.include_descendants, "include_descendants");
    identifier(source.command_id, "command_id");
    return source;
  }
  if (['archive_skill_candidate', 'delete_skill_candidate', 'propose_skill_candidate'].includes(action)) {
    identifier(source.capsule_id, 'Candidate owner'); identifier(source.package_id, 'Package ID');
    if (!/^[0-9a-f]{64}$/.test(source.expected_package_sha256)) throw new TypeError('Use the exact candidate hash.');
    return source;
  }
  if (SKILL_LIFECYCLE_ACTIONS.has(action)) {
    // Person-only skill lifecycle requests: the same patterns and bounds the backend validators apply.
    identifier(source.capsule_id, 'Skill owner');
    const run = (value, field) => { if (typeof value !== 'string' || !SKILL_RUN_ID.test(value)) throw new TypeError(`${field} must be a bounded run identifier`); };
    const unique = (value, field, minimum, maximum, pattern) => {
      if (!Array.isArray(value) || value.length < minimum || value.length > maximum) throw new TypeError(`${field} must be an array of ${minimum} to ${maximum} identifiers`);
      // some() skips holes, so a sparse array would pass and be sent with null entries: require every index.
      for (let index = 0; index < value.length; index++) if (!Object.hasOwn(value, index)) throw new TypeError(`${field} must not have missing entries`);
      if (value.some((item) => typeof item !== 'string' || !pattern.test(item))) throw new TypeError(`${field} contains an invalid identifier`);
      if (new Set(value).size !== value.length) throw new TypeError(`${field} must not repeat an identifier`);
    };
    if (action === 'admit_failure_case') {
      identifier(source.workflow_id, 'Workflow ID'); integer(source.expected_revision, 'expected_revision', 1, Number.MAX_SAFE_INTEGER);
      if (!FAILURE_CURRICULUM_SPLITS.has(source.split)) throw new TypeError('split must be development or held_out');
      return source;
    }
    identifier(source.artifact_id, 'Artifact ID');
    if (Object.hasOwn(source, 'reviewer_capsule_id') && (typeof source.reviewer_capsule_id !== 'string' || !SKILL_LOWER_ID.test(source.reviewer_capsule_id))) throw new TypeError('reviewer_capsule_id must be a bounded lowercase identifier');
    if (Object.hasOwn(source, 'reviewer_capsule_id') && SKILL_RESERVED_REVIEWERS.has(source.reviewer_capsule_id)) throw new TypeError('reviewer_capsule_id must name an independent reviewer agent, not ' + source.reviewer_capsule_id);
    if (Object.hasOwn(source, 'review_operation_id') !== Object.hasOwn(source, 'review_workload_id')) throw new TypeError('review_operation_id and review_workload_id go together');
    if (Object.hasOwn(source, 'review_operation_id')) { identifier(source.review_operation_id, 'Review operation ID'); identifier(source.review_workload_id, 'Review task ID'); }
    if (action === 'evaluate_skill_candidate') {
      const route = source.model_route_ref;
      if (typeof route !== 'string' || !ID.test(route) || !route.startsWith(SKILL_ROUTE_PREFIX) || !ID.test(route.slice(SKILL_ROUTE_PREFIX.length))) throw new TypeError('model_route_ref must be an exact configured route reference');
      run(source.run_id, 'run_id');
    } else if (action === 'qualify_skill_candidate') {
      run(source.run_id, 'run_id'); unique(source.failure_case_ids, 'failure_case_ids', 1, 32, ID);
    } else if (action === 'begin_skill_canary') {
      unique(source.assignment_ids, 'assignment_ids', 3, 256, ID);
    } else if (action === 'record_skill_canary_result') {
      identifier(source.assignment_id, 'Assignment ID'); bool(source.passed, 'passed');
      if (typeof source.evidence_sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(source.evidence_sha256)) throw new TypeError('evidence_sha256 must be 64 lowercase hexadecimal characters');
    } else if (action === 'publish_active_skill') {
      if (typeof source.package_id !== 'string' || !SKILL_LOWER_ID.test(source.package_id)) throw new TypeError('package_id must be a bounded lowercase identifier');
      unique(source.allowed_roles, 'allowed_roles', 1, 16, SKILL_LOWER_ID);
      unique(source.required_authorities, 'required_authorities', 1, 16, SKILL_LOWER_ID);
      unique(source.approved_tools, 'approved_tools', 0, 16, SKILL_TOOL);
    }
    return source;
  }
  if (action === 'capture_skill_candidate') {
    identifier(source.capsule_id, 'Workflow owner'); identifier(source.workflow_id, 'Workflow ID'); identifier(source.workload_id, 'Saved task');
    integer(source.expected_revision, 'Source revision', 1, Number.MAX_SAFE_INTEGER);
    if (!/^[0-9a-f]{64}$/.test(source.expected_output_sha256) || !/^[a-z0-9]+(-[a-z0-9]+)*$/.test(source.name) || source.name.length > 64) throw new TypeError('Use an exact output hash and a lowercase skill name.');
    text(source.description, 'Description', { maximum: 512 }); text(source.procedure, 'Proposed steps', { maximum: 4096 });
    return source;
  }
  if (action === "create" && hasModelRoute && source.model_route_ref !== null &&
      (typeof source.model_route_ref !== "string" || ID.exec(source.model_route_ref)?.[0] !== source.model_route_ref)) {
    throw new TypeError("model_route_ref must be null or an exact configured route reference");
  }
  const ids = ["capsule_id", "parent_capsule_id", "parent_goal_id", "team_id", "coordinator_capsule_id", "goal_id", "owner_capsule_id", "schedule_id", "message_id", "sender_capsule_id", "recipient_capsule_id", "checkpoint_id", "grant_id", "subject_capsule_id", "grantee_id", "scope_id", "command_id", "operation_id", "run_id", "steering_id"];
  for (const name of ids) if (name in source) {
    if (["checkpoint_id", "parent_goal_id", "steering_id"].includes(name)) optionalIdentifier(source[name], name);
    else identifier(source[name], name);
  }
  for (const name of ["project_ids", "capability_ids", "member_capsule_ids", "acceptance_check_ids", "permissions", "attached_client_ids"]) {
    if (name in source) validateIdentifierArray(source[name], name);
  }
  for (const name of ["name", "objective", "summary", "reason", "message_type", "visibility", "scope_kind", "grantee_kind", "trigger", "isolation_level", "capsule_kind", "origin", "status", "state", "schedule_kind", "control"]) {
    if (name in source) text(source[name], name);
  }
  if ("instruction" in source && source.instruction !== null) text(source.instruction, "instruction", { maximum: 16 * 1024 });
  for (const name of ["deadline_at_ns", "interval_ns", "expires_at_ns"]) if (name in source && source[name] !== null) wireInteger(source[name], name, 1n);
  for (const name of ["next_due_at_ns", "observed_at_ns"]) if (name in source) wireInteger(source[name], name, 1n);
  if ("max_descendant_depth" in source) integer(source.max_descendant_depth, "max_descendant_depth", 0, 31);
  if ("max_projected_bytes" in source) integer(source.max_projected_bytes, "max_projected_bytes", 1024, 256 * 1024);
  if ("max_workers" in source) integer(source.max_workers, "max_workers", 1, 16);
  if ("max_dispatches" in source) integer(source.max_dispatches, "max_dispatches", 1, 32);
  if ("enabled" in source) bool(source.enabled, "enabled");
  if ('share_with_creator' in source) bool(source.share_with_creator, 'share_with_creator');
  if ('conversation' in source) {
    const options = object(source.conversation, 'conversation');
    const allowed = ['mode', 'source_capsule_id', 'through_sequence', 'checkpoint_id', 'max_context_bytes', 'experiment_id', 'project_task'];
    if (Object.keys(options).some((key) => !allowed.includes(key)) ||
        !['fresh', 'sterile', 'fork_conversation', 'resume_summary', 'fork_experiment', 'new_project'].includes(options.mode)) throw new TypeError('Invalid conversation options');
    if (source.capsule_kind !== 'sub_orchestrator') throw new TypeError('Conversation options require a sub-orchestrator');
    if (options.mode === 'new_project') {
      exactPayload(options, ['mode', 'project_task'], 'new project');
      const project = object(options.project_task, 'project_task');
      exactPayload(project, ['editable_paths', 'commands', 'max_writes', 'max_runs'], 'project_task');
      finiteJson(project, 'project_task', 32 * 1024);
      integer(project.max_writes, 'max_writes', 1, 32);
      integer(project.max_runs, 'max_runs', 0, 32);
      if (!Array.isArray(project.editable_paths) || !project.editable_paths.length || project.editable_paths.length > 32 ||
          !Array.isArray(project.commands) || project.commands.length > 8) throw new TypeError('New project paths or commands exceed their limits');
    } else if ('project_task' in options) throw new TypeError('Only new projects accept project_task');
    const copies = ['fork_conversation', 'resume_summary', 'fork_experiment'].includes(options.mode);
    if (copies) {
      identifier(options.source_capsule_id, 'Source conversation');
      if (options.source_capsule_id === source.capsule_id) throw new TypeError('Choose a different source conversation');
    } else if (['source_capsule_id', 'through_sequence', 'checkpoint_id'].some((key) => key in options)) throw new TypeError('Fresh conversations cannot inherit history');
    if ('through_sequence' in options) integer(options.through_sequence, 'History point', 1, Number.MAX_SAFE_INTEGER);
    if ('checkpoint_id' in options) {
      if (options.mode !== 'resume_summary') throw new TypeError('Only summary resume accepts a checkpoint');
      identifier(options.checkpoint_id, 'Checkpoint');
    }
    if ('max_context_bytes' in options) integer(options.max_context_bytes, 'Copy budget', 1024, 16384);
    if (options.mode === 'fork_experiment') identifier(options.experiment_id, 'Restored workspace');
    else if ('experiment_id' in options) throw new TypeError('Only experiment forks accept a workspace');
  }
  if ('not_before_at_ms' in source) integer(source.not_before_at_ms, 'not_before_at_ms', 1, 253402300799999);
  if ('wait_for_message' in source) validateWorkflowMessageTrigger(source.wait_for_message);
  if ("can_create_children" in source) bool(source.can_create_children, "can_create_children");
  if ("payload" in source) finiteJson(source.payload, "payload", 1024 * 1024);
  if ("expected_previous_policy_sha256" in source && !SHA256.test(source.expected_previous_policy_sha256)) throw new TypeError("expected_previous_policy_sha256 must be sha256 hex");
  if ("capsule_kind" in source && !CAPSULE_KINDS.has(source.capsule_kind)) throw new TypeError("capsule_kind is unsupported");
  if ("origin" in source && !CAPSULE_ORIGINS.has(source.origin)) throw new TypeError("origin is unsupported");
  if ("status" in source && action === "transition" && !CAPSULE_STATES.has(source.status)) throw new TypeError("capsule status is unsupported");
  if ("isolation_level" in source && !ISOLATION_LEVELS.has(source.isolation_level)) throw new TypeError("isolation_level is unsupported");
  if ("state" in source && action === "goal_transition" && !GOAL_STATES.has(source.state)) throw new TypeError("goal state is unsupported");
  if ("schedule_kind" in source && !["once", "interval"].includes(source.schedule_kind)) throw new TypeError("schedule_kind is unsupported");
  if ("message_type" in source && !MESSAGE_TYPES.has(source.message_type)) throw new TypeError("message_type is unsupported");
  if ("visibility" in source && !MESSAGE_VISIBILITY.has(source.visibility)) throw new TypeError("visibility is unsupported");
  if (action === "message_transition" && !MESSAGE_STATES.has(source.state)) throw new TypeError("message state is unsupported");
  if (action === "context_checkpoint" && !CHECKPOINT_TRIGGERS.has(source.trigger)) throw new TypeError("checkpoint trigger is unsupported");
  if (action === "connect_roles") {
    identifier(source.capsule_a, "capsule_a");
    identifier(source.capsule_b, "capsule_b");
    if (source.capsule_a === source.capsule_b) throw new TypeError("Cannot connect a role to itself");
    if (!ROLE_LINK_PRESETS.has(source.preset)) throw new TypeError("preset is unsupported");
    identifier(source.command_id, "command_id");
  }
  if (action === "disconnect_roles") {
    identifier(source.capsule_a, "capsule_a");
    identifier(source.capsule_b, "capsule_b");
    if (source.capsule_a === source.capsule_b) throw new TypeError("Cannot disconnect a role from itself");
    identifier(source.command_id, "command_id");
  }
  if (action === "grant") {
    if (!GRANTEE_KINDS.has(source.grantee_kind)) throw new TypeError("grantee_kind is unsupported");
    if (!VISIBILITY_SCOPE_KINDS.has(source.scope_kind)) throw new TypeError("scope_kind is unsupported");
    if (!source.permissions.length || source.permissions.some((permission) => !VISIBILITY_PERMISSIONS.has(permission))) throw new TypeError("permissions contain an unsupported value");
  }
  if (["create_workflow", "run_workflow", "control_workflow", "recover_workflow", "authorize_workflow_builds"].includes(action)) {
    const workflowIdPattern = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;
    for (const field of action === "run_workflow" ? ["workflow_id", "run_id"] : ["workflow_id"]) {
      if (typeof source[field] !== "string" || !workflowIdPattern.test(source[field])) throw new TypeError(`${field} must be a bounded workflow identifier`);
    }
    if (action === 'control_workflow' && source.control === 'finish_campaign') {
      integer(source.expected_version, 'campaign version', 1, 16);
      if (typeof source.rationale !== 'string' || !source.rationale.trim() || !Array.isArray(source.decisions)) throw new TypeError('Explain the campaign completion and decide suggestions');
      finiteJson(source.decisions, 'campaign decisions', 64 * 1024);
    }
    if (action === "create_workflow") {
      if (Object.hasOwn(source, 'campaign')) {
        const campaign = object(source.campaign, 'campaign');
        if (Object.hasOwn(source, 'repeat') || Object.hasOwn(source, 'revision_source')) throw new TypeError('Campaigns cannot repeat or use a separate revision link');
        if (typeof campaign.campaign_id !== 'string' || !workflowIdPattern.test(campaign.campaign_id)) throw new TypeError('Invalid campaign ID');
        integer(campaign.expected_version, 'campaign version', 0, 15);
        if (Object.hasOwn(campaign, 'max_versions')) integer(campaign.max_versions, 'campaign version limit', 1, 16);
        finiteJson(campaign, 'campaign', 64 * 1024);
      }
      if (Object.hasOwn(source, 'revision_source')) {
        const revision = object(source.revision_source, 'revision source');
        exactPayload(revision, ['workflow_id', 'revision', 'rationale', 'accepted_suggestions'], 'revision source');
        if (typeof revision.workflow_id !== 'string' || !workflowIdPattern.test(revision.workflow_id) || revision.workflow_id === source.workflow_id
            || !Number.isSafeInteger(revision.revision) || revision.revision < 1 || revision.revision > 256
            || typeof revision.rationale !== 'string' || !revision.rationale.trim()
            || !Array.isArray(revision.accepted_suggestions) || revision.accepted_suggestions.length > 20) {
          throw new TypeError('Revision needs an exact source, scope rationale and at most20 accepted suggestions');
        }
        finiteJson(revision, 'revision source', 16384);
      }
      if (Object.hasOwn(source, "repeat")) {
        const inbox = Object.hasOwn(source.repeat, 'inbox');
        exactPayload(source.repeat, ["count", "interval_seconds", ...(inbox ? ['inbox'] : [])], "repeat");
        if (inbox) validateWorkflowInbox(source.repeat.inbox);
        integer(source.repeat.count, "repeat count", inbox ? 1 : 2, 8);
        integer(source.repeat.interval_seconds, "repeat interval", 1, 21600);
      }
      if (Object.prototype.hasOwnProperty.call(source, "notify_owner")) bool(source.notify_owner, "notify_owner");
      validateOperationWorkloads(source.workloads);
      finiteJson(source.workloads, "workflow workloads", 64 * 1024);
      const policy = object(source.policy, "workflow policy");
      const policyFields = ["max_repair_rounds", "max_workers", "deadline_seconds", "task_list_requested", "failure_recovery", "file_scopes"];
      for (const key of Reflect.ownKeys(policy)) {
        if (!policyFields.includes(key)) throw new TypeError("workflow policy contains an unsupported field");
      }
      if (Object.prototype.hasOwnProperty.call(policy, "max_repair_rounds")) integer(policy.max_repair_rounds, "max_repair_rounds", 0, 4);
      if (Object.prototype.hasOwnProperty.call(policy, "max_workers")) integer(policy.max_workers, "max_workers", 1, 16);
      if (Object.prototype.hasOwnProperty.call(policy, "deadline_seconds")) integer(policy.deadline_seconds, "deadline_seconds", 30, 7200);
      if (Object.prototype.hasOwnProperty.call(policy, "task_list_requested")) bool(policy.task_list_requested, "task_list_requested");
      if (Object.prototype.hasOwnProperty.call(policy, 'failure_recovery')) validateWorkflowRecovery(policy.failure_recovery);
      if (Object.prototype.hasOwnProperty.call(policy, 'file_scopes')) validateWorkflowFileScopes(policy.file_scopes);
    }
    if (action === "control_workflow" && !["pause", "resume", "cancel", "finish_campaign"].includes(source.control)) throw new TypeError("workflow control is unsupported");
    if (action === "authorize_workflow_builds") {
      const options = object(source.isolated_builds, "isolated_builds");
      const savedFields = ["review_candidate_ids", "qualify_candidate_ids"].filter(key => Object.hasOwn(options, key));
      exactPayload(options, ["max_candidates", ...savedFields], "isolated_builds");
      integer(options.max_candidates, "max_candidates", 0, 8);
      for (const key of savedFields) validateReviewCandidateIds(options[key]);
    }
  }
  if (action === "create_operation") validateOperationWorkloads(source.workloads);
  if (action === "control_operation") {
    if (!OPERATION_CONTROLS.has(source.control)) throw new TypeError("operation control is unsupported");
    if (source.control === "steer") {
      if (source.steering_id === null || source.instruction === null) throw new TypeError("steer requires steering_id and instruction");
    } else if (source.steering_id !== null || source.instruction !== null) {
      throw new TypeError("non-steering controls cannot include steering input");
    }
  }
  return source;
}

function queryPath(path, parameters) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(parameters)) {
    if (value === null || value === undefined) continue;
    if (Array.isArray(value)) value.forEach((item) => query.append(name, String(item)));
    else query.set(name, String(value));
  }
  return `${path}?${query.toString()}`;
}

export class GovernanceClient {
  constructor(applicationClient) {
    if (!applicationClient || typeof applicationClient.invoke !== "function") throw new TypeError("applicationClient must expose invoke()");
    this._applicationClient = applicationClient;
  }

  async skillCatalog(capsuleId, { query = '', source = null, status = null, roleId = null, cursor = null, signal: selectedSignal = null } = {}) {
    identifier(capsuleId, 'Skill owner');
    text(query, 'Skill query', { empty: true, maximum: 512 });
    const sources = ['builtin', 'published', 'reference', 'candidate'];
    const statuses = ['available', 'disabled', 'published', 'reference_only', 'candidate', 'archived'];
    if (source !== null && !sources.includes(source)) throw new TypeError('Unknown skill source');
    if (status !== null && !statuses.includes(status)) throw new TypeError('Unknown skill status');
    if (roleId !== null) identifier(roleId, 'Skill role');
    if (cursor !== null) text(cursor, 'Skill cursor', { maximum: 256 });
    const value = object(await this._applicationClient.invoke(queryPath('/orchestrators', {
      action: 'skill_catalog', capsule_id: capsuleId, query, source, status, role_id: roleId, cursor, limit: 16
    }), { method: 'GET', signal: signal(selectedSignal) }), 'Skill catalog');
    if (value.schema_version !== 1 || !Array.isArray(value.entries) || value.entries.length > 16 ||
        value.instructions_included !== false || value.activation_performed !== false ||
        !Array.isArray(value.unavailable_sources) || value.unavailable_sources.some(item => !sources.includes(item))) {
      throw new GovernanceClientError('Invalid bounded skill catalog');
    }
    if (value.next_cursor !== null) text(value.next_cursor, 'Skill cursor', { maximum: 256 });
    for (const row of value.entries) {
      text(row.entry_id, 'Skill entry', { maximum: 256 });
      identifier(row.skill_id, 'Skill ID'); text(row.description, 'Skill description', { maximum: 2048 });
      if (!sources.includes(row.source) || !statuses.includes(row.status) || !SHA256.test(row.fingerprint)) {
        throw new GovernanceClientError('Invalid skill source, status or fingerprint');
      }
      for (const [field, count] of [['allowed_roles', 'allowed_role_count'], ['required_authorities', 'required_authority_count'],
        ['required_tools', 'required_tool_count'], ['selected_phases', 'selected_phase_count']]) {
        if (!Array.isArray(row[field]) || row[field].length > 16 || !Number.isSafeInteger(row[count]) ||
            row[count] < row[field].length || row[count] > 512) throw new GovernanceClientError('Invalid bounded skill metadata');
        row[field].forEach(item => identifier(item, field));
      }
    }
    return value;
  }

  async skillCandidates(capsuleId, { packageId = null, afterPackageId = null, includeArchived = false, query = '', signal: selectedSignal = null } = {}) {
    identifier(capsuleId, 'Candidate owner');
    if (packageId !== null) identifier(packageId, 'Package ID');
    if (afterPackageId !== null) identifier(afterPackageId, 'Candidate cursor');
    bool(includeArchived, 'Include archived candidates');
    text(query, 'Skill query', { empty: true, maximum: 512 });
    const value = object(await this._applicationClient.invoke(queryPath('/orchestrators', {
      action: packageId ? 'skill_candidate' : 'skill_candidates', capsule_id: capsuleId,
      package_id: packageId, after_package_id: afterPackageId, include_archived: includeArchived, query
    }), { method: 'GET', signal: signal(selectedSignal) }), 'Skill candidate inbox');
    if (packageId !== null && value.deleted === true && value.package_id === packageId &&
        value.candidates?.length === 0 && typeof value.cleanup_complete === 'boolean' &&
        /^[0-9a-f]{64}$/.test(value.package_sha256)) return value;
    if (!Array.isArray(value.candidates) || value.candidates.length > 16 ||
        !Number.isSafeInteger(value.retained_count) || value.retained_count < 0 || value.retained_limit !== 128) {
      throw new GovernanceClientError('Invalid bounded skill candidate inbox');
    }
    for (const row of value.candidates) {
      identifier(row.package_id, 'Package ID'); text(row.name, 'Skill name', { maximum: 64 });
      text(row.description, 'Description', { maximum: 512 }); bool(row.archived, 'Archived candidate');
      if (!/^[0-9a-f]{64}$/.test(row.package_sha256)) throw new GovernanceClientError('Invalid candidate fingerprint');
    }
    if (value.next_after_package_id !== null) identifier(value.next_after_package_id, 'Candidate cursor');
    return value;
  }

  async conversation(capsuleId, { signal } = {}) {
    identifier(capsuleId, 'capsule_id');
    return object(await this._applicationClient.invoke(queryPath('/orchestrators', {
      action: 'conversation', capsule_id: capsuleId
    }), { method: 'GET', signal }), 'conversation lineage');
  }

  // Wave 14 (P1-3): the approval cards waiting now across this person's chats (held or paused), read from memory.
  async pendingApprovals({ signal: selectedSignal = null } = {}) {
    const value = object(await this._applicationClient.invoke(queryPath('/orchestrators', { action: 'pending_approvals' }),
      { method: 'GET', signal: signal(selectedSignal) }), 'pending approvals');
    if (!Array.isArray(value.approvals) || value.approvals.length > MAX_ARRAY) {
      throw new GovernanceClientError('Invalid pending approvals');
    }
    return Object.freeze({ approvals: Object.freeze(value.approvals.map((row) => {
      object(row, 'pending approval');
      if (row.kind !== 'held' && row.kind !== 'paused') throw new GovernanceClientError('Invalid pending approval kind');
      return Object.freeze({ capsule_id: identifier(row.capsule_id, 'capsule_id'), request_id: identifier(row.request_id, 'request_id'),
        kind: row.kind, invocation_id: row.invocation_id == null ? null : identifier(row.invocation_id, 'invocation_id') });
    })) });
  }

  async manageOrchestrator(payload, { signal: selectedSignal = null } = {}) {
    const body = validateOrchestratorAction(payload);
    const options = { method: "POST", body, signal: signal(selectedSignal) };
    if (body.action === "run_operation" || body.action === "evaluate_skill_candidate") options.timeoutMs = 15 * 60 * 1000;
    return object(await this._applicationClient.invoke("/orchestrators/actions", options), "orchestrator action response");
  }

  async implementationStatus({ signal: selectedSignal = null } = {}) {
    return object(await this._applicationClient.invoke("/implementation?action=status", { signal: signal(selectedSignal) }), "implementation status");
  }

  async agentProfiles({ signal } = {}) {
    const value = object(await this._applicationClient.invoke('/orchestrators?action=profiles', { method: 'GET', signal }), 'agent profiles');
    if (value.schema_version !== 1 || !Number.isSafeInteger(value.revision) || value.revision < 0 ||
        !Array.isArray(value.profiles) || value.profiles.length > 32 ||
        (value.default_profile_id !== null && !value.profiles.some(p => p.profile_id === value.default_profile_id))) {
      throw new GovernanceClientError('Invalid agent profile inventory');
    }
    return value;
  }

  async modelRoutes({ signal: selectedSignal = null } = {}) {
    const result = object(await this._applicationClient.invoke("/models/fleet", {
      method: "POST", body: { action: "routes" }, readOnly: true, timeoutMs: 10_000,
      signal: signal(selectedSignal)
    }), "model routes");
    if (!Array.isArray(result.configured_routes) || result.configured_routes.length > 1024) {
      throw new GovernanceClientError("Model route catalog exceeded its bound");
    }
    const seen = new Set();
    const routes = result.configured_routes.map((item) => {
      object(item, "model route"); identifier(item.route_ref, "route_ref");
      text(item.model, "model", { maximum: 512 }); text(item.provider_id, "provider_id", { maximum: 128 });
      if (seen.has(item.route_ref)) throw new GovernanceClientError("Model route references must be unique");
      seen.add(item.route_ref);
      return { route_ref: item.route_ref, model: item.model, provider_id: item.provider_id,
        ...(item.transport === "on_demand" ? {display_name: `${item.model} · Loads when needed`} : {}) };
    });
    const configurationError = result.configuration_error == null ? null : text(result.configuration_error, "configuration_error", { maximum: 512 });
    return { routes, configurationError };
  }

  async selectModelRoute(selection, { signal: selectedSignal = null } = {}) {
    object(selection, 'route selection');
    const refs = selection.candidate_route_refs;
    if (!Array.isArray(refs) || refs.length < 1 || refs.length > 16 || new Set(refs).size !== refs.length) {
      throw new GovernanceClientError('Choose 1–16 unique candidate routes');
    }
    refs.forEach(ref => identifier(ref, 'candidate route'));
    const response = object(await this._applicationClient.invoke('/models/fleet', {
      method: 'POST', body: { action: 'routes', selection }, readOnly: true, timeoutMs: 10_000,
      signal: signal(selectedSignal)
    }), 'model selection');
    const value = object(response.selection, 'selection result');
    if (value.schema_version !== 1 || value.scope !== 'pre_dispatch' ||
        !['selected', 'unavailable'].includes(value.state) ||
        (value.state === 'selected' ? !refs.includes(value.selected_route_ref) : value.selected_route_ref !== null) ||
        !Array.isArray(value.candidates) || value.candidates.length !== refs.length ||
        value.candidates.some((row, i) => !row || row.route_ref !== refs[i] || typeof row.eligible !== 'boolean' ||
          !Array.isArray(row.reasons) || row.reasons.some(reason => typeof reason !== 'string')) ||
        (value.selected_route_ref && !value.candidates.some(row => row.route_ref === value.selected_route_ref && row.eligible))) {
      throw new GovernanceClientError('Invalid model selection response');
    }
    return value;
  }

  async refreshImplementation({ signal: selectedSignal = null } = {}) {
    return object(await this._applicationClient.invoke("/implementation?action=refresh", { signal: signal(selectedSignal), timeoutMs: 120_000 }), "implementation refresh");
  }

  async selfModel({ signal: selectedSignal = null } = {}) {
    const result = object(await this._applicationClient.invoke("/implementation?action=self_model", { signal: signal(selectedSignal) }), "self model");
    object(result.runtime, "self model runtime");
    object(result.durable_state, "self model durable_state");
    return result;
  }

  async verifyDonorSources({ signal: selectedSignal = null } = {}) {
    const result = object(await this._applicationClient.invoke("/implementation?action=verify_donor_sources", { signal: signal(selectedSignal) }), "donor source verification");
    object(result.runtime, "self model runtime");
    object(result.durable_state, "self model durable_state");
    return result;
  }

  async searchImplementation(query, { limit = 20, cursor = null, role = null, language = null, signal: selectedSignal = null } = {}) {
    text(query, "query", { maximum: 4096 });
    integer(limit, "limit", 1, 200);
    if (cursor !== null) text(cursor, "cursor", { maximum: 4096 });
    if (role !== null) identifier(role, "role");
    if (language !== null) identifier(language, "language");
    return object(await this._applicationClient.invoke(queryPath("/implementation", { action: "search", query, limit, cursor, role, language }), { signal: signal(selectedSignal) }), "implementation search");
  }

  async qualifiedSkills({ query, roleId, roleAuthorities = [], limit = 16, signal: selectedSignal = null }) {
    text(query, "query", { maximum: 512 });
    identifier(roleId, "roleId");
    validateIdentifierArray(roleAuthorities, "roleAuthorities", 128);
    integer(limit, "limit", 1, 64);
    return object(await this._applicationClient.invoke(queryPath("/implementation", { action: "qualified_skills", query, role_id: roleId, role_authorities: roleAuthorities, limit }), { signal: signal(selectedSignal) }), "qualified skill search");
  }

  async implementationInventory({ prefix = "", limit = 50, cursor = null, signal: selectedSignal = null } = {}) {
    if (prefix) text(prefix, "prefix", { maximum: 4096 });
    integer(limit, "limit", 1, 200);
    if (cursor !== null) text(cursor, "cursor", { maximum: 4096 });
    return object(await this._applicationClient.invoke(queryPath("/implementation", { action: "inventory", prefix, limit, cursor }), { signal: signal(selectedSignal) }), "implementation inventory");
  }

  async describeImplementation(path, { signal: selectedSignal = null } = {}) {
    text(path, "path", { maximum: 4096 });
    return object(await this._applicationClient.invoke(queryPath("/implementation", { action: "describe", path, relation_limit: 50 }), { signal: signal(selectedSignal) }), "implementation description");
  }

  async donorFeatureDispositions({ payloadId = null, status = null, offset = 0, limit = 64, signal: selectedSignal = null } = {}) {
    if (payloadId !== null) identifier(payloadId, "payloadId");
    if (status !== null) identifier(status, "status");
    integer(offset, "offset", 0, 1_000_000); integer(limit, "limit", 1, 256);
    return object(await this._applicationClient.invoke(queryPath("/implementation", { action: "donor_feature_dispositions", payload_id: payloadId, status, offset, limit }), { signal: signal(selectedSignal) }), "donor feature dispositions");
  }

  async selfBuild(payload, { signal: selectedSignal = null, timeoutMs = 15 * 60 * 1000 } = {}) {
    const source = object(payload, "self-build action");
    const action = text(source.action, "action", { maximum: 32 });
    if (!SELF_BUILD_ACTIONS.has(action)) throw new TypeError("self-build action is unsupported");
    exactPayload(source, ["action", ...SELF_BUILD_ACTION_FIELDS[action]], "self-build action");
    for (const name of ["assessment_id", "capability_id", "operation_id", "proposer_capsule_id", "approval_id", "candidate_id", "review_id", "checkpoint_id"]) {
      if (name in source) identifier(source[name], name);
    }
    for (const name of ["gap_assessment_sha256", "expected_request_sha256"]) {
      if (name in source && !SHA256.test(source[name])) throw new TypeError(`${name} must be sha256 hex`);
    }
    for (const name of ["requirement_ids", "evidence_ids"]) if (name in source) validateIdentifierArray(source[name], name);
    if ("evidence_sha256" in source) {
      array(source.evidence_sha256, "evidence_sha256", { item: (value, field) => {
        if (typeof value !== "string" || !SHA256.test(value)) throw new TypeError(`${field} must be sha256 hex`);
        return value;
      }});
    }
    if ("changes" in source) array(source.changes, "changes", { maximum: 8, item: (value, field) => {
      const change = object(value, field);
      const allowed = new Set(["path", "action", "expected_before_sha256", "expected_after_sha256", "after_content", "edits"]);
      if (!Object.keys(change).every((name) => allowed.has(name)) || !("path" in change) || !("action" in change)) throw new TypeError(`${field} fields differ from the closed change contract`);
      text(change.path, `${field}.path`, { maximum: 4096 });
      if (!["add", "replace", "delete", "patch"].includes(change.action)) throw new TypeError(`${field}.action is unsupported`);
      if (change.action === "add" && "expected_before_sha256" in change) throw new TypeError(`${field}.expected_before_sha256 is invalid for add`);
      if (["replace", "delete", "patch"].includes(change.action) && (typeof change.expected_before_sha256 !== "string" || !SHA256.test(change.expected_before_sha256))) throw new TypeError(`${field}.expected_before_sha256 must be sha256 hex`);
      if (change.action === "patch") {
        if ("after_content" in change) throw new TypeError(`${field} patch must not contain after content`);
        if ("expected_after_sha256" in change && !SHA256.test(change.expected_after_sha256)) throw new TypeError(`${field}.expected_after_sha256 must be sha256 hex`);
        const edits = array(change.edits, `${field}.edits`, { maximum: 8, item: (value, editField) => {
          const edit = exactPayload(value, ["old", "new"], editField);
          text(edit.old, `${editField}.old`, { maximum: 32 * 1024 });
          text(edit.new, `${editField}.new`, { empty: true, maximum: 32 * 1024 });
          return edit;
        }});
        if (!edits.length || edits.reduce((size, edit) => size + new TextEncoder().encode(edit.old + edit.new).byteLength, 0) > 32 * 1024) throw new TypeError(`${field}.edits exceed the patch bound`);
      } else if ("edits" in change) throw new TypeError(`${field}.edits are only valid for patch`);
      else if (change.action === "delete") {
        if ("expected_after_sha256" in change || "after_content" in change) throw new TypeError(`${field} delete must not contain after content`);
      } else {
        if (typeof change.expected_after_sha256 !== "string" || !SHA256.test(change.expected_after_sha256)) throw new TypeError(`${field}.expected_after_sha256 must be sha256 hex`);
        text(change.after_content, `${field}.after_content`, { empty: true, maximum: 256 * 1024 });
      }
      return finiteJson(change, field);
    }});
    if ("proposal" in source) finiteJson(object(source.proposal, "proposal"), "proposal");
    if ("verdict" in source && !["approved", "rejected"].includes(source.verdict)) throw new TypeError("verdict must be approved or rejected");
    finiteJson(source, "self-build action");
    integer(timeoutMs, "timeoutMs", 1, 15 * 60 * 1000);
    return object(await this._applicationClient.invoke("/self-build/actions", { method: "POST", body: source, timeoutMs, signal: signal(selectedSignal) }), "self-build response");
  }

  async selfBuildStatus({ signal: selectedSignal = null } = {}) {
    return object(await this._applicationClient.invoke("/self-build/actions", { method: "POST", body: { action: "status" }, signal: signal(selectedSignal) }), "self-build status");
  }

  async applicationUpdate(payload = { action: "status" }) {
    const status = payload.action === "status";
    exactPayload(payload, status ? ["action"] : ["action", "candidate_id", "checkpoint_id"], "application update");
    if (!status) {
      if (payload.action !== "apply") throw new TypeError("Use apply or status");
      identifier(payload.candidate_id, "Candidate ID"); identifier(payload.checkpoint_id, "Checkpoint ID");
    }
    return object(await this._applicationClient.invoke("/self-build/application-update", {
      method: "POST", body: payload, readOnly: status, timeoutMs: status ? 5000 : 120000
    }), "application update");
  }

  async cancelOperation(operationId, idempotencyKey, { signal: selectedSignal = null } = {}) {
    identifier(operationId, "operationId"); identifier(idempotencyKey, "idempotencyKey");
    const result = object(await this._applicationClient.invoke(`/operations/${encodeURIComponent(operationId)}/actions`, {
      method: "POST", body: { action: "cancel", idempotency_key: idempotencyKey }, signal: signal(selectedSignal)
    }), "operation cancel response");
    const operation = object(result.operation, "operation cancel response.operation");
    if (operation.operation_id !== operationId) throw new GovernanceClientError("operation cancel response crossed identity");
    object(result.control_receipt, "operation cancel response.control_receipt");
    if (typeof result.replayed !== "boolean") throw new GovernanceClientError("operation cancel response replay truth is invalid");
    return result;
  }
}

export const GOVERNANCE_CLIENT_LIMITS = Object.freeze({ maxTextBytes: MAX_TEXT_BYTES, maxArray: MAX_ARRAY });
