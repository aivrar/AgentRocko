"use strict";

import { APPLICATION_CLIENT_LIMITS, ApplicationClientError, UI_OUTDATED_SEND_ERROR } from "./application-client.js";
import {maskEndpointKeys, prepareEndpointKeyPrompt} from "./endpoint-key-intake.js";
import { parseReviewCandidateIds } from "./isolated-build-options.js";
import { teamResultStopLines } from "./saved-chat-activity.js";
import {copyWorkspaceTaskDraft, workspaceTaskFromDraft, validateWorkspaceTaskStatus} from "./workspace-task-permissions.js";
import {
  OrchestratorClient,
  validateExternalIdentifier
} from "./orchestrator-client.js";

const ORCHESTRATOR_PATH = "/orchestrators";
const CHAT_PATH = "/orchestrators/chat";
const POLICY_REJECTION_CODES = new Set([
  "orchestrators.chat.routing_policy_rejected",
  "orchestrators.chat.system_policy_rejected"
]);
const TRANSCRIPT_PAGE_SIZE = 50;
const MAX_TRANSCRIPT_PAGE_SIZE = 100;
const MAX_MESSAGES = 200;
const MAX_HANDLES = 256;
const MAX_HOT_HANDLES = 4;
const MAX_PROMPT_BYTES = 48 * 1024;
const MAX_CONTENT_BYTES = 48 * 1024;
// Keep only the displayed prefix between deltas. Omitted bytes still count toward the host notice.
function appendDraft(active, delta) {
  if (!delta) return;
  const encoder = new TextEncoder();
  const bytes = text => encoder.encode(text).length;
  active.draftBytes += bytes(delta);
  active.draftJsonBytes += bytes(JSON.stringify(delta)) - 2;
  if (active.draftBytes <= MAX_CONTENT_BYTES && active.draftJsonBytes <= 64 * 1024) {
    active.draft += delta;
    return;
  }
  const notice = omitted => "\n\nHost record for this turn: The answer was longer than one message can hold. " + omitted + " UTF-8 bytes were left out.";
  if (active.omittedBytes) {
    const omitted = active.draftBytes - active.draftPrefixBytes;
    if (String(omitted).length === String(active.omittedBytes).length) {
      active.omittedBytes = omitted;
      active.draft = active.draftPrefix + notice(omitted);
      return;
    }
  }
  const text = active.omittedBytes ? active.draftPrefix : active.draft + delta;
  const chars = Array.from(text.slice(0, MAX_CONTENT_BYTES + 2));
  const fits = value => bytes(value) <= MAX_CONTENT_BYTES && bytes(JSON.stringify(value)) <= 64 * 1024;
  const preview = prefix => prefix + notice(active.draftBytes - bytes(prefix));
  let low = 0, high = chars.length;
  while (low < high) {
    const mid = Math.ceil((low + high) / 2);
    if (fits(preview(chars.slice(0, mid).join("")))) low = mid;
    else high = mid - 1;
  }
  active.draftPrefix = chars.slice(0, low).join("");
  active.draftPrefixBytes = bytes(active.draftPrefix);
  active.omittedBytes = active.draftBytes - active.draftPrefixBytes;
  active.draft = preview(active.draftPrefix);
}

const CHAT_TIMEOUT_MS = 35 * 60 * 1000;
// cardfix1: the activity read's normal pace, kept while a turn's stream is open.
const STREAM_WATCH_MS = 5000;
// Wave 14 (P2-2): after the person answers a held card, the server's hold loop can still report it for up to a second.
// An activity read in that gap must not bring the answered card back; the first read without it, or this long, ends that.
const ANSWERED_HELD_TTL_MS = 5000;
const ANSWERED_HELD_POLL_MS = 1000;
const STANDING_MODE_KEY = "agent-rocko.standing-mode.";

// Full auto stays set per agent. Each send still makes its own grant; research and preview choices stay per message.
function readStandingMode(capsuleId) {
  try {
    const value = JSON.parse(globalThis.localStorage?.getItem(STANDING_MODE_KEY + capsuleId) ?? "null");
    return value?.mode === "full_auto" && Number.isInteger(value.max_effects) && value.max_effects >= 1 && value.max_effects <= 128
      ? Object.freeze({ mode: "full_auto", max_effects: value.max_effects }) : null;
  } catch { return null; }
}

function saveStandingMode(capsuleId, policy) {
  try {
    if (policy === null) globalThis.localStorage?.removeItem(STANDING_MODE_KEY + capsuleId);
    else globalThis.localStorage?.setItem(STANDING_MODE_KEY + capsuleId, JSON.stringify({ mode: policy.mode, max_effects: policy.max_effects }));
  } catch { /* A private window keeps the choice for this page only. */ }
}
const CANCEL_CONFIRMATION_MS = 5000;
const CHAT_STREAM_EVENTS = 65_536;
const CHAT_STREAM_BYTES = 8 * 1024 * 1024;
const MAX_PENDING_APPROVALS = 256;
const MAX_TOOL_ARGUMENT_BYTES = 64 * 1024;
const DEFAULT_APPROVAL_LIFETIME_MS = 15 * 60 * 1000;
const PROVISIONAL_PAUSE_LIFETIME_MS = 5 * 60 * 1000;
const MAX_APPROVAL_LIFETIME_MS = 24 * 60 * 60 * 1000;
const MEDIATED_TOOL_SCHEMA_VERSION = "1.0.0";
const REQUEST_ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const HASH = /^[0-9a-f]{64}$/;
const CHAT_KINDS = new Set(["master_orchestrator", "sub_orchestrator"]);
const CHAT_STATES = new Set(["active", "waiting"]);
const TURN_STATES = new Set([
  "accepted",
  "unresolved",
  "waiting_approval",
  "completed",
  "cancelled",
  "failed"
]);
const LIVE_PHASES = new Set(["streaming", "cancelling"]);
const BUSY_PHASES = new Set(["loading", "streaming", "cancelling", "reconciling"]);
const CANCEL_STATES = new Set(["cancel_requested", "cancelled", "completed", "failed"]);
const STREAM_EVENT_TYPES = new Set([
  "content.delta",
  "tool.delta",
  "response.progress",
  "activity.progress"
]);
const MAX_ACTIVITY_TURNS = 3;
const MAX_ACTIVITY_ENTRIES = 96;

export class ConversationClientError extends Error {
  constructor(message, code = "conversation.invalid_state", { cause = null } = {}) {
    super(message, cause === null ? undefined : { cause });
    this.name = "ConversationClientError";
    this.code = code;
  }
}

export class ConversationCapacityError extends ConversationClientError {
  constructor(message) {
    super(message, "conversation.capacity_exceeded");
    this.name = "ConversationCapacityError";
  }
}

function requireObject(value, field) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new ConversationClientError(
      `${field} must be an object`,
      "conversation.invalid_response"
    );
  }
  return value;
}

function exactFields(value, expected, field) {
  const object = requireObject(value, field);
  const keys = Object.keys(object).sort();
  const fields = [...expected].sort();
  if (keys.length !== fields.length || keys.some((key, index) => key !== fields[index])) {
    throw new ConversationClientError(
      `${field} fields are invalid`,
      "conversation.invalid_response"
    );
  }
  return object;
}

function requireInteger(
  value,
  field,
  { minimum = 0, safe = true, maximum = safe ? Number.MAX_SAFE_INTEGER : Number.MAX_VALUE } = {}
) {
  if (
    !(safe ? Number.isSafeInteger(value) : Number.isInteger(value)) ||
    value < minimum ||
    value > maximum
  ) {
    throw new ConversationClientError(
      `${field} must be a bounded integer`,
      "conversation.invalid_response"
    );
  }
  return value;
}

function requireBoolean(value, field) {
  if (typeof value !== "boolean") {
    throw new ConversationClientError(
      `${field} must be boolean`,
      "conversation.invalid_response"
    );
  }
  return value;
}

function requireNullableText(value, field, maximumBytes = MAX_CONTENT_BYTES) {
  if (value === null) return null;
  if (
    typeof value !== "string" ||
    new TextEncoder().encode(value).byteLength > maximumBytes
  ) {
    throw new ConversationClientError(
      `${field} must be bounded text or null`,
      "conversation.invalid_response"
    );
  }
  return value;
}

function requireText(value, field, maximumBytes = MAX_CONTENT_BYTES) {
  const result = requireNullableText(value, field, maximumBytes);
  if (result === null || result.length === 0) {
    throw new ConversationClientError(
      `${field} must be bounded nonempty text`,
      "conversation.invalid_response"
    );
  }
  return result;
}

function requireRequestId(value, field = "request_id") {
  if (typeof value !== "string" || !REQUEST_ID.test(value)) {
    throw new ConversationClientError(
      `${field} must be a bounded request identity`,
      "conversation.invalid_response"
    );
  }
  return value;
}

function nullableHash(value, field) {
  if (value !== null && (typeof value !== "string" || !HASH.test(value))) {
    throw new ConversationClientError(
      `${field} must be lowercase SHA-256 or null`,
      "conversation.invalid_response"
    );
  }
  return value;
}

function validateUsage(value, field) {
  if (value === null) return null;
  const usage = exactFields(
    value,
    ["prompt_tokens", "completion_tokens", "total_tokens"],
    field
  );
  for (const key of Object.keys(usage)) requireInteger(usage[key], `${field}.${key}`);
  if (usage.total_tokens < usage.prompt_tokens + usage.completion_tokens) {
    throw new ConversationClientError(
      `${field}.total_tokens is inconsistent`,
      "conversation.invalid_response"
    );
  }
  return Object.freeze({ ...usage });
}

function validateMessage(value, field) {
  if (value === null) return null;
  const message = exactFields(
    value,
    ["sequence", "occurred_at_ns", "content", ...(Object.hasOwn(value, "memory_context") ? ["memory_context"] : [])],
    field
  );
  return Object.freeze({
    sequence: requireInteger(message.sequence, `${field}.sequence`, { minimum: 1 }),
    occurredAtNs: requireInteger(message.occurred_at_ns, `${field}.occurred_at_ns`, {
      minimum: 1,
      safe: false
    }),
    content: requireText(message.content, `${field}.content`),
    ...(Object.hasOwn(message, "memory_context") ? { memoryContext: validateMemoryContext(message.memory_context) } : {})
  });
}

function validateMemoryContext(text) {
  if (typeof text !== "string" || new TextEncoder().encode(text).length > 4096) {
    throw new ConversationClientError("Memory snapshot exceeds its bound", "conversation.invalid_response");
  }
  let value;
  try { value = JSON.parse(text); } catch (_) {
    throw new ConversationClientError("Memory snapshot is invalid", "conversation.invalid_response");
  }
  if (!value || ![1, 2, 3].includes(value.schema_version) || value.instruction_authority !== false ||
      !Array.isArray(value.records) || value.records.length > 8 ||
      (typeof value.omitted !== "boolean" && !(value.schema_version === 3 && value.omitted === undefined))) {
    throw new ConversationClientError("Memory snapshot is invalid", "conversation.invalid_response");
  }
  const records = value.records.map((item) => {
    if (!item || typeof item.truncated !== "boolean") {
      throw new ConversationClientError("Memory excerpt is invalid", "conversation.invalid_response");
    }
    const source = item.inherited_from;
    if (source !== undefined && (!source || typeof source !== "object" || !HASH.test(source.sha256))) throw new ConversationClientError("Invalid source block", "conversation.invalid_response");
    const inheritedFrom = source === undefined ? null : Object.freeze({
      capsuleId: requireText(source.capsule_id, "source.capsule_id", 192),
      memoryId: requireText(source.memory_id, "source.memory_id", 192),
      revision: requireInteger(source.revision, "source.revision", { minimum: 1 }),
      sha256: source.sha256 });
    return Object.freeze({ memoryId: requireText(item.memory_id, "memory_id"),
      revision: requireInteger(item.revision, "memory.revision", { minimum: 1 }),
      title: requireText(item.title, "memory.title"), excerpt: requireText(item.excerpt, "memory.excerpt"),
      truncated: item.truncated, ...(inheritedFrom ? { inheritedFrom } : {}) });
  });
  const missing = value.unavailable ?? [];
  if (!Array.isArray(missing) || missing.length > 8) throw new ConversationClientError("Unavailable memory exceeds its bound", "conversation.invalid_response");
  const unavailable = missing.map((item) => {
    if (!item || !["access_denied", "not_found", "inactive", "not_a_direct_block"].includes(item.reason)) throw new ConversationClientError("Invalid memory status", "conversation.invalid_response");
    return Object.freeze({ memoryId: requireText(item.memory_id, "memory_id", 192), reason: item.reason });
  });
  const history = value.schema_version === 3 ? value.history ?? [] : [];
  if (!Array.isArray(history) || history.length > 2) {
    throw new ConversationClientError("Conversation recall exceeds its bound", "conversation.invalid_response");
  }
  const excerpts = history.map(item => {
    const row = exactFields(item, ["stream_id", "sequence", "event_hash", "content_sha256", "excerpt", "truncated"], "conversation recall");
    if (!HASH.test(row.event_hash) || !HASH.test(row.content_sha256) ||
        typeof row.stream_id !== "string" || !row.stream_id.startsWith("session/")) {
      throw new ConversationClientError("Conversation recall source is invalid", "conversation.invalid_response");
    }
    return Object.freeze({streamId: requireText(row.stream_id, "history.stream_id", 256),
      sequence: requireInteger(row.sequence, "history.sequence", {minimum: 1}),
      eventHash: row.event_hash, contentSha256: row.content_sha256,
      excerpt: requireText(row.excerpt, "history.excerpt", 768),
      truncated: requireBoolean(row.truncated, "history.truncated")});
  });
  // Early schema3 snapshots lacked note metadata. Preserve those saved turns
  // without inventing an observation time or rewriting the canonical snapshot.
  const observedAtMs = value.schema_version === 3 && value.observed_at_ms === undefined ? null :
    requireInteger(value.observed_at_ms, "memory.observed_at_ms");
  return Object.freeze({ records: Object.freeze(records), omitted: value.omitted ?? false,
    ...(unavailable.length ? { unavailable: Object.freeze(unavailable) } : {}),
    ...(value.schema_version === 3 ? {history: Object.freeze(excerpts)} : {}),
    observedAtMs, exact: text });
}

const REASONING_EFFORTS = new Set(["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"]);
const REASONING_SOURCES = new Set(["configured", "cli_default", "default", "not_reported"]);

function validateResult(value, field) {
  if (value === null) return null;
  // Replies saved before Source129 have no reasoning fields; newer ones have both.
  const reasoning = value !== null && typeof value === "object" && Object.hasOwn(value, "reasoning_source")
    ? ["reasoning_effort", "reasoning_source"] : [];
  // Source297: the answering provider, from servers since then; an older server's result has none.
  const provider = value !== null && typeof value === "object" && Object.hasOwn(value, "provider_id")
    ? ["provider_id"] : [];
  // The model the call asked for, kept only when the provider named no answering model.
  const requested = value !== null && typeof value === "object" && Object.hasOwn(value, "requested_model")
    ? ["requested_model"] : [];
  // Optional compact Multi-Head Consensus metadata (absent when off or on legacy turns).
  const consensus = value !== null && typeof value === "object" && Object.hasOwn(value, "consensus_receipt")
    ? ["consensus_receipt"] : [];
  const result = exactFields(
    value,
    [
      "observed_model",
      "finish_reason",
      "usage",
      "latency_ms",
      "time_to_first_token_ms",
      "response_sha256",
      ...reasoning,
      ...provider,
      ...requested,
      ...consensus
    ],
    field
  );
  if (reasoning.length && (!REASONING_SOURCES.has(result.reasoning_source) ||
      (result.reasoning_effort !== null && !REASONING_EFFORTS.has(result.reasoning_effort)))) {
    throw new ConversationClientError(
      `${field} reasoning is invalid`,
      "conversation.invalid_response"
    );
  }
  for (const key of ["latency_ms", "time_to_first_token_ms"]) {
    if (
      result[key] !== null &&
      (typeof result[key] !== "number" || !Number.isFinite(result[key]) || result[key] < 0)
    ) {
      throw new ConversationClientError(
        `${field}.${key} must be a finite duration or null`,
        "conversation.invalid_response"
      );
    }
  }
  if (typeof result.response_sha256 !== "string" || !HASH.test(result.response_sha256)) {
    throw new ConversationClientError(
      `${field}.response_sha256 is invalid`,
      "conversation.invalid_response"
    );
  }
  return Object.freeze({
    observedModel: requireNullableText(result.observed_model, `${field}.observed_model`, 2048),
    finishReason: requireNullableText(result.finish_reason, `${field}.finish_reason`, 512),
    usage: validateUsage(result.usage, `${field}.usage`),
    latencyMs: result.latency_ms,
    timeToFirstTokenMs: result.time_to_first_token_ms,
    responseSha256: result.response_sha256,
    reasoningEffort: reasoning.length ? result.reasoning_effort : null,
    reasoningSource: reasoning.length ? result.reasoning_source : null,
    providerId: provider.length ? requireNullableText(result.provider_id, `${field}.provider_id`, 256) : null,
    requestedModel: requested.length ? requireNullableText(result.requested_model, `${field}.requested_model`, 512) : null,
    ...(consensus.length && result.consensus_receipt && typeof result.consensus_receipt === "object"
      ? { consensusReceipt: Object.freeze({ ...result.consensus_receipt }) }
      : {})
  });
}

function validatePause(value, field) {
  if (value === null) return null;
  const optional = ["tool_id", "action"].filter((key) => Object.hasOwn(requireObject(value, field), key));
  const pause = exactFields(value, ["pause_id", "reason", ...optional], field);
  return Object.freeze({
    pauseId: requireText(pause.pause_id, `${field}.pause_id`, 1024),
    reason: requireText(pause.reason, `${field}.reason`, 4096),
    ...validateToolLabel(pause, field)
  });
}

// cardfix1: the tool and action a pause waits on, from the saved pause row (no arguments).
function validateToolLabel(value, field) {
  if (Object.hasOwn(value, "action") && !Object.hasOwn(value, "tool_id")) {
    throw new ConversationClientError(`${field} names an action without its tool`, "conversation.invalid_response");
  }
  return {
    ...(Object.hasOwn(value, "tool_id") ? { toolId: requireText(value.tool_id, `${field}.tool_id`, 128) } : {}),
    ...(Object.hasOwn(value, "action") ? { action: requireText(value.action, `${field}.action`, 64) } : {})
  };
}

export function approvalSubject(label) {
  if (!label?.toolId) return "a tool request";
  return label.action ? `${label.toolId} (${label.action})` : label.toolId;
}

// cardfix1: plain words for a card that waits, and for one that expired.
export function waitingApprovalLine(snapshot) {
  const pause = snapshot?.turns?.at(-1)?.pause ?? null;
  return `Waiting for your approval of ${approvalSubject(pause)}. Its details could not be loaded; retry the review.`;
}

export function expiredApprovalLine(label) {
  return `The approval for ${approvalSubject(label)} expired before it was given. Nothing ran. Send again to retry.`;
}

// setparity1: the settings a model's harness save changes that only the person's own card approves
// (harness_settings.PERSON_ONLY_SETTINGS, the same meanings), one plain line each, so the card says what it lifts.
const PERSON_ONLY_SETTING_VALUES = [
  ["Self-builds that change safety checks", (s) => s.safety_self_install === true, true],
  ["Full auto never asks", (s) => s.full_auto_never_asks === "UNLOCK", true],
  ["Unrestricted browser mode", (s) => s.unrestricted_browser === true, true],
  ["the Full auto stops that run without asking", (s) => [...(s.full_auto_skip_stops ?? [])].sort().join(", "), false],
  ["the Windows Python executable", (s) => s.lm_studio?.windows_python ?? "", false],
  ["the AR payload folder", (s) => s.payload_folder ?? "", false],
  ["the AR payload address", (s) => s.payload_address ?? "", false]
];

export function personOnlySettingLines(saved, proposed) {
  const lines = [];
  for (const [label, read, isSwitch] of PERSON_ONLY_SETTING_VALUES) {
    const before = read(saved ?? {});
    const after = read(proposed ?? {});
    if (before === after) continue;
    lines.push(isSwitch ? `${after ? "Turns on" : "Turns off"}: ${label}`
      : `Changes ${label} to ${after || "none"} (now ${before || "none"})`);
  }
  return lines;
}

// perm-levels: the permission levels a settings save changes, one plain line each, for the card.
export const PERMISSION_LEVELS = Object.freeze([["read_only", "Read only"], ["ask", "Ask before actions"],
  ["ask_risky", "Ask only for risky actions"], ["full_auto", "Full auto"]]);
export const PERMISSION_BLENDS = Object.freeze([
  ["strict", "Strict (ask before actions)"],
  ["blended", "Blended (ask only for risky actions)"],
  ["full_auto_free_reign", "Full auto free reign (never asks)"]
]);
const levelLabel = (value) => PERMISSION_LEVELS.find(([key]) => key === value)?.[1] ?? "not set";
const blendLabel = (value) => PERMISSION_BLENDS.find(([key]) => key === value)?.[1] ?? value;

export function permissionBlendLines(saved, proposed, blendName, planHash) {
  const lines = [];
  if (blendName) lines.push(`Permission preset: ${blendLabel(blendName)}`);
  lines.push(...permissionLevelLines(saved, proposed));
  lines.push(...personOnlySettingLines(saved, proposed));
  if (planHash) lines.push(`Plan hash: ${planHash}`);
  return lines;
}

export function standingGrantCardLines(grantParams, planHash) {
  const g = grantParams ?? {};
  const lines = [
    `Standing autonomous grant for: ${g.capsule_id ?? "unknown"}`,
    `Limits: up to ${g.max_daily_effects ?? "?"}/day, ${g.max_effects_per_wake ?? "default"}/wake`,
    `Triggers: ${(g.allowed_trigger_kinds ?? []).join(", ") || "none"}`,
    `Allowed tools: ${(g.allowed_tools ?? []).join(", ") || "default bounded set"}`
  ];
  if (g.lifetime_seconds) lines.push(`Lifetime: ${g.lifetime_seconds}s`);
  if (g.note) lines.push(`Note: ${g.note}`);
  if (planHash) lines.push(`Plan hash: ${planHash}`);
  return lines;
}

export function permissionLevelLines(saved, proposed) {
  const before = saved ?? {}, after = proposed ?? {};
  const lines = [];
  const oldLevels = before.orchestrator_levels ?? {}, newLevels = after.orchestrator_levels ?? {};
  for (const id of [...new Set([...Object.keys(oldLevels), ...Object.keys(newLevels)])].sort()) {
    if (oldLevels[id] === newLevels[id]) continue;
    lines.push(`Changes the permission level of ${id === "rocko" ? "Rocko" : `the orchestrator ${id}`} to ${levelLabel(newLevels[id])} (now ${levelLabel(oldLevels[id])})`);
  }
  if (before.orchestrator_level_default !== after.orchestrator_level_default) {
    lines.push(`Changes the permission level for new orchestrators to ${levelLabel(after.orchestrator_level_default)} (now ${levelLabel(before.orchestrator_level_default)})`);
  }
  if ((before.ask_before_raising_level === true) !== (after.ask_before_raising_level === true)) {
    lines.push(`${after.ask_before_raising_level === true ? "Turns on" : "Turns off"}: Ask me before an agent raises a permission level`);
  }
  return lines;
}

// Fix round 1: what each of them would be after a save (absolute values), for a save made for another revision.
export function personOnlySettingValues(settings) {
  return PERSON_ONLY_SETTING_VALUES.map(([label, read, isSwitch]) => {
    const value = read(settings ?? {});
    return `${label[0].toUpperCase()}${label.slice(1)}: ${isSwitch ? (value ? "on" : "off") : (value || "none")}`;
  });
}

function validateFailure(value, field) {
  if (value === null) return null;
  const hasStatus = Object.hasOwn(requireObject(value, field), "status_code");
  const hasExpiry = Object.hasOwn(value, "expired_approval");
  const failure = exactFields(value, ["error_code", "error_type", ...(hasStatus ? ["status_code"] : []),
    ...(hasExpiry ? ["expired_approval"] : []),
    ...(value.error_code === "context_budget_exhausted" && Object.hasOwn(value, "chat_window_message") ? ["chat_window_message"] : []),
    ...(["output_budget_exhausted", "output_limit_changed"].includes(value.error_code) && Object.hasOwn(value, "output_limit_message") ? ["output_limit_message"] : [])], field);
  let expiredApproval = null;
  if (hasExpiry) {
    const label = `${field}.expired_approval`;
    const raw = requireObject(failure.expired_approval, label);
    exactFields(raw, ["tool_id", "action"].filter((key) => Object.hasOwn(raw, key)), label);
    expiredApproval = Object.freeze(validateToolLabel(raw, label));
  }
  const status = hasStatus ? requireInteger(failure.status_code, `${field}.status_code`, { minimum: 100 }) : null;
  if (status !== null && status > 599) throw new ConversationClientError(
    `${field}.status_code is invalid`, "conversation.invalid_response");
  return Object.freeze({
    errorCode: requireText(failure.error_code, `${field}.error_code`, 1024),
    errorType: requireText(failure.error_type, `${field}.error_type`, 1024),
    ...(hasStatus ? { statusCode: status } : {}),
    ...(Object.hasOwn(failure, "chat_window_message") ? { chatWindowMessage: requireText(failure.chat_window_message, "chat window message", 512) } : {}),
    ...(Object.hasOwn(failure, "output_limit_message") ? { outputLimitMessage: requireText(failure.output_limit_message, "output limit message", 512) } : {}),
    ...(hasExpiry ? { expiredApproval } : {})
  });
}

function validateMediaResults(value, firstSequence, lastSequence, field) {
  if (!Array.isArray(value) || value.length < 1 || value.length > 16) {
    throw new ConversationClientError("Media results exceed their bound", "conversation.invalid_response");
  }
  let previous = firstSequence;
  return Object.freeze(value.map((raw, index) => {
    const label = `${field}.media_results[${index}]`;
    const message = validateMessage(raw, label);
    if (!message || message.sequence <= previous || message.sequence > lastSequence ||
        new TextEncoder().encode(message.content).length > 4096) {
      throw new ConversationClientError("Media result boundary is inconsistent", "conversation.invalid_response");
    }
    previous = message.sequence;
    let parsed;
    try { parsed = JSON.parse(message.content); }
    catch { throw new ConversationClientError("Media result is not JSON", "conversation.invalid_response"); }
    if (parsed?.kind === "comfy.workflow") {
      const notice = exactFields(parsed, ["schema_version", "kind", "operation_id", "state", "worker_generation",
        "prompt_id", "workflow_sha256", "output_artifact_id", "artifact_ids", "output_count", "failure_code",
        "instruction_authority", "review_status"], label);
      const ids = notice.artifact_ids;
      if (notice.schema_version !== 1 || !["completed", "failed", "cancelled"].includes(notice.state) ||
          notice.instruction_authority !== false || notice.review_status !== "not_verified_by_this_notice" ||
          typeof notice.operation_id !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/.test(notice.operation_id) ||
          typeof notice.workflow_sha256 !== "string" || !/^[0-9a-f]{64}$/.test(notice.workflow_sha256) ||
          (notice.prompt_id !== null && (typeof notice.prompt_id !== "string" ||
            !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(notice.prompt_id))) ||
          !Number.isSafeInteger(notice.worker_generation) || notice.worker_generation < 1 ||
          !Array.isArray(ids) || ids.length > 8 || new Set(ids).size !== ids.length ||
          ids.some(id => typeof id !== "string" || !/^sha256:[0-9a-f]{64}$/.test(id)) ||
          !Number.isSafeInteger(notice.output_count) || notice.output_count < ids.length || notice.output_count > 256 ||
          ids.length !== Math.min(notice.output_count, 8) || notice.output_artifact_id !== (ids[0] ?? null) ||
          (notice.state !== "completed" && notice.output_count !== 0) ||
          (notice.failure_code !== null && (typeof notice.failure_code !== "string" ||
            !/^[A-Za-z0-9._:-]{1,128}$/.test(notice.failure_code)))) {
        throw new ConversationClientError("Comfy media result is inconsistent", "conversation.invalid_response");
      }
      return Object.freeze({...message, value:Object.freeze({...notice, artifact_ids:Object.freeze([...ids])})});
    }
    const notice = exactFields(parsed, ["schema_version", "kind", "operation_id", "state", "project_revision",
      "output_artifact_id", "receipt_artifact_id", "failure_code", "instruction_authority", "review_status"], label);
    if (notice.schema_version !== 1 || notice.kind !== "vme.render" ||
        !["completed", "failed", "cancelled", "indeterminate"].includes(notice.state) ||
        notice.instruction_authority !== false || notice.review_status !== "not_verified_by_this_notice" ||
        typeof notice.operation_id !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/.test(notice.operation_id)) {
      throw new ConversationClientError("Media result provenance is inconsistent", "conversation.invalid_response");
    }
    requireInteger(notice.project_revision, `${label}.project_revision`, {minimum:1});
    for (const key of ["output_artifact_id", "receipt_artifact_id"]) {
      const artifact = notice[key];
      if ((notice.state === "completed") !== (artifact !== null) ||
          (artifact !== null && (typeof artifact !== "string" || !/^sha256:[0-9a-f]{64}$/.test(artifact)))) {
        throw new ConversationClientError("Media result artifact is inconsistent", "conversation.invalid_response");
      }
    }
    if (notice.failure_code !== null && (typeof notice.failure_code !== "string" ||
        !/^[A-Za-z0-9._:-]{1,128}$/.test(notice.failure_code))) {
      throw new ConversationClientError("Media failure code is inconsistent", "conversation.invalid_response");
    }
    return Object.freeze({...message, value:Object.freeze(notice)});
  }));
}

function validateRuntimeResults(value, firstSequence, lastSequence, field) {
  if (!Array.isArray(value) || value.length < 1 || value.length > 16) throw new ConversationClientError("Runtime results exceed their bound", "conversation.invalid_response");
  let previous = firstSequence;
  return Object.freeze(value.map((raw, index) => {
    const label = `${field}.runtime_results[${index}]`, message = validateMessage(raw, label);
    if (!message || message.sequence <= previous || message.sequence > lastSequence || new TextEncoder().encode(message.content).length > 4096)
      throw new ConversationClientError("Runtime result boundary is inconsistent", "conversation.invalid_response");
    previous = message.sequence;
    let parsed;
    try {parsed = JSON.parse(message.content);} catch {throw new ConversationClientError("Runtime result is not JSON", "conversation.invalid_response");}
    // Source295: a workflow whose result couldn't be delivered says so in its chat, with a short reason.
    if (parsed && parsed.kind === "workflow.delivery") {
      const failed = exactFields(parsed, ["schema_version", "kind", "job_id", "state", "component_ids", "cleanup_required", "instruction_authority", "permissions_changed", "reason"], label);
      if (failed.schema_version !== 1 || (failed.state !== "failed" && failed.state !== "undecided" && failed.state !== "decided") || !Array.isArray(failed.component_ids) || failed.component_ids.length !== 0 ||
          failed.cleanup_required !== false || failed.instruction_authority !== false || failed.permissions_changed !== false ||
          typeof failed.job_id !== "string" || !/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(failed.job_id) ||
          typeof failed.reason !== "string" || failed.reason.length < 1 || failed.reason.length > (failed.state === "failed" ? 200 : failed.state === "decided" ? 3000 : 1024))
        throw new ConversationClientError("Workflow delivery notice is inconsistent", "conversation.invalid_response");
      return Object.freeze({...message, value: Object.freeze(failed)});
    }
    if (parsed && parsed.kind === "cli.sign_in") {
      const offer = exactFields(parsed, ["schema_version", "kind", "job_id", "state", "component_ids", "cleanup_required", "instruction_authority", "permissions_changed", "transport", "role", "already_signed_in"], label);
      const components = { codex_cli: "cli.codex", grok_cli: "cli.grok", claude_agent_sdk: "cli.claude", antigravity_cli: "cli.antigravity" };
      const expectedComponent = components[offer.transport];
      if (offer.schema_version !== 1 || offer.state !== "ready" || !expectedComponent ||
          !["worker", "reviewer"].includes(offer.role) || typeof offer.already_signed_in !== "boolean" ||
          !Array.isArray(offer.component_ids) || offer.component_ids.length !== 1 || offer.component_ids[0] !== expectedComponent ||
          offer.cleanup_required !== false || offer.instruction_authority !== false || offer.permissions_changed !== false ||
          typeof offer.job_id !== "string" || !/^cli-sign-in-[0-9a-f]{32}$/.test(offer.job_id))
        throw new ConversationClientError("CLI sign-in notice is inconsistent", "conversation.invalid_response");
      return Object.freeze({...message, value: Object.freeze(offer)});
    }
    const notice = exactFields(parsed, ["schema_version", "kind", "job_id", "state", "component_ids", "cleanup_required", "instruction_authority", "permissions_changed"], label);
    const pattern = notice.kind === "runtime.update" ? /^runtime-update-[0-9a-f]{40}$/ : /^component-setup-[0-9a-f]{40}$/;
    if (notice.schema_version !== 1 || !["runtime.update", "component.setup"].includes(notice.kind) ||
        !["completed", "failed", "cancelled", "interrupted", "deferred"].includes(notice.state) ||
        typeof notice.job_id !== "string" || !pattern.test(notice.job_id) ||
        notice.instruction_authority !== false || notice.permissions_changed !== false || typeof notice.cleanup_required !== "boolean" ||
        !Array.isArray(notice.component_ids) || notice.component_ids.length > 64 ||
        notice.component_ids.some(id => typeof id !== "string" || !/^[a-z][a-z0-9._-]{0,191}$/.test(id)))
      throw new ConversationClientError("Runtime result provenance is inconsistent", "conversation.invalid_response");
    return Object.freeze({...message, value: Object.freeze(notice)});
  }));
}

// Source309b: the follow-up suggestions a result turn saved. The server decides everything; the page shows the card
// and sends back only the suggestion's id with the message the server wrote for it.
function validateFollowUps(value, field) {
  if (!Array.isArray(value) || value.length < 1 || value.length > 4) {
    throw new ConversationClientError("Follow-up suggestions exceed their bound", "conversation.invalid_response");
  }
  return Object.freeze(value.map((raw, index) => {
    const label = `${field}.follow_ups[${index}]`;
    const row = exactFields(raw, ["suggestion_id", "reason", "summary", "state", "mode", "press_request_id",
      "press_prompt", ...(Object.hasOwn(raw ?? {}, "detail") ? ["detail"] : [])], label);
    if (typeof row.suggestion_id !== "string" || !/^fu-[0-9a-f]{40}$/.test(row.suggestion_id) ||
        !["open", "pressed", "started", "expired"].includes(row.state) ||
        ![null, "full_auto", "approval_guided"].includes(row.mode) ||
        typeof row.press_request_id !== "string" || !/^follow-up-[0-9a-f]{40}-[1-9][0-9]{0,5}$/.test(row.press_request_id) ||
        [row.reason, row.summary, row.press_prompt, row.detail ?? "x"].some((text) =>
          typeof text !== "string" || text.length < 1 || text.length > 1024)) {
      throw new ConversationClientError("Follow-up suggestion is inconsistent", "conversation.invalid_response");
    }
    return Object.freeze({ suggestionId: row.suggestion_id, reason: row.reason, summary: row.summary,
      state: row.state, mode: row.mode, pressRequestId: row.press_request_id, pressPrompt: row.press_prompt,
      detail: row.detail ?? null });
  }));
}

function validateTurn(value, index) {
  const field = `transcript.turns[${index}]`;
  const turn = exactFields(
    value,
    [
      "request_id",
      "first_sequence",
      "last_sequence",
      "submitted_at_ns",
      "status",
      "user",
      "assistant",
      "result",
      "pause",
      "failure",
      ...(Object.prototype.hasOwnProperty.call(value, "notification") ? ["notification"] : []),
      ...(Object.prototype.hasOwnProperty.call(value, "saved_work") ? ["saved_work"] : []),
      ...(Object.hasOwn(value, "media_results") ? ["media_results"] : []),
      ...(Object.hasOwn(value, "primary_changes") ? ["primary_changes"] : []),
      ...(Object.hasOwn(value, "tool_fallback") ? ["tool_fallback"] : []),
      ...(Object.hasOwn(value, "runtime_results") ? ["runtime_results"] : []),
      ...(Object.hasOwn(value, "follow_ups") ? ["follow_ups"] : [])
    ],
    field
  );
  const followUps = Object.hasOwn(turn, "follow_ups") ? validateFollowUps(turn.follow_ups, field) : [];
  if (!TURN_STATES.has(turn.status)) {
    throw new ConversationClientError(
      `${field}.status is unsupported`,
      "conversation.invalid_response"
    );
  }
  const firstSequence = requireInteger(turn.first_sequence, `${field}.first_sequence`, {
    minimum: 1
  });
  const lastSequence = requireInteger(turn.last_sequence, `${field}.last_sequence`, {
    minimum: firstSequence
  });
  const user = validateMessage(turn.user, `${field}.user`);
  const assistant = validateMessage(turn.assistant, `${field}.assistant`);
  const result = validateResult(turn.result, `${field}.result`);
  const pause = validatePause(turn.pause, `${field}.pause`);
  const failure = validateFailure(turn.failure, `${field}.failure`);
  let notification = null;
  if (Object.prototype.hasOwnProperty.call(turn, "notification")) {
    const mailboxWake = Object.hasOwn(turn.notification, "wake_id");
    const production = Object.hasOwn(turn.notification, "production_id");
    const applicationUpdate = Object.hasOwn(turn.notification, "application_update_id");
    const modelBackup = Object.hasOwn(turn.notification, "model_backup_id");
    const identityKey = mailboxWake ? "wake_id" : modelBackup ? "model_backup_id" : applicationUpdate ? "application_update_id" : production ? "production_id" : "workflow_id";
    const raw = exactFields(turn.notification,
      ["sequence", "occurred_at_ns", "content", identityKey, "status", "source",
        ...(modelBackup ? ["line"] : []),
        ...(mailboxWake ? ["message_ids", "message_count", "hop_count"] : [])],
      `${field}.notification`);
    const message = validateMessage({ sequence: raw.sequence, occurred_at_ns: raw.occurred_at_ns,
      content: raw.content }, `${field}.notification`);
    const source = exactFields(raw.source, ["stream_id", "event_id", "event_hash"], `${field}.notification.source`);
    const statuses = mailboxWake ? ["delivered"] : modelBackup ? ["carrying_on"] : applicationUpdate ? ["completed", "rolled_back"] : production ? ["awaiting_review", "speech_paused", "paused", "cleanup_required", "completed"] : ["accepted", "blocked", "cancelled"];
    if (user !== null || !statuses.includes(raw.status)) {
      throw new ConversationClientError("Notification input or outcome is inconsistent", "conversation.invalid_response");
    }
    let wakeFields = null;
    if (mailboxWake) {
      if (!Array.isArray(raw.message_ids) || raw.message_ids.length < 1 || raw.message_ids.length > 16) {
        throw new ConversationClientError("Notification wake message_ids is invalid", "conversation.invalid_response");
      }
      const messageIds = Object.freeze(raw.message_ids.map((id, idx) =>
        validateExternalIdentifier(id, `notification.message_ids[${idx}]`)));
      const messageCount = requireInteger(raw.message_count, "notification.message_count", { minimum: 1, maximum: 16 });
      if (messageCount !== messageIds.length) {
        throw new ConversationClientError("Notification wake message_count mismatch", "conversation.invalid_response");
      }
      const hopCount = requireInteger(raw.hop_count, "notification.hop_count", { minimum: 0, maximum: 32 });
      wakeFields = {
        wakeId: validateExternalIdentifier(raw.wake_id, "notification.wake_id"),
        messageIds,
        messageCount,
        hopCount
      };
    }
    notification = Object.freeze({ ...message,
      ...(mailboxWake ? wakeFields
        : modelBackup ? {modelBackupId: validateExternalIdentifier(raw.model_backup_id, "notification.model_backup_id"),
        line: requireText(raw.line, "notification.line", 1024)}
        : applicationUpdate ? {applicationUpdateId: validateExternalIdentifier(raw.application_update_id, "notification.application_update_id")}
        : production ? {productionId: validateExternalIdentifier(raw.production_id, "notification.production_id")}
        : {workflowId: validateExternalIdentifier(raw.workflow_id, "notification.workflow_id"),
          // Source323a (Part B): what this workflow's own notice says about stopped jobs, for the card to show.
          stopLines: Object.freeze(teamResultStopLines(raw.content, raw.workflow_id))}),
      status: raw.status,
      source: Object.freeze({ streamId: requireText(source.stream_id, "notification.stream_id", 1024),
        eventId: requireText(source.event_id, "notification.event_id", 256),
        eventHash: requireHash(source.event_hash, "notification.event_hash") }) });
  }
  const savedWork = Object.hasOwn(turn, "saved_work") ? validateMessage(turn.saved_work, `${field}.saved_work`) : null;
  if (Object.hasOwn(turn, "saved_work") && (savedWork === null ||
      !["failed", "cancelled"].includes(turn.status) || savedWork.sequence <= firstSequence ||
      savedWork.sequence > lastSequence || new TextEncoder().encode(savedWork.content).length > 16384)) {
    throw new ConversationClientError("Saved work receipt is inconsistent", "conversation.invalid_response");
  }
  const mediaResults = Object.hasOwn(turn, "media_results")
    ? validateMediaResults(turn.media_results, firstSequence, lastSequence, field) : [];
  if (Object.hasOwn(turn, "primary_changes") && (!Array.isArray(turn.primary_changes) || turn.primary_changes.length > 16)) {
    throw new ConversationClientError("Invalid model change notices", "conversation.invalid_response");
  }
  const primaryChanges = (turn.primary_changes ?? []).map(line => requireText(line, "primary_changes", 4096));
  const runtimeResults = Object.hasOwn(turn, "runtime_results")
    ? validateRuntimeResults(turn.runtime_results, firstSequence, lastSequence, field) : [];
  const input = notification ?? user;
  if (input === null || input.sequence !== firstSequence) {
    throw new ConversationClientError(
      `${field} user boundary is inconsistent`,
      "conversation.invalid_response"
    );
  }
  if (assistant !== null && (assistant.sequence <= input.sequence || assistant.sequence > lastSequence)) {
    throw new ConversationClientError(
      `${field} assistant boundary is inconsistent`,
      "conversation.invalid_response"
    );
  }
  const shapeIsValid =
    (turn.status === "completed" && assistant !== null && result !== null && pause === null && failure === null) ||
    (turn.status === "waiting_approval" && assistant === null && result === null && pause !== null && failure === null) ||
    (turn.status === "failed" && assistant === null && result === null && pause === null && failure !== null) ||
    (["accepted", "unresolved", "cancelled"].includes(turn.status) && assistant === null && result === null && pause === null && failure === null);
  if (!shapeIsValid) {
    throw new ConversationClientError(
      `${field} status fields are inconsistent`,
      "conversation.invalid_response"
    );
  }
  return Object.freeze({
    requestId: requireRequestId(turn.request_id, `${field}.request_id`),
    firstSequence,
    lastSequence,
    submittedAtNs: requireInteger(turn.submitted_at_ns, `${field}.submitted_at_ns`, {
      minimum: 1,
      safe: false
    }),
    status: turn.status,
    user,
    ...(notification === null ? {} : { notification }),
    ...(savedWork === null ? {} : { savedWork }),
    ...(mediaResults.length ? { mediaResults } : {}),
    ...(runtimeResults.length ? { runtimeResults } : {}),
    ...(primaryChanges.length ? { primaryChanges } : {}),
    ...(turn.tool_fallback ? {toolFallback: requireText(turn.tool_fallback, "tool_fallback", 512)} : {}),
    ...(followUps.length ? { followUps } : {}),
    assistant,
    result,
    pause,
    failure
  });
}

function requireHash(value, field) {
  if (typeof value !== "string" || !HASH.test(value)) {
    throw new ConversationClientError(
      `${field} must be lowercase SHA-256`,
      "conversation.invalid_response"
    );
  }
  return value;
}

function validateToolInvocation(value, field) {
  const invocation = exactFields(
    value,
    [
      "schema_version",
      "invocation_id",
      "operation_id",
      "workload_id",
      "workload_attempt",
      "tool_id",
      "tool_version",
      "arguments",
      "routing_receipt_sha256",
      "role_id",
      "selected_skill_ids",
      "lease_id",
      "fencing_token",
      "created_at_ns"
    ],
    field
  );
  if (invocation.schema_version !== MEDIATED_TOOL_SCHEMA_VERSION) {
    throw new ConversationClientError(
      `${field}.schema_version is unsupported`,
      "conversation.invalid_response"
    );
  }
  const argumentsValue = requireObject(invocation.arguments, `${field}.arguments`);
  let encodedArguments;
  try {
    encodedArguments = JSON.stringify(argumentsValue);
  } catch (_error) {
    encodedArguments = null;
  }
  if (
    typeof encodedArguments !== "string" ||
    new TextEncoder().encode(encodedArguments).byteLength > MAX_TOOL_ARGUMENT_BYTES
  ) {
    throw new ConversationClientError(
      `${field}.arguments exceed their bound`,
      "conversation.invalid_response"
    );
  }
  if (
    !Array.isArray(invocation.selected_skill_ids) ||
    invocation.selected_skill_ids.length > MAX_PENDING_APPROVALS
  ) {
    throw new ConversationClientError(
      `${field}.selected_skill_ids must be a bounded array`,
      "conversation.invalid_response"
    );
  }
  const selectedSkillIds = invocation.selected_skill_ids.map((item, index) =>
    validateExternalIdentifier(item, `${field}.selected_skill_ids[${index}]`)
  );
  if (new Set(selectedSkillIds).size !== selectedSkillIds.length) {
    throw new ConversationClientError(
      `${field}.selected_skill_ids must be unique`,
      "conversation.invalid_response"
    );
  }
  return Object.freeze({
    invocationId: validateExternalIdentifier(invocation.invocation_id, `${field}.invocation_id`),
    operationId: validateExternalIdentifier(invocation.operation_id, `${field}.operation_id`),
    workloadId: validateExternalIdentifier(invocation.workload_id, `${field}.workload_id`),
    workloadAttempt: requireInteger(invocation.workload_attempt, `${field}.workload_attempt`, { minimum: 1 }),
    toolId: validateExternalIdentifier(invocation.tool_id, `${field}.tool_id`),
    toolVersion: requireText(invocation.tool_version, `${field}.tool_version`, 256),
    arguments: Object.freeze(JSON.parse(encodedArguments)),
    routingReceiptSha256: requireHash(invocation.routing_receipt_sha256, `${field}.routing_receipt_sha256`),
    roleId: validateExternalIdentifier(invocation.role_id, `${field}.role_id`),
    selectedSkillIds: Object.freeze(selectedSkillIds),
    leaseId: validateExternalIdentifier(invocation.lease_id, `${field}.lease_id`),
    fencingToken: requireInteger(invocation.fencing_token, `${field}.fencing_token`, { minimum: 1 }),
    createdAtNs: requireInteger(invocation.created_at_ns, `${field}.created_at_ns`, { minimum: 1, safe: false })
  });
}

function validatePendingApproval(value, index) {
  const field = `pending approval[${index}]`;
  const pending = exactFields(
    value,
    [
      "schema_version",
      "invocation",
      "invocation_sha256",
      "definition_sha256",
      "catalog_sha256",
      "requested_at_ns",
      "request_event_hash"
    ],
    field
  );
  if (pending.schema_version !== MEDIATED_TOOL_SCHEMA_VERSION) {
    throw new ConversationClientError(
      `${field}.schema_version is unsupported`,
      "conversation.invalid_response"
    );
  }
  return Object.freeze({
    invocation: validateToolInvocation(pending.invocation, `${field}.invocation`),
    invocationSha256: requireHash(pending.invocation_sha256, `${field}.invocation_sha256`),
    definitionSha256: requireHash(pending.definition_sha256, `${field}.definition_sha256`),
    catalogSha256: requireHash(pending.catalog_sha256, `${field}.catalog_sha256`),
    requestedAtNs: requireInteger(pending.requested_at_ns, `${field}.requested_at_ns`, { minimum: 1, safe: false }),
    requestEventHash: requireHash(pending.request_event_hash, `${field}.request_event_hash`)
  });
}

function validateApprovalClosure(value, expired) {
  const present = Object.hasOwn(value, "turn_closed");
  const deferred = Object.hasOwn(value, "close_deferred");
  if (!present && !deferred) return {};
  if (!expired || typeof value.turn_closed !== "boolean" ||
      (deferred && (value.close_deferred !== "session_busy" || value.turn_closed))) {
    throw new ConversationClientError("Invalid expired-turn closure fields", "conversation.invalid_response");
  }
  return { turnClosed: value.turn_closed,
    ...(deferred ? { closeDeferred: value.close_deferred } : {}) };
}

function validatePendingApprovals(value) {
  const fields = ["operation_id", "pending"];
  if (value && Object.hasOwn(value, "approval_window")) fields.push("approval_window");
  for (const field of ["turn_closed", "close_deferred"]) {
    if (value && Object.hasOwn(value, field)) fields.push(field);
  }
  const response = exactFields(value, fields, "pending approvals");
  let window = null;
  if (Object.hasOwn(response, "approval_window")) {
    window = exactFields(response.approval_window, ["deadline_at_ms", "expired"], "approval window");
    requireInteger(window.deadline_at_ms, "approval window.deadline_at_ms");
    if (typeof window.expired !== "boolean") {
      throw new ConversationClientError("approval expiry must be boolean", "conversation.invalid_response");
    }
  }
  if (!Array.isArray(response.pending) || response.pending.length > MAX_PENDING_APPROVALS) {
    throw new ConversationClientError(
      "pending approvals exceed their bound",
      "conversation.invalid_response"
    );
  }
  return Object.freeze({
    operationId: validateExternalIdentifier(response.operation_id, "pending approvals.operation_id"),
    pending: Object.freeze(response.pending.map(validatePendingApproval)),
    deadlineAtMs: window?.deadline_at_ms ?? null,
    expired: window?.expired ?? false,
    ...validateApprovalClosure(response, window?.expired === true)
  });
}

// approve1 (A): the person's Decline ends the reviewed call unapproved; nothing ran. Then the same resume as Approve.
function validateDeclineResult(value, reviewed, resume = true) {
  const response = exactFields(value, ["receipt", "invocation", "invocation_sha256", "resume_required"],
    "decline response");
  const invocation = validateToolInvocation(response.invocation, "decline response.invocation");
  const receipt = response.receipt;
  if (
    invocation.invocationId !== reviewed.invocation.invocationId ||
    requireHash(response.invocation_sha256, "decline response.invocation_sha256") !== reviewed.invocationSha256 ||
    receipt === null || typeof receipt !== "object" || receipt.status !== "failed" ||
    receipt.error_code !== "approval_declined" || response.resume_required !== resume
  ) {
    throw new ConversationClientError("decline response differs from the reviewed call", "conversation.invalid_response");
  }
  return Object.freeze({ declined: true });
}

function validateApprovalResult(value, reviewed, resume = true, expectedPlanHash = null) {
  const response = exactFields(
    value,
    ["approval", "invocation", "invocation_sha256", "resume_required"],
    "approval response"
  );
  const invocation = validateToolInvocation(response.invocation, "approval response.invocation");
  if (
    invocation.invocationId !== reviewed.invocation.invocationId ||
    requireHash(response.invocation_sha256, "approval response.invocation_sha256") !== reviewed.invocationSha256
  ) {
    throw new ConversationClientError(
      "approval response crossed the reviewed invocation",
      "conversation.invalid_response"
    );
  }
  const approval = exactFields(
    response.approval,
    [
      "schema_version",
      "approval_id",
      "invocation_sha256",
      "approved_by",
      "granted_at_ns",
      "expires_at_ns",
      ...(expectedPlanHash === null ? [] : ["expected_plan_hash"])
    ],
    "approval response.approval"
  );
  if (
    approval.schema_version !== MEDIATED_TOOL_SCHEMA_VERSION ||
    requireHash(approval.invocation_sha256, "approval response.approval.invocation_sha256") !== reviewed.invocationSha256 ||
    response.resume_required !== resume ||
    (expectedPlanHash !== null && approval.expected_plan_hash !== expectedPlanHash)
  ) {
    throw new ConversationClientError(
      "approval response differs from the reviewed authority",
      "conversation.invalid_response"
    );
  }
  return Object.freeze({
    approvalId: validateExternalIdentifier(approval.approval_id, "approval response.approval.approval_id"),
    approvedBy: validateExternalIdentifier(approval.approved_by, "approval response.approval.approved_by"),
    grantedAtNs: requireInteger(approval.granted_at_ns, "approval response.approval.granted_at_ns", { minimum: 1, safe: false }),
    expiresAtNs: requireInteger(approval.expires_at_ns, "approval response.approval.expires_at_ns", { minimum: 1, safe: false })
  });
}

function validateApprovalStatus(value) {
  const fields = ["state", "receipt", "pending"];
  for (const field of ["turn_closed", "close_deferred"]) {
    if (value && Object.hasOwn(value, field)) fields.push(field);
  }
  const response = exactFields(value, fields, "approval status");
  return Object.freeze({
    ...validateApprovalClosure(response, response.state === "expired"),
    state: requireText(response.state, "approval status.state", 64),
    receipt: response.receipt,
    pending: response.pending
  });
}

function createApprovalId() {
  if (typeof globalThis.crypto?.randomUUID !== "function") {
    throw new ConversationClientError(
      "secure approval identities are unavailable",
      "conversation.crypto_unavailable"
    );
  }
  return `approval-${globalThis.crypto.randomUUID()}`;
}

function validateTranscript(value, capsuleId, sessionId, pageLimit) {
  const transcript = exactFields(
    value,
    [
      "schema_version",
      "capsule_id",
      "session_id",
      "stream_sequence",
      "stream_head_sha256",
      "turns",
      "has_older",
      "older_before_sequence",
      "has_newer",
      "newer_after_sequence",
      ...(value && Object.hasOwn(value, "chat_setup_message") ? ["chat_setup_message"] : []),
    ...(value && Object.hasOwn(value, "first_chat_available") ? ["first_chat_available"] : [])
    ],
    "transcript"
  );
  if (transcript.schema_version !== 1) {
    throw new ConversationClientError(
      "transcript schema version is unsupported",
      "conversation.invalid_response"
    );
  }
  if (
    validateExternalIdentifier(transcript.capsule_id, "transcript.capsule_id") !== capsuleId ||
    validateExternalIdentifier(transcript.session_id, "transcript.session_id") !== sessionId
  ) {
    throw new ConversationClientError(
      "transcript crossed conversation identity",
      "conversation.invalid_response"
    );
  }
  const streamSequence = requireInteger(
    transcript.stream_sequence,
    "transcript.stream_sequence"
  );
  nullableHash(transcript.stream_head_sha256, "transcript.stream_head_sha256");
  if ((streamSequence === 0) !== (transcript.stream_head_sha256 === null)) {
    throw new ConversationClientError(
      "transcript stream head is inconsistent",
      "conversation.invalid_response"
    );
  }
  if (!Array.isArray(transcript.turns) || transcript.turns.length > pageLimit) {
    throw new ConversationClientError(
      "transcript turns exceed the requested page",
      "conversation.invalid_response"
    );
  }
  const turns = transcript.turns.map(validateTurn);
  const requestIds = new Set();
  for (const turn of turns) {
    if (turn.lastSequence > streamSequence) {
      throw new ConversationClientError(
        "transcript turn exceeds its stream head",
        "conversation.invalid_response"
      );
    }
    if (requestIds.has(turn.requestId)) {
      throw new ConversationClientError(
        "transcript has a duplicate request identity",
        "conversation.invalid_response"
      );
    }
    requestIds.add(turn.requestId);
  }
  for (let index = 1; index < turns.length; index += 1) {
    // Correlated turns can interleave when background notices or late terminal
    // receipts arrive. Canonical input order, not disjoint event spans, is required.
    if (turns[index].firstSequence <= turns[index - 1].firstSequence) {
      throw new ConversationClientError(
        "transcript turn order is invalid",
        "conversation.invalid_response"
      );
    }
  }
  const hasOlder = requireBoolean(transcript.has_older, "transcript.has_older");
  const hasNewer = requireBoolean(transcript.has_newer, "transcript.has_newer");
  const olderBeforeSequence = transcript.older_before_sequence === null
    ? null
    : requireInteger(
      transcript.older_before_sequence,
      "transcript.older_before_sequence",
      { minimum: 1 }
    );
  const newerAfterSequence = transcript.newer_after_sequence === null
    ? null
    : requireInteger(
      transcript.newer_after_sequence,
      "transcript.newer_after_sequence",
      { minimum: 1 }
    );
  if (hasOlder !== (olderBeforeSequence !== null) || hasNewer !== (newerAfterSequence !== null)) {
    throw new ConversationClientError(
      "transcript continuation fields are inconsistent",
      "conversation.invalid_response"
    );
  }
  return Object.freeze({
    streamSequence,
    streamHeadSha256: transcript.stream_head_sha256,
    chatSetupMessage: transcript.chat_setup_message === undefined ? null : requireText(transcript.chat_setup_message, "chat_setup_message", 512),
    firstChatAvailable: transcript.first_chat_available === undefined
      ? null : requireBoolean(transcript.first_chat_available, "transcript.first_chat_available"),
    turns: Object.freeze(turns),
    hasOlder,
    olderBeforeSequence,
    hasNewer,
    newerAfterSequence
  });
}

function transcriptPath(capsuleId, { beforeSequence = null, afterSequence = null, limit }) {
  if (beforeSequence !== null && afterSequence !== null) {
    throw new TypeError("transcript cursors are mutually exclusive");
  }
  const query = new URLSearchParams({
    action: "transcript",
    capsule_id: validateExternalIdentifier(capsuleId, "capsule_id"),
    limit: String(limit)
  });
  if (beforeSequence !== null) query.set("before_sequence", String(beforeSequence));
  if (afterSequence !== null) query.set("after_sequence", String(afterSequence));
  return `${ORCHESTRATOR_PATH}?${query.toString()}`;
}

// A notification-only turn (no user message) still occupies one message slot.
function turnMessageCount(turn) {
  return (turn.user === null && !turn.notification ? 0 : 1) + (turn.assistant === null ? 0 : 1) + (turn.mediaResults?.length ?? 0) + (turn.runtimeResults?.length ?? 0);
}

function countMessages(turns) {
  return turns.reduce((count, turn) => count + turnMessageCount(turn), 0);
}

function trimNewest(turns, maximumMessages = MAX_MESSAGES) {
  const retained = [];
  let messages = 0;
  for (let index = turns.length - 1; index >= 0; index -= 1) {
    const turnMessages = turnMessageCount(turns[index]);
    if (messages + turnMessages > maximumMessages) break;
    retained.push(turns[index]);
    messages += turnMessages;
  }
  return retained.reverse();
}

function mergeTurns(left, right) {
  const byRequest = new Map();
  for (const turn of [...left, ...right]) byRequest.set(turn.requestId, turn);
  return Array.from(byRequest.values()).sort(
    (first, second) => first.firstSequence - second.firstSequence
  );
}

function createRequestId() {
  if (typeof globalThis.crypto?.randomUUID !== "function") {
    throw new ConversationClientError(
      "secure chat request identities are unavailable",
      "conversation.crypto_unavailable"
    );
  }
  return `chat-${globalThis.crypto.randomUUID()}`;
}

function abortError() {
  if (typeof DOMException === "function") return new DOMException("Aborted", "AbortError");
  const error = new Error("Aborted");
  error.name = "AbortError";
  return error;
}

function throwIfAborted(signal) {
  if (signal?.aborted) throw abortError();
}

function errorSummary(error) {
  return Object.freeze({
    code: typeof error?.code === "string" ? error.code : "conversation.request_failed",
    message: error instanceof Error ? error.message : "Conversation request failed"
  });
}

function cloneActiveTurn(turn) {
  return turn === null ? null : Object.freeze({
    requestId: turn.requestId,
    prompt: turn.prompt,
    draft: turn.draft,
    eventCount: turn.eventCount,
    observedModel: turn.observedModel,
    modelActivity: turn.modelActivity,
    finishReason: turn.finishReason,
    startedAtMs: turn.startedAtMs,
    cancelRequested: turn.cancelRequested
  });
}

function validateChatActivity(value, capsule) {
  const result = exactFields(value, [
    "schema_version", "capsule_id", "session_id", "stream_sequence", "active_requests", "delegated_work",
    ...(value && Object.hasOwn(value, "chat_setup_message") ? ["chat_setup_message"] : []),
    ...(value && Object.hasOwn(value, "first_chat_available") ? ["first_chat_available"] : [])
  ], "chat activity");
  if (
    result.schema_version !== 2 ||
    validateExternalIdentifier(result.capsule_id, "capsule_id") !== capsule.capsuleId ||
    validateExternalIdentifier(result.session_id, "session_id") !== capsule.sessionId
  ) {
    throw new ConversationClientError("chat activity identity differs", "conversation.invalid_response");
  }
  requireInteger(result.stream_sequence, "stream_sequence");
  if (!Array.isArray(result.active_requests) || result.active_requests.length > 64) {
    throw new ConversationClientError("chat activity requests exceed their bound", "conversation.invalid_response");
  }
  let previous = null;
  const requests = result.active_requests.map((value) => {
    // 5b: a running own-tools turn that holds a card in its CLI's call says so ("card": "held"),
    // and may include held_invocation_id so sequential held cards surface immediately.
    const held = value !== null && typeof value === "object" && Object.hasOwn(value, "card");
    const hasHeldInvocation = held && Object.hasOwn(value, "held_invocation_id");
    const row = exactFields(
      value,
      held
        ? (hasHeldInvocation ? ["request_id", "status", "card", "held_invocation_id"] : ["request_id", "status", "card"])
        : ["request_id", "status"],
      "active request"
    );
    const requestId = requireRequestId(row.request_id);
    if (
      (previous !== null && previous >= requestId) ||
      !["working", "stopping"].includes(row.status) ||
      (held && (row.card !== "held" || row.status !== "working"))
    ) {
      throw new ConversationClientError("chat activity requests are invalid", "conversation.invalid_response");
    }
    const heldInvocationId = hasHeldInvocation
      ? validateExternalIdentifier(row.held_invocation_id, "held_invocation_id")
      : null;
    previous = requestId;
    return Object.freeze({
      request_id: requestId,
      status: row.status,
      ...(held ? { card: "held" } : {}),
      ...(heldInvocationId !== null ? { held_invocation_id: heldInvocationId } : {})
    });
  });
  const delegated = exactFields(result.delegated_work, ["state", "workflows"], "delegated work");
  if (!["available", "unconfirmed"].includes(delegated.state) ||
      !Array.isArray(delegated.workflows) || delegated.workflows.length > 16) {
    throw new ConversationClientError("delegated work is invalid", "conversation.invalid_response");
  }
  previous = null;
  const workflows = delegated.workflows.map((value) => {
    const row = exactFields(value, ["workflow_id", "state"], "workflow");
    const workflowId = validateExternalIdentifier(row.workflow_id, "workflow_id");
    if ((previous !== null && previous >= workflowId) ||
        !["queued", "working", "returning", "finishing", "cleanup_required"].includes(row.state)) {
      throw new ConversationClientError("delegated workflows are invalid", "conversation.invalid_response");
    }
    previous = workflowId;
    return Object.freeze({ workflow_id: workflowId, state: row.state });
  });
  return {
    streamSequence: result.stream_sequence, requests: Object.freeze(requests),
    chatSetupMessage: result.chat_setup_message === undefined ? null : requireText(result.chat_setup_message, "chat_setup_message", 512),
    firstChatAvailable: result.first_chat_available === undefined
      ? null : requireBoolean(result.first_chat_available, "chat activity.first_chat_available"),
    delegatedWork: Object.freeze({ state: delegated.state, workflows: Object.freeze(workflows) })
  };
}

class ConversationHandle {
  constructor(key, capsule, sequence) {
    this.key = key;
    this.capsule = capsule;
    this.phase = "cold";
    this.turns = [];
    this.activeTurn = null;
    this.activityTurns = [];
    this.composerDraft = "";
    this.isolatedBuildDraft = null;
    this.executionPolicyDraft = null;
    this.levelPolicy = null;  // perm-levels
    this.permissionLevel = null;  // perm-levels: the level the page believes this chat is on, sent with each message
    this.workspaceTaskDraft = null;
    this.workspaceTaskDraftError = null;
    this.reviewCandidateDraft = "";
    this.qualifySavedCandidateDraft = false;
    this.hasOlder = false;
    this.olderBeforeSequence = null;
    this.streamSequence = 0;
    this.streamHeadSha256 = null;
    this.firstChatAvailable = null;
    this.chatSetupMessage = null;
    this.remoteRequests = Object.freeze([]);
    this.heldCard = null;  // 5b: the running turn's request id while its CLI's call holds a card.
    this.heldInvocationId = null;  // Issue #14: exact invocation id for sequential held cards on the same turn.
    // Wave 14 (P2-2): held cards answered here: request id -> { invocationId, answeredAtMs }. The activity read names
    // only the request, so a report of the same request inside the TTL is the answered card, not a new one.
    this.recentlyAnsweredHeld = new Map();
    this.delegatedWork = Object.freeze({ state: "unconfirmed", workflows: Object.freeze([]) });
    this.activityError = null;
    this.activityWatcher = null;
    this.error = null;
    this.hydrated = false;
    this.hot = false;
    this.releasedTurn = null;
    this.lastUsed = sequence;
    this.epoch = 0;
    this.controller = null;
    this.subscribers = new Set();
    this.publishPending = false;
    this.disposed = false;
    this.followUp = null;
    this.drainTimer = null;
    this.draftEditGen = 0;
    this.lastSendRejected = false;
  }
}

export class ConversationClient {
  constructor({
    applicationClient,
    orchestratorClient = null,
    requestIdFactory = createRequestId,
    queueMicrotaskImpl = globalThis.queueMicrotask?.bind(globalThis),
    nowImpl = Date.now,
    setTimeoutImpl = globalThis.setTimeout?.bind(globalThis),
    clearTimeoutImpl = globalThis.clearTimeout?.bind(globalThis),
    maxHandles = MAX_HANDLES,
    maxHotHandles = MAX_HOT_HANDLES
  }) {
    if (
      !applicationClient ||
      typeof applicationClient.invoke !== "function" ||
      typeof applicationClient.stream !== "function"
    ) {
      throw new TypeError("applicationClient must expose invoke() and stream()");
    }
    if (orchestratorClient === null) orchestratorClient = new OrchestratorClient(applicationClient);
    if (typeof orchestratorClient.resolveCapsule !== "function") {
      throw new TypeError("orchestratorClient must expose resolveCapsule()");
    }
    if (typeof requestIdFactory !== "function") throw new TypeError("requestIdFactory must be a function");
    if (typeof queueMicrotaskImpl !== "function") throw new TypeError("queueMicrotaskImpl must be a function");
    if (typeof nowImpl !== "function") throw new TypeError("nowImpl must be a function");
    if (typeof setTimeoutImpl !== "function" || typeof clearTimeoutImpl !== "function") {
      throw new TypeError("cancellation timers must be functions");
    }
    if (!Number.isInteger(maxHandles) || maxHandles < 1 || maxHandles > MAX_HANDLES) {
      throw new RangeError(`maxHandles must be within [1, ${MAX_HANDLES}]`);
    }
    if (!Number.isInteger(maxHotHandles) || maxHotHandles < 1 || maxHotHandles > MAX_HOT_HANDLES) {
      throw new RangeError(`maxHotHandles must be within [1, ${MAX_HOT_HANDLES}]`);
    }
    this._applicationClient = applicationClient;
    this._orchestratorClient = orchestratorClient;
    this._requestIdFactory = requestIdFactory;
    this._queueMicrotask = queueMicrotaskImpl;
    this._now = nowImpl;
    this._setTimeout = setTimeoutImpl;
    this._clearTimeout = clearTimeoutImpl;
    this._maxHandles = maxHandles;
    this._maxHotHandles = maxHotHandles;
    this._handles = new Map();
    this._sequence = 0;
    this._disposed = false;
  }

  get size() {
    return this._handles.size;
  }

  get hotSize() {
    return Array.from(this._handles.values()).filter((handle) => handle.hot).length;
  }

  handles() {
    return Object.freeze(Array.from(this._handles.values()));
  }

  _ensureLive() {
    if (this._disposed) {
      throw new ConversationClientError(
        "conversation client is disposed",
        "conversation.disposed"
      );
    }
  }

  _ensureCurrentUi() {
    if (this._applicationClient.isUiOutdated?.()) {
      throw new ConversationClientError(UI_OUTDATED_SEND_ERROR, "ui.outdated");
    }
  }

  _resolveHandle(handle) {
    if (!(handle instanceof ConversationHandle) || this._handles.get(handle.key) !== handle) {
      throw new ConversationClientError(
        "conversation handle is not registered",
        "conversation.not_found"
      );
    }
    if (handle.disposed) {
      throw new ConversationClientError(
        "conversation handle is disposed",
        "conversation.disposed"
      );
    }
    return handle;
  }

  _assertEpoch(handle, epoch) {
    this._ensureLive();
    this._resolveHandle(handle);
    if (handle.epoch !== epoch) {
      throw new ConversationClientError(
        "conversation changed before an asynchronous result completed",
        "conversation.stale_result"
      );
    }
  }

  _touch(handle) {
    handle.lastUsed = ++this._sequence;
  }

  _queueBase(handle) {
    return handle.followUp === null && handle.hydrated && !handle.chatSetupMessage &&
      handle.phase === "streaming" && handle.controller !== null &&
      handle.activeTurn !== null && handle.activeTurn.cancelRequested !== true &&
      this._heldCard(handle) === null &&
      CHAT_STATES.has(handle.capsule.status) && !handle.disposed;
  }

  queueFollowUp(handle, owner, prompt, afterIntake = [], options = {}) {
    return this.send(handle, prompt, afterIntake, {
      ...options,
      supersedeSlotId: null,
      queueIntent: true,
      queueOwner: owner,
    });
  }

  followUpAction(handle, slotId, action) {
    const selected = this._resolveHandle(handle);
    const slot = selected.followUp;
    const state = slot?.slotId === slotId ? slot.state : "absent";
    const allowed = { hold: ["queued", "held"], resume: ["held"], recover: ["held"], discard: ["held"], cancel: ["queued"] }[action];
    if (!allowed?.includes(state)) {
      throw new ConversationClientError(`follow-up cannot ${action} while ${state}`, "conversation.follow_up_state");
    }
    if (action === "recover") return this._recoverFollowUp(selected, slot, { forceDiscard: false });
    if (action === "discard") {
      selected.followUp = null;
      selected.reviewedSecretRequests?.delete(slotId);
      this._publish(selected, { immediate: true });
      return true;
    }
    if (action === "cancel") return this._recoverFollowUp(selected, slot, { forceDiscard: true });
    slot.state = action === "hold" ? "held" : "queued";
    this._scheduleDrain(selected);
    this._publish(selected, { immediate: true });
    return true;
  }

  _recoverFollowUp(handle, slot, { forceDiscard = false } = {}) {
    if (handle.followUp !== slot) return null;
    const hasDraft = Boolean(String(handle.composerDraft || "").trim());
    if (hasDraft && !forceDiscard) {
      // Preserve the queued message instead of silently discarding it when the composer already has text.
      slot.state = "held";
      this._publish(handle, { immediate: true });
      return null;
    }
    handle.followUp = null;
    handle.reviewedSecretRequests?.delete(slot.slotId);
    const recovery = slot.prep.recovery;
    if (handle.draftEditGen === slot.editGenAfter) {
      handle.isolatedBuildDraft = recovery.isolatedBuildDraft;
      handle.workspaceTaskDraft = recovery.workspaceTaskDraft;
      handle.workspaceTaskDraftError = null;
      handle.reviewCandidateDraft = recovery.reviewCandidateDraft;
      handle.qualifySavedCandidateDraft = recovery.qualifySavedCandidateDraft;
      handle.executionPolicyDraft = recovery.executionPolicyDraft;
      handle.permissionLevel = recovery.permissionLevel;
    }
    if (!hasDraft) handle.composerDraft = recovery.prompt;
    this._publish(handle, { immediate: true });
    return recovery.prompt;
  }

  _observeFollowUp(handle, canonicalTurns) {
    const slot = handle.followUp;
    if (!slot) return;
    const statusOf = (id) => canonicalTurns.find((turn) => turn.requestId === id)?.status;
    const terminal = ["completed", "failed", "cancelled"];
    if (terminal.includes(statusOf(slot.parentId))) slot.parentDone = true;
    if (slot.state !== "claimed" && slot.state !== "paused") return;
    const ownStatus = statusOf(slot.slotId);
    if (terminal.includes(ownStatus)) handle.followUp = null;
    else if (ownStatus === "waiting_approval") slot.state = "paused";
  }

  _scheduleDrain(handle) {
    if (handle.drainTimer !== null || handle.followUp?.state !== "queued") return;
    handle.drainTimer = this._setTimeout(() => {
      handle.drainTimer = null;
      this._drainFollowUp(handle);
    }, 0);
  }

  _drainFollowUp(handle) {
    const slot = handle.followUp;
    if (
      slot?.state === "queued" && !slot.parentDone && !this._disposed && !handle.disposed &&
      this._handles.get(handle.key) === handle && handle.phase === "ready" &&
      handle.activeTurn === null && handle.hydrated && !this._activityBlocked(handle) &&
      !handle.turns.some((turn) => turn.requestId === slot.parentId) &&
      !handle.remoteRequests.some((row) => row.request_id === slot.parentId)
    ) {
      /* Parent turn never reached the canonical transcript and the server is idle: recover the queued slot
         instead of leaving Send disabled behind an orphaned queued prompt. */
      this._recoverFollowUp(handle, slot);
      return;
    }
    if (
      slot?.state !== "queued" || !slot.parentDone || this._disposed || handle.disposed ||
      this._handles.get(handle.key) !== handle || handle.phase !== "ready" ||
      handle.activeTurn !== null || !handle.hydrated || this._activityBlocked(handle)
    ) return;
    const ownerLive = () => (
      handle.followUp === slot && !this._disposed && !handle.disposed &&
      this._handles.get(handle.key) === handle && handle.subscribers.has(slot.owner) &&
      (slot.isOwnerActive === null || slot.isOwnerActive() === true)
    );
    if (!ownerLive()) {
      if (!handle.subscribers.has(slot.owner)) this._recoverFollowUp(handle, slot);
      return;
    }
    slot.state = "claimed";
    const beforePost = () => {
      if (ownerLive() && handle.activeTurn?.cancelRequested !== true) return true;
      this._recoverFollowUp(handle, slot);
      return false;
    };
    const onDefiniteRejection = () => {
      this._recoverFollowUp(handle, slot);
    };
    this._commitSend(handle, slot.prep, { beforePost, onDefiniteRejection }).catch(() => {
      /* Issue #18: if _commitSend failed before the server persisted slot.slotId (network drop, 5xx,
         timeout, or pre-dispatch error), recover the claimed slot instead of wedging Send/Queue. */
      if (
        handle.followUp === slot &&
        slot.state === "claimed" &&
        !handle.turns.some((turn) => turn.requestId === slot.slotId) &&
        !handle.remoteRequests.some((row) => row.request_id === slot.slotId)
      ) {
        this._recoverFollowUp(handle, slot);
      }
    });
  }

  _activityBlocked(handle) {
    return Boolean(
      handle.activityWatcher?.references > 0 &&
      handle.subscribers.size > 0 &&
      (
        handle.activityWatcher.checking ||
        handle.activityError !== null ||
        handle.remoteRequests.length > 0
      )
    );
  }

  _cancellableNotification(handle) {
    if (handle.activeTurn !== null || BUSY_PHASES.has(handle.phase) ||
        handle.phase === "waiting_approval") return null;
    return handle.turns.findLast((turn) => turn.notification?.status === "accepted" &&
      ["accepted", "unresolved"].includes(turn.status)) ?? null;
  }

  // stuckfix1: a turn a restart cut (started, no saved end: the server says unresolved) that no live handler owns.
  // Stop closes it through cancel_chat; Send comes back when the closed turn is read.
  // cardfix1: while a turn's stream is open, the activity read keeps its normal pace. When the host does not list the
  // request, the saved turn decides: paused on a new card, or ended, means the host's handler is done, so the page lets
  // that stream go and reads the saved turn, and a paused turn reaches "waiting_approval" with its card. Still running,
  // not saved yet, or still on the card this resume answered: the stream stays.
  _watchOpenStream(selected, requestId, controller) {
    let timer = null;
    let stopped = false;
    let polling = false;
    let wakeRequested = false;
    const answeredPause = selected.turns.find((turn) => turn.requestId === requestId)?.pause?.pauseId ?? null;
    const live = () => !stopped && !controller.signal.aborted && !selected.disposed &&
      this._handles.get(selected.key) === selected && selected.controller === controller &&
      selected.activeTurn?.requestId === requestId && selected.activeTurn.cancelRequested !== true;
    const tick = async () => {
      timer = null;
      if (!live()) return;
      polling = true;
      try {
        const activity = validateChatActivity(await this._applicationClient.invoke(
          `${ORCHESTRATOR_PATH}?action=chat_work_activity&capsule_id=${encodeURIComponent(selected.capsule.capsuleId)}`,
          { method: "GET", timeoutMs: 10000, signal: controller.signal, poll: true }
        ), selected.capsule);
        if (!live()) return;
        const heldRow = activity.requests.find((row) => row.request_id === requestId && row.card === "held") ?? null;
        const held = this._freshHeld(selected, heldRow ? requestId : null, heldRow?.held_invocation_id ?? null);
        const heldInvocationId = held !== null ? (heldRow?.held_invocation_id ?? null) : null;
        if (selected.heldCard !== held || selected.heldInvocationId !== heldInvocationId) {
          selected.heldCard = held;
          selected.heldInvocationId = heldInvocationId;
          this._publish(selected, { immediate: true });
        }
        if (!activity.requests.some((row) => row.request_id === requestId)) {
          const page = await this._readTranscript(selected, { limit: 4, timeoutMs: 10000 }, controller.signal);
          if (!live()) return;
          const saved = page.turns.find((turn) => turn.requestId === requestId);
          if (saved && (["completed", "failed", "cancelled"].includes(saved.status) ||
              (saved.status === "waiting_approval" && saved.pause?.pauseId !== answeredPause))) {
            this._releaseOpenStream(selected, requestId, controller);
            return;
          }
        }
      } catch (_error) {
        // A failed read proves nothing: the stream and its own error paths stay in charge.
      } finally {
        polling = false;
        if (live()) {
          const quick = wakeRequested || selected.recentlyAnsweredHeld.size > 0;
          wakeRequested = false;
          timer = this._setTimeout(tick, quick ? ANSWERED_HELD_POLL_MS : STREAM_WATCH_MS);
        }
      }
    };
    const watcher = {
      wake: () => {
        if (!live()) return;
        if (polling) {
          wakeRequested = true;
          return;
        }
        if (timer !== null) this._clearTimeout(timer);
        timer = this._setTimeout(tick, ANSWERED_HELD_POLL_MS);
      },
      stop: () => {
        stopped = true;
        if (timer !== null) this._clearTimeout(timer);
        timer = null;
        if (selected._streamWatcher === watcher) selected._streamWatcher = null;
      }
    };
    selected._streamWatcher = watcher;
    timer = this._setTimeout(tick, STREAM_WATCH_MS);
    return watcher;
  }

  _releaseOpenStream(selected, requestId, controller) {
    selected.releasedTurn = requestId;
    selected.epoch += 1;
    selected.activeTurn = null;
    selected.controller = null;
    controller.abort();
    this._finishActivity(selected, "unconfirmed");
    selected.phase = "reconciling";
    this._publish(selected, { immediate: true });
    void this._reconcileAfterTurn(selected, requestId);
  }

  _cancellableCutTurn(handle) {
    if (handle.phase !== "unresolved" || handle.activeTurn !== null || handle.activityError !== null ||
        handle.remoteRequests.length > 0 || handle.activityWatcher?.checking) return null;
    const turn = handle.turns.at(-1);
    return turn?.status === "unresolved" ? turn : null;
  }

  _cancellableRemoteRequest(handle) {
    if (handle.activeTurn !== null || BUSY_PHASES.has(handle.phase) ||
        handle.phase === "waiting_approval" || handle.activityError !== null ||
        handle.remoteRequests.length !== 1) return null;
    const request = handle.remoteRequests[0];
    return request.status === "working" ? request : null;
  }

  _snapshot(handle) {
    const retainedMessages = countMessages(handle.turns);
    const activityBlocked = this._activityBlocked(handle);
    let phase = handle.phase;
    if (activityBlocked && !BUSY_PHASES.has(phase) && phase !== "waiting_approval" && handle.activeTurn === null) {
      if (handle.activityWatcher?.checking) phase = "checking_activity";
      else if (handle.activityError !== null) phase = "activity_unavailable";
      else if (handle.remoteRequests.length > 0) {
        phase = handle.remoteRequests.every((row) => row.status === "stopping")
          ? "stopping" : "working";
      }
    }
    return Object.freeze({
      key: handle.key,
      capsule: handle.capsule,
      phase,
      // 5b: shown for the open stream this page holds, or a held card on a remote/refreshed view,
      // and never while a Stop is asked.
      heldCard: this._heldCard(handle),
      heldInvocationId: this._heldInvocationId(handle),
      remoteRequests: handle.remoteRequests,
      delegatedWork: handle.delegatedWork,
      activityError: handle.activityError,
      turns: Object.freeze(handle.turns.slice()),
      activeTurn: cloneActiveTurn(handle.activeTurn),
      composerDraft: handle.composerDraft,
      isolatedBuildDraft: handle.isolatedBuildDraft,
      executionPolicyDraft: handle.executionPolicyDraft,
      workspaceTaskDraft: handle.workspaceTaskDraft,
      workspaceTaskDraftError: handle.workspaceTaskDraftError,
      reviewCandidateDraft: handle.reviewCandidateDraft,
      qualifySavedCandidateDraft: handle.qualifySavedCandidateDraft,
      activityTurns: Object.freeze(handle.activityTurns.map((turn) => Object.freeze({
        ...turn, entries: Object.freeze(turn.entries.slice())
      }))),
      messageCount: retainedMessages + (handle.activeTurn === null ? 0 : 2),
      hasOlder: handle.hasOlder,
      canLoadOlder:
        handle.hasOlder &&
        retainedMessages <= MAX_MESSAGES - 2 &&
        !BUSY_PHASES.has(handle.phase) &&
        !activityBlocked,
      streamSequence: handle.streamSequence,
      streamHeadSha256: handle.streamHeadSha256,
      firstChatAvailable: handle.firstChatAvailable === true,
      chatSetupMessage: handle.chatSetupMessage,
      error: handle.error,
      sendAllowed:
        !handle.chatSetupMessage && handle.hydrated &&
        // approve1 (C): a new message while a card waits is taken; the server declines that card as superseded.
        (handle.phase === "ready" || (handle.phase === "waiting_approval" && handle.activeTurn === null)) &&
        !activityBlocked && (handle.followUp === null || handle.followUp.state === "paused" ||
          (handle.phase === "waiting_approval" && handle.followUp.state !== "claimed")) &&
        CHAT_STATES.has(handle.capsule.status),
      queueAllowed: this._queueBase(handle),
      lastSendRejected: handle.lastSendRejected === true,
      followUp: handle.followUp && Object.freeze({
        slotId: handle.followUp.slotId,
        state: handle.followUp.state,
        prompt: handle.followUp.prep.recovery.prompt,
      }),
      stopAllowed:
        handle.phase === "streaming" ||
        handle.phase === "waiting_approval" ||
        this._cancellableNotification(handle) !== null ||
        this._cancellableCutTurn(handle) !== null ||
        this._cancellableRemoteRequest(handle) !== null,
      retained: handle.hydrated,
      hot: handle.hot
    });
  }

  state(handle) {
    return this._snapshot(this._resolveHandle(handle));
  }

  setDraft(handle, text) {
    const selected = this._resolveHandle(handle);
    if (typeof text !== "string" || text.length > MAX_PROMPT_BYTES) {
      throw new RangeError("conversation draft exceeds its character bound");
    }
    selected.composerDraft = text;
  }

  setExecutionMode(handle, mode, maxEffects = 32, allowPublicResearch = false, browserOrigins = []) {
    const selected = this._resolveHandle(handle);
    if (!["approval_guided", "full_auto"].includes(mode) ||
        !Number.isInteger(maxEffects) || maxEffects < 1 || maxEffects > 128) {
      throw new RangeError("Choose an execution mode and an automatic action limit from 1 to 128");
    }
    if (typeof allowPublicResearch !== "boolean" || (allowPublicResearch && mode !== "full_auto")) {
      throw new RangeError("Public research requires Full auto and an explicit checkbox choice");
    }
    if (!Array.isArray(browserOrigins) || browserOrigins.length > 4 ||
        new Set(browserOrigins).size !== browserOrigins.length ||
        browserOrigins.some(value => {
          try {
            const url = new URL(value);
            return !["http:", "https:"].includes(url.protocol) || url.username || url.password ||
              url.pathname !== "/" || url.search || url.hash ||
              !(url.hostname === "[::1]" || /^127(?:\.\d{1,3}){3}$/.test(url.hostname));
          } catch { return true; }
        }) || (browserOrigins.length && mode !== "full_auto")) {
      throw new RangeError("Allow up to four local preview addresses, such as http://127.0.0.1:8000.");
    }
    selected.executionPolicyDraft = mode === "full_auto" ? Object.freeze({ mode, max_effects: maxEffects,
      ...(allowPublicResearch ? { allow_public_research: true } : {}),
      ...(browserOrigins.length ? { browser_origins: [...browserOrigins] } : {}) }) : null;
    selected.draftEditGen += 1;
    saveStandingMode(selected.capsule.capsuleId, selected.executionPolicyDraft);
    this._publish(selected, { immediate: true });
  }

  // perm-levels: this orchestrator has a permission level saved on the server (null: none, as before). The server sets
  // each message's mode from the level, so the page sends the action limit (and, on the automatic levels, research and
  // preview choices) in a Full auto carrier; the browser's own standing mode is dropped.
  usePermissionLevel(handle, level, maxEffects = 32, allowPublicResearch = false, browserOrigins = []) {
    const selected = this._resolveHandle(handle);
    if (level === null) {
      if (selected.levelPolicy) { selected.levelPolicy = null; selected.executionPolicyDraft = readStandingMode(selected.capsule.capsuleId); }
      selected.permissionLevel = null;
      selected.draftEditGen += 1;
      this._publish(selected, { immediate: true });
      return;
    }
    if (!PERMISSION_LEVELS.some(([value]) => value === level)) throw new RangeError("Choose a permission level");
    const automatic = level === "ask_risky" || level === "full_auto";
    this.setExecutionMode(handle, "full_auto", maxEffects, automatic && allowPublicResearch, automatic ? browserOrigins : []);
    saveStandingMode(selected.capsule.capsuleId, null);
    selected.levelPolicy = Object.freeze({ mode: "full_auto", max_effects: maxEffects });
    // Sent with each message: the server refuses it when the chat's level is no longer this one, rather than take
    // the carrier for a real Full auto request.
    selected.permissionLevel = level;
  }

  // perm-levels: this orchestrator's saved level (its own, else the level for new orchestrators), or null when none
  // is saved; read from the saved settings.
  async readPermissionLevel(handle) {
    const selected = this._resolveHandle(handle);
    const status = await this._applicationClient.invoke("/models/fleet", { method: "POST",
      body: { action: "endpoints.status" }, readOnly: true, timeoutMs: 15000 });
    const settings = status?.harness?.saved?.settings ?? {};
    const level = settings.orchestrator_levels?.[selected.capsule.capsuleId] ?? settings.orchestrator_level_default;
    return PERMISSION_LEVELS.some(([value]) => value === level) ? level : null;
  }

  // perm-levels: save this orchestrator's level (the saved settings read, then saved at that revision).
  async savePermissionLevel(handle, level) {
    const selected = this._resolveHandle(handle);
    if (!PERMISSION_LEVELS.some(([value]) => value === level)) throw new RangeError("Choose a permission level");
    if (typeof globalThis.crypto?.randomUUID !== "function") throw new Error("Secure browser command identities are unavailable");
    const status = await this._applicationClient.invoke("/models/fleet", { method: "POST",
      body: { action: "endpoints.status" }, readOnly: true, timeoutMs: 15000 });
    const saved = status?.harness?.saved;
    if (!saved || !Number.isInteger(saved.revision)) throw new Error("the saved settings could not be read");
    const settings = structuredClone(saved.settings ?? {});
    settings.orchestrator_levels = { ...(settings.orchestrator_levels ?? {}), [selected.capsule.capsuleId]: level };
    const result = await this._applicationClient.invoke("/models/fleet", { method: "POST", readOnly: false, timeoutMs: 15000,
      body: { action: "endpoints.harness_save", settings, expected_revision: saved.revision,
        command_id: `harness-settings-${globalThis.crypto.randomUUID()}` } });
    if (result?.saved?.revision !== saved.revision + 1) throw new Error("the save was not confirmed");
    return level;
  }

  async unrestrictedBrowserStatus() {
    const status = await this._applicationClient.invoke("/models/fleet", { method: "POST",
      body: { action: "endpoints.status" }, readOnly: true, timeoutMs: 15000 });
    const saved = status?.harness?.saved;
    if (!saved || !Number.isInteger(saved.revision)) throw new Error("the saved settings could not be read");
    return { enabled: saved.settings?.unrestricted_browser === true, revision: saved.revision };
  }

  async saveUnrestrictedBrowser(enabled) {
    if (typeof enabled !== "boolean") throw new RangeError("enabled must be a boolean");
    if (typeof globalThis.crypto?.randomUUID !== "function") throw new Error("Secure browser command identities are unavailable");
    const status = await this._applicationClient.invoke("/models/fleet", { method: "POST",
      body: { action: "endpoints.status" }, readOnly: true, timeoutMs: 15000 });
    const saved = status?.harness?.saved;
    if (!saved || !Number.isInteger(saved.revision)) throw new Error("the saved settings could not be read");
    const settings = structuredClone(saved.settings ?? {});
    if (enabled) settings.unrestricted_browser = true;
    else delete settings.unrestricted_browser;
    const result = await this._applicationClient.invoke("/models/fleet", { method: "POST", readOnly: false, timeoutMs: 15000,
      body: { action: "endpoints.harness_save", settings, expected_revision: saved.revision,
        command_id: `harness-settings-${globalThis.crypto.randomUUID()}` } });
    if (result?.saved?.revision !== saved.revision + 1) throw new Error("the save was not confirmed");
    return enabled;
  }

  setIsolatedBuildDraft(handle, maximum) {
    const selected = this._resolveHandle(handle);
    if (maximum !== null && (!Number.isInteger(maximum) || maximum < 0 || maximum > 8)) {
      throw new RangeError("candidate limit must be an integer between 0 and 8");
    }
    selected.isolatedBuildDraft = maximum;  // Workspace edits and builds can share one message (Source133).
    selected.draftEditGen += 1;
  }

  setWorkspaceTaskDraft(handle, value) {
    const selected = this._resolveHandle(handle);
    selected.workspaceTaskDraft = null;
    selected.workspaceTaskDraftError = null;
    selected.draftEditGen += 1;
    try { selected.workspaceTaskDraft = copyWorkspaceTaskDraft(value); }
    catch (error) { selected.workspaceTaskDraftError = error.message; throw error; }
  }

  async executionGrantStatus(handle, beforeSequence = null, {stopsOnly = false} = {}) {
    const selected = this._resolveHandle(handle);
    if (beforeSequence !== null && (!Number.isSafeInteger(beforeSequence) || beforeSequence < 1)) throw new TypeError('Invalid execution cursor.');
    const params = [
      'action=execution_grants',
      `capsule_id=${encodeURIComponent(selected.capsule.capsuleId)}`,
    ];
    if (beforeSequence !== null) params.push(`before_sequence=${beforeSequence}`);
    if (stopsOnly) params.push('stops_only=true');
    const result = await this._applicationClient.invoke(`${ORCHESTRATOR_PATH}?${params.join('&')}`, {timeoutMs: stopsOnly ? 10000 : 25000});
    if (!result || result.capsule_id !== selected.capsule.capsuleId || !Array.isArray(result.grants) || result.grants.length > 16 ||
        !(result.next_before_sequence === null || Number.isSafeInteger(result.next_before_sequence) && result.next_before_sequence > 0)) {
      throw new ConversationClientError('Invalid execution permission status', 'conversation.invalid_response');
    }
    const seen = new Set();
    for (const grant of result.grants) {
      requireRequestId(grant?.request_id, 'request_id');
      if (seen.has(grant.request_id) || !['active','revoked','expired','exhausted','guided'].includes(grant.state) ||
          !Number.isInteger(grant.max_effects) || grant.max_effects < 0 || grant.max_effects > 128 ||
          !Number.isInteger(grant.effects_used) || grant.effects_used < 0 || grant.effects_used > grant.max_effects ||
          !Number.isSafeInteger(grant.expires_at_ms) || grant.expires_at_ms < 1) {
        throw new ConversationClientError('Invalid execution permission receipt', 'conversation.invalid_response');
      }
      seen.add(grant.request_id);
    }
    return result;
  }

  async fullAutoStopsStatus(handle) {
    return this.executionGrantStatus(handle, null, {stopsOnly: true});
  }

  async revokeExecutionGrant(handle, requestId) {
    const selected = this._resolveHandle(handle);
    requireRequestId(requestId, 'request_id');
    const result = await this._applicationClient.invoke(CHAT_PATH, {method:'POST', timeoutMs:10000,
      body:{action:'revoke_execution', capsule_id:selected.capsule.capsuleId, request_id:requestId}});
    if (result?.revoked !== true || result.capsule_id !== selected.capsule.capsuleId || result.request_id !== requestId) {
      throw new ConversationClientError('Execution revocation is unconfirmed', 'conversation.invalid_response');
    }
    return result;
  }

  async standingGrantStatus(handle, {includeInactive = false} = {}) {
    const selected = this._resolveHandle(handle);
    const result = await this._applicationClient.invoke(CHAT_PATH, {method:'POST', timeoutMs:25000,
      body:{action:'standing_grants', capsule_id:selected.capsule.capsuleId, include_inactive:Boolean(includeInactive)}});
    if (!result || result.capsule_id !== selected.capsule.capsuleId || !Array.isArray(result.grants)) {
      throw new ConversationClientError('Invalid standing autonomy status', 'conversation.invalid_response');
    }
    return result;
  }

  async grantStandingAutonomy(handle, options = {}) {
    const selected = this._resolveHandle(handle);
    const body = {action:'grant_standing', capsule_id:selected.capsule.capsuleId};
    if (options.maxDailyEffects !== undefined) body.max_daily_effects = options.maxDailyEffects;
    if (options.maxEffectsPerWake !== undefined) body.max_effects_per_wake = options.maxEffectsPerWake;
    if (options.lifetimeSeconds !== undefined) body.lifetime_seconds = options.lifetimeSeconds;
    if (options.allowedTriggerKinds !== undefined) body.allowed_trigger_kinds = options.allowedTriggerKinds;
    if (options.note !== undefined) body.note = options.note;
    if (options.commandId !== undefined) body.command_id = options.commandId;
    const result = await this._applicationClient.invoke(CHAT_PATH, {method:'POST', timeoutMs:10000, body});
    if (!result || result.capsule_id !== selected.capsule.capsuleId || typeof result.grant_id !== 'string') {
      throw new ConversationClientError('Standing autonomy grant is unconfirmed', 'conversation.invalid_response');
    }
    return result;
  }

  async revokeStandingAutonomy(handle, grantId, reason = 'operator_revoked') {
    const selected = this._resolveHandle(handle);
    if (typeof grantId !== 'string' || !grantId) throw new TypeError('Invalid standing grant id.');
    const result = await this._applicationClient.invoke(CHAT_PATH, {method:'POST', timeoutMs:10000,
      body:{action:'revoke_standing', capsule_id:selected.capsule.capsuleId, grant_id:grantId, reason}});
    if (!result || result.capsule_id !== selected.capsule.capsuleId || result.grant_id !== grantId) {
      throw new ConversationClientError('Standing autonomy revocation is unconfirmed', 'conversation.invalid_response');
    }
    return result;
  }

  async workspaceTaskStatus(handle, beforeSequence = null) {
    const selected = this._resolveHandle(handle);
    if (beforeSequence !== null && (!Number.isSafeInteger(beforeSequence) || beforeSequence < 1)) throw new TypeError('Invalid permission cursor.');
    const result = await this._applicationClient.invoke(`${ORCHESTRATOR_PATH}?action=workspace_tasks&capsule_id=${encodeURIComponent(selected.capsule.capsuleId)}${beforeSequence === null ? '' : `&before_sequence=${beforeSequence}`}`, {timeoutMs:10000});
    return validateWorkspaceTaskStatus(result, selected.capsule.capsuleId);
  }

  async revokeWorkspaceTask(handle, requestId) {
    const selected = this._resolveHandle(handle);
    requireRequestId(requestId, 'request_id');
    const result = await this._applicationClient.invoke(CHAT_PATH, {method:'POST', timeoutMs:10000,
      body:{action:'revoke_workspace_task', capsule_id:selected.capsule.capsuleId, request_id:requestId}});
    if (result?.revoked !== true || result.capsule_id !== selected.capsule.capsuleId || result.request_id !== requestId) {
      throw new ConversationClientError('Workspace revocation is unconfirmed', 'conversation.invalid_response');
    }
    return result;
  }

  setReviewCandidateDraft(handle, text) {
    const selected = this._resolveHandle(handle);
    if (typeof text !== "string" || text.length > 2048) throw new RangeError("saved candidate draft exceeds 2 KB");
    selected.reviewCandidateDraft = text;
    selected.draftEditGen += 1;
  }

  setQualifySavedCandidateDraft(handle, enabled) {
    const selected = this._resolveHandle(handle);
    if (typeof enabled !== "boolean") throw new TypeError("saved qualification permission must be boolean");
    selected.qualifySavedCandidateDraft = enabled;
    selected.draftEditGen += 1;
  }

  _publishNow(handle) {
    if (handle.disposed) return;
    handle.publishPending = false;
    const snapshot = this._snapshot(handle);
    for (const subscriber of Array.from(handle.subscribers)) {
      try {
        subscriber(snapshot);
      } catch (_error) {
        // One view cannot prevent other views or the stream owner from advancing.
      }
    }
  }

  _publish(handle, { immediate = false } = {}) {
    if (handle.disposed) return;
    if (immediate) {
      this._publishNow(handle);
      return;
    }
    if (handle.publishPending) return;
    handle.publishPending = true;
    this._queueMicrotask(() => this._publishNow(handle));
  }

  subscribe(handle, subscriber) {
    this._ensureLive();
    const selected = this._resolveHandle(handle);
    if (typeof subscriber !== "function") throw new TypeError("subscriber must be a function");
    selected.subscribers.add(subscriber);
    this._scheduleActivity(selected, selected.activityWatcher, 0);
    subscriber(this._snapshot(selected));
    let subscribed = true;
    return () => {
      if (!subscribed) return false;
      subscribed = false;
      selected.subscribers.delete(subscriber);
      const slot = selected.followUp;
      if (slot?.owner === subscriber) {
        slot.owner = null;
        slot.isOwnerActive = null;
        if (slot.state === "queued") this._recoverFollowUp(selected, slot);
      }
      if (selected.subscribers.size === 0) this._pauseActivity(selected);
      return true;
    };
  }

  /**
   * Opt in while a subscribed view is mounted and visible. Each caller owns an
   * idempotent cleanup; callers share one readonly poller. No DOM is consulted.
   * Snapshots expose frozen remoteRequests ({request_id, status}) and a separate
   * activityError. Remote work never acquires local stream or Stop ownership.
   */
  watchActivity(handle) {
    this._ensureLive();
    const selected = this._resolveHandle(handle);
    let watcher = selected.activityWatcher;
    if (watcher === null) {
      watcher = {
        references: 0, timer: null, controller: null, running: false,
        token: 0, checking: true, needsReconciliation: true,
        failures: 0, reconciliation: null
      };
      selected.activityWatcher = watcher;
    }
    if (watcher.references === 0) {
      watcher.checking = true;
      watcher.needsReconciliation = true;
    }
    watcher.references += 1;
    this._scheduleActivity(selected, watcher, 0);
    this._publish(selected, { immediate: true });
    let watching = true;
    return () => {
      if (!watching) return false;
      watching = false;
      watcher.references -= 1;
      if (watcher.references === 0) {
        this._pauseActivity(selected);
        this._publish(selected, { immediate: true });
      }
      return true;
    };
  }

  _activityEligible(handle, watcher) {
    return Boolean(
      watcher && handle.activityWatcher === watcher &&
      !this._disposed && !handle.disposed &&
      this._handles.get(handle.key) === handle &&
      watcher.references > 0 && handle.subscribers.size > 0 && handle.hot
    );
  }

  _pauseActivity(handle) {
    const watcher = handle.activityWatcher;
    if (!watcher) return;
    if (watcher.timer !== null) {
      this._clearTimeout(watcher.timer);
      watcher.timer = null;
    }
    watcher.token += 1;
    handle.delegatedWork = Object.freeze({ ...handle.delegatedWork, state: "unconfirmed" });
    watcher.controller?.abort();
    const reconciliation = watcher.reconciliation;
    if (
      reconciliation && handle.epoch === reconciliation.epoch &&
      handle.phase === "reconciling" && handle.activeTurn === null
    ) {
      handle.phase = reconciliation.previousPhase;
    }
    watcher.reconciliation = null;
    watcher.checking = true;
    watcher.needsReconciliation = true;
    // Keep running set until the aborted read settles, including across resumes.
  }

  _scheduleActivity(handle, watcher, delay) {
    if (
      !this._activityEligible(handle, watcher) ||
      watcher.running || watcher.timer !== null || watcher.suspensions > 0
    ) return;
    watcher.timer = this._setTimeout(() => {
      watcher.timer = null;
      void this._pollActivity(handle, watcher).catch(() => {
        // Poll failures are reported separately from local conversation errors.
      });
    }, delay);
  }

  _suspendActivity(handle) {
    const watcher = handle.activityWatcher;
    if (!watcher) return () => {};
    watcher.suspensions = (watcher.suspensions ?? 0) + 1;
    this._pauseActivity(handle);
    let released = false;
    return () => {
      if (released) return;
      released = true;
      watcher.suspensions -= 1;
      this._scheduleActivity(handle, watcher, 0);
    };
  }

  async _pollActivity(handle, watcher) {
    if (!this._activityEligible(handle, watcher) || watcher.running) return;
    if (BUSY_PHASES.has(handle.phase) || handle.activeTurn !== null) {
      this._scheduleActivity(handle, watcher, 5000);
      return;
    }
    watcher.running = true;
    const controller = new AbortController();
    watcher.controller = controller;
    const token = ++watcher.token;
    let epoch = handle.epoch;
    const current = () => (
      this._activityEligible(handle, watcher) &&
      watcher.token === token && watcher.controller === controller &&
      !controller.signal.aborted && handle.epoch === epoch &&
      handle.activeTurn === null
    );
    const assertCurrent = () => {
      if (!current()) {
        throw new ConversationClientError("activity read was superseded", "conversation.stale_result");
      }
    };
    try {
      const result = await this._applicationClient.invoke(
        `${ORCHESTRATOR_PATH}?action=chat_work_activity&capsule_id=${encodeURIComponent(handle.capsule.capsuleId)}`,
        { method: "GET", timeoutMs: 10000, signal: controller.signal, poll: true }
      );
      assertCurrent();
      const activity = validateChatActivity(result, handle.capsule);
      handle.firstChatAvailable = activity.firstChatAvailable;
      handle.chatSetupMessage = activity.chatSetupMessage;
      // Wave 14 (P2-2) + Issue #14: suppress stale echoes of the same answered invocation inside TTL,
      // while surfacing any new sequential held invocation immediately.
      const reportedRow = activity.requests.find((row) => row.card === "held" && row.status === "working") ?? null;
      const reportedHeld = reportedRow?.request_id ?? null;
      const shownHeld = this._freshHeld(handle, reportedHeld, reportedRow?.held_invocation_id ?? null);
      const shownHeldInvocationId = shownHeld !== null ? (reportedRow?.held_invocation_id ?? null) : null;
      const requests = shownHeld === reportedHeld ? activity.requests : Object.freeze(activity.requests.map((row) => (
        row.request_id === reportedHeld && row.card === "held"
          ? Object.freeze({ request_id: row.request_id, status: row.status }) : row)));
      const changed = requests.length !== handle.remoteRequests.length ||
        requests.some((row, index) => (
          row.request_id !== handle.remoteRequests[index]?.request_id ||
          row.status !== handle.remoteRequests[index]?.status ||
          row.card !== handle.remoteRequests[index]?.card ||
          row.held_invocation_id !== handle.remoteRequests[index]?.held_invocation_id
        ));
      if (
        watcher.needsReconciliation || changed ||
        activity.streamSequence !== handle.streamSequence
      ) {
        watcher.needsReconciliation = true;
        watcher.checking = true;
        epoch = handle.epoch + 1;
        watcher.reconciliation = { epoch, previousPhase: handle.phase };
        await this._hydrateTail(handle, {
          signal: controller.signal, reconcile: true, activityGuard: assertCurrent
        });
        assertCurrent();
        watcher.reconciliation = null;
      }
      // An empty active list is used only after any required canonical refresh.
      handle.remoteRequests = requests;
      handle.heldCard = shownHeld;
      handle.heldInvocationId = shownHeldInvocationId;
      handle.delegatedWork = activity.delegatedWork;
      handle.activityError = null;
      watcher.checking = false;
      watcher.needsReconciliation = false;
      watcher.failures = 0;
      this._scheduleDrain(handle);
      this._publish(handle, { immediate: true });
    } catch (error) {
      if (current()) {
        const reconciliation = watcher.reconciliation;
        if (reconciliation && handle.phase === "reconciling") {
          handle.phase = reconciliation.previousPhase;
        }
        handle.delegatedWork = Object.freeze({ ...handle.delegatedWork, state: "unconfirmed" });
        handle.activityError = Object.freeze({ ...errorSummary(error) });
        watcher.checking = false;
        watcher.needsReconciliation = true;
        watcher.failures = Math.min(watcher.failures + 1, 3);
        this._publish(handle, { immediate: true });
      }
    } finally {
      if (watcher.token === token) {
        watcher.reconciliation = null;
        if (handle.epoch !== epoch) {
          watcher.checking = true;
          watcher.needsReconciliation = true;
          this._publish(handle);
        }
      }
      if (watcher.controller === controller) watcher.controller = null;
      watcher.running = false;
      const nextDelayMs = watcher.failures === 0 && handle.recentlyAnsweredHeld.size > 0
        ? ANSWERED_HELD_POLL_MS
        : Math.min(30000, 5000 * (2 ** watcher.failures));
      this._scheduleActivity(handle, watcher, nextDelayMs);
    }
  }

  _makeHandleRoom() {
    if (this._handles.size < this._maxHandles) return;
    const candidate = Array.from(this._handles.values())
      .filter((handle) => handle.subscribers.size === 0 && !LIVE_PHASES.has(handle.phase) && handle.followUp === null
        && !handle.composerDraft && (handle.executionPolicyDraft === null || Object.keys(handle.executionPolicyDraft).length === 2) && !handle.workspaceTaskDraft?.enabled && !handle.workspaceTaskDraft?.paths && handle.isolatedBuildDraft === null && !handle.reviewCandidateDraft && !handle.qualifySavedCandidateDraft)
      .sort((left, right) => left.lastUsed - right.lastUsed || left.key.localeCompare(right.key))[0];
    if (!candidate) throw new ConversationCapacityError("all conversation handles are active");
    this._disposeHandle(candidate);
  }

  _makeHot(handle) {
    if (handle.hot) return;
    const hot = Array.from(this._handles.values()).filter((item) => item.hot);
    if (hot.length >= this._maxHotHandles) {
      const hidden = hot.filter((item) => item !== handle && item.subscribers.size === 0);
      const oldest = (left, right) => left.lastUsed - right.lastUsed || left.key.localeCompare(right.key);
      // A running turn belongs to the host, so a chat off screen can let its stream go and carry on.
      const candidate = hidden.filter((item) => !LIVE_PHASES.has(item.phase)).sort(oldest)[0] ??
        // Only a stream that has delivered something: before that the message may not have reached the host.
        hidden.filter((item) => item.phase === "streaming" && !item.activeTurn?.cancelRequested &&
          item.activeTurn?.eventCount > 0).sort(oldest)[0];
      if (!candidate) throw new ConversationCapacityError("all hot conversations are active");
      this._pauseActivity(candidate);
      candidate.epoch += 1;
      candidate.releasedTurn = candidate.activeTurn?.requestId ?? null;
      candidate.activeTurn = null;
      candidate.controller?.abort();
      candidate.controller = null;
      candidate.turns = [];
      candidate.activityTurns = [];
      candidate.hydrated = false;
      candidate.hot = false;
      candidate.phase = "cold";
      candidate.error = null;
      this._publish(candidate, { immediate: true });
    }
    handle.hot = true;
    this._scheduleActivity(handle, handle.activityWatcher, 0);
  }

  async _readTranscript(handle, options, signal) {
    const limit = options.limit ?? TRANSCRIPT_PAGE_SIZE;
    if (!Number.isSafeInteger(limit) || limit < 1 || limit > MAX_TRANSCRIPT_PAGE_SIZE) {
      throw new RangeError(`limit must be within [1, ${MAX_TRANSCRIPT_PAGE_SIZE}]`);
    }
    const result = await this._applicationClient.invoke(
      transcriptPath(handle.capsule.capsuleId, {
        beforeSequence: options.beforeSequence ?? null,
        afterSequence: options.afterSequence ?? null,
        limit
      }),
      {
        method: "GET", signal,
        ...(options.timeoutMs === undefined ? {} : { timeoutMs: options.timeoutMs }),
        ...(options.poll === true ? { poll: true } : {})
      }
    );
    return validateTranscript(
      result,
      handle.capsule.capsuleId,
      handle.capsule.sessionId,
      limit
    );
  }

  async _hydrateTail(handle, { signal = null, reconcile = false, activityGuard = null } = {}) {
    // A foreground transcript read owns its epoch until it settles. Scheduling
    // the watcher before the await lets a saved approval (a non-busy phase)
    // start a competing hydration and hide Review/Stop behind stale_result.
    const resumeActivity = activityGuard === null ? this._suspendActivity(handle) : () => {};
    try {
      const epoch = ++handle.epoch;
      const previousPhase = handle.phase;
      if (!LIVE_PHASES.has(previousPhase) && previousPhase !== "waiting_approval") {
        handle.phase = reconcile ? "reconciling" : "loading";
        this._publish(handle, { immediate: true });
      }
      const page = await this._readTranscript(
        // poll2: with activityGuard, the activity watch's follow-up of its marked timed read: marked alike.
        handle, activityGuard === null ? {} : { timeoutMs: 10000, poll: true }, signal
      );
      activityGuard?.();
      this._assertEpoch(handle, epoch);
      // The stream can prove an exact pause before its transcript projection is
      // visible. Retain that pause over a missing/accepted row, never over a
      // canonical terminal outcome. Approval still revalidates the host's exact
      // pending invocation and digest; this grants no action authority.
      const unprojectedPauses = handle.turns.filter(turn => turn.provisional && turn.status === "waiting_approval" &&
        !page.turns.some(saved => saved.requestId === turn.requestId && saved.status !== "accepted"));
      const provenPauses = unprojectedPauses.filter(turn =>
        Number.isFinite(turn.pauseObservedAtMs) &&
        this._now() < turn.pauseObservedAtMs + PROVISIONAL_PAUSE_LIFETIME_MS);
      handle.turns = trimNewest(mergeTurns(page.turns, provenPauses));
      this._observeFollowUp(handle, page.turns);
      handle.hasOlder = page.hasOlder || countMessages(page.turns) > MAX_MESSAGES;
      handle.olderBeforeSequence = page.olderBeforeSequence;
      handle.streamSequence = page.streamSequence;
      handle.streamHeadSha256 = page.streamHeadSha256;
      handle.firstChatAvailable = page.firstChatAvailable;
      handle.chatSetupMessage = page.chatSetupMessage;
      handle.hydrated = true;
      handle.hot = true;
      if (activityGuard === null) handle.error = null;
      for (const history of handle.activityTurns) {
        const proven = handle.turns.find((turn) => turn.requestId === history.requestId);
        if (proven && !["accepted", "unresolved"].includes(proven.status) && history.status !== proven.status) {
          this._finishActivity(handle, proven.status, history);
        }
      }
      const waiting = handle.turns.at(-1)?.status === "waiting_approval";
      const unresolved = handle.turns.at(-1)?.status === "unresolved" || provenPauses.length < unprojectedPauses.length;
      // A background history refresh cannot resolve a local policy rejection.
      // An explicit refresh cleared handle.error above; preserve canonical pauses
      // and uncertain turns when those need attention first.
      handle.phase = waiting ? "waiting_approval" : unresolved ? "unresolved"
        : POLICY_REJECTION_CODES.has(handle.error?.code) ? "failed" : "ready";
      this._scheduleDrain(handle);
      // This successful foreground read already reconciled the transcript.
      // Still poll activity on release; only a changed request set/sequence
      // needs another transcript read. Keep failed reads unreconciled.
      if (activityGuard === null && handle.activityWatcher !== null) {
        handle.activityWatcher.needsReconciliation = false;
      }
      this._touch(handle);
      this._publish(handle, { immediate: true });
      return handle;
    } finally { resumeActivity(); }
  }

  async open(capsuleId, { signal = null } = {}) {
    this._ensureLive();
    throwIfAborted(signal);
    const capsule = await this._orchestratorClient.resolveCapsule(
      validateExternalIdentifier(capsuleId, "capsule_id"),
      { signal }
    );
    this._ensureLive();
    throwIfAborted(signal);
    if (!CHAT_KINDS.has(capsule.capsuleKind)) {
      throw new ConversationClientError(
        "only durable orchestrators own direct conversations",
        "conversation.capsule_kind_unsupported"
      );
    }
    const key = JSON.stringify([1, capsule.capsuleId, capsule.sessionId, null, null]);
    let handle = this._handles.get(key);
    if (handle === undefined) {
      this._makeHandleRoom();
      handle = new ConversationHandle(key, capsule, ++this._sequence);
      handle.executionPolicyDraft = readStandingMode(capsule.capsuleId);
      this._handles.set(key, handle);
    } else {
      handle.capsule = capsule;
      this._touch(handle);
    }
    this._makeHot(handle);
    if (!handle.hydrated && !LIVE_PHASES.has(handle.phase)) {
      try {
        await this._hydrateTail(handle, { signal });
      } catch (error) {
        if (error?.name === "AbortError" || error?.code === "conversation.stale_result") throw error;
        handle.phase = "failed";
        handle.error = errorSummary(error);
        this._publish(handle, { immediate: true });
        throw error;
      }
    }
    return handle;
  }

  async refresh(handle, { signal = null } = {}) {
    this._ensureLive();
    const selected = this._resolveHandle(handle);
    if (LIVE_PHASES.has(selected.phase)) return selected;
    const previousPhase = selected.phase;
    // _hydrateTail claims epoch+1 synchronously.
    const epoch = selected.epoch + 1;
    try {
      return await this._hydrateTail(selected, { signal, reconcile: true });
    } catch (error) {
      const registered = !selected.disposed && this._handles.get(selected.key) === selected;
      // Superseded (e.g. by Stop): any rejection is obsolete; keep newer state.
      if (registered && selected.epoch !== epoch) return selected;
      if (registered) {
        selected.phase = selected.hydrated ? previousPhase : "failed";
        selected.error = errorSummary(error);
        this._publish(selected, { immediate: true });
      }
      throw error;
    }
  }

  async loadOlder(handle, { signal = null } = {}) {
    this._ensureLive();
    const selected = this._resolveHandle(handle);
    if (BUSY_PHASES.has(selected.phase) || this._activityBlocked(selected)) {
      throw new ConversationClientError("conversation is busy", "conversation.busy");
    }
    const remaining = MAX_MESSAGES - countMessages(selected.turns);
    if (!selected.hasOlder || selected.olderBeforeSequence === null || remaining < 2) {
      return selected;
    }
    const limit = Math.min(TRANSCRIPT_PAGE_SIZE, remaining);
    const epoch = ++selected.epoch;
    const previousPhase = selected.phase;
    selected.phase = "loading";
    selected.error = null;
    this._publish(selected, { immediate: true });
    try {
      const page = await this._readTranscript(
        selected,
        { beforeSequence: selected.olderBeforeSequence, limit },
        signal
      );
      this._assertEpoch(selected, epoch);
      const merged = mergeTurns(page.turns, selected.turns);
      selected.turns = trimNewest(merged);
      const trimmed = selected.turns.length < merged.length;
      selected.hasOlder = page.hasOlder || trimmed;
      selected.olderBeforeSequence = selected.hasOlder
        ? selected.turns[0]?.firstSequence ?? page.olderBeforeSequence
        : null;
      selected.streamSequence = Math.max(selected.streamSequence, page.streamSequence);
      selected.streamHeadSha256 = page.streamHeadSha256;
      selected.phase = selected.turns.at(-1)?.status === "waiting_approval"
        ? "waiting_approval"
        : selected.turns.at(-1)?.status === "unresolved"
          ? "unresolved"
          : "ready";
      this._touch(selected);
      this._publish(selected, { immediate: true });
      return selected;
    } catch (error) {
      if (selected.epoch === epoch && !selected.disposed) {
        selected.phase = selected.hydrated ? previousPhase : "failed";
        selected.error = errorSummary(error);
        this._publish(selected, { immediate: true });
      }
      throw error;
    }
  }

  _recordActivity(handle, entry) {
    const history = handle.activityTurns.at(-1);
    if (!history || history.requestId !== handle.activeTurn?.requestId) return;
    const previous = history.entries.findIndex((item) => item.activity_id === entry.activity_id);
    const row = Object.freeze({ ...entry, observedAtMs: this._now() });
    if (previous >= 0) history.entries[previous] = row;
    else history.entries.push(row);
    if (history.entries.length > MAX_ACTIVITY_ENTRIES) {
      history.entries.shift();
      history.omittedCount += 1;
    }
    history.current = row;
    history.revision += 1;
  }

  // Keep the named call even when thinking/writing replaces the activity row or older rows roll out of view.
  _recordModelActivity(active, activity) {
    if (activity.kind !== "model" || !activity.detail) return;
    let value = null;
    try { value = JSON.parse(activity.detail); } catch { /* A state row's detail is empty or plain text. */ }
    const named = value?.model ?? value?.requested_model;
    if (typeof named !== "string" || !named) return;
    const previous = active.modelActivity;
    if (activity.status === "running" &&
        (previous?.activity_id !== activity.activity_id || previous.status !== "running" || previous.detail !== activity.detail)) {
      active.observedModel = null;
    }
    active.modelActivity = Object.freeze({ ...activity });
  }

  _finishActivity(handle, status, history = handle.activityTurns.at(-1)) {
    if (!history) return;
    history.status = status;
    history.finishedAtMs = this._now();
    // Terminal task state cannot resolve an explicitly unconfirmed step.
    // Only a later receipt for that same activity may replace its status.
    history.entries = history.entries.map((entry) => entry.status === "running"
      ? Object.freeze({ ...entry, status: entry.kind !== "tool" && ["completed", "cancelled", "failed"].includes(status)
        ? status : "unconfirmed" }) : entry);
    history.revision += 1;
  }

  _validateStreamEvent(handle, event) {
    if (!STREAM_EVENT_TYPES.has(event.eventType)) {
      throw new ConversationClientError(
        "chat stream event type is unsupported",
        "conversation.invalid_stream"
      );
    }
    const data = exactFields(
      event.data,
      event.eventType === "activity.progress"
        ? ["delta", "observed_model", "finish_reason", "activity"]
        : ["delta", "observed_model", "finish_reason"],
      "chat stream data"
    );
    const delta = requireNullableText(data.delta, "chat stream delta", 4 * 1024 * 1024);
    if (delta === null) {
      throw new ConversationClientError(
        "chat stream delta cannot be null",
        "conversation.invalid_stream"
      );
    }
    const observedModel = requireNullableText(
      data.observed_model,
      "chat stream observed_model",
      2048
    );
    const finishReason = requireNullableText(
      data.finish_reason,
      "chat stream finish_reason",
      512
    );
    const active = handle.activeTurn;
    if (active === null) {
      throw new ConversationClientError(
        "chat stream has no active turn",
        "conversation.invalid_stream"
      );
    }
    if (event.eventType === "activity.progress") {
      const activity = exactFields(data.activity,
        ["activity_id", "kind", "status", "label", "detail", "elapsed_ms"], "chat activity");
      requireText(activity.activity_id, "activity identity", 1024);
      requireText(activity.label, "activity label", 1024);
      if (typeof activity.detail !== "string" || new TextEncoder().encode(activity.detail).byteLength > 6144 ||
          !["system", "model", "tool"].includes(activity.kind) ||
          !["running", "completed", "failed", "waiting", "cancelled", "unconfirmed"].includes(activity.status) ||
          (activity.elapsed_ms !== null &&
           (!Number.isFinite(activity.elapsed_ms) || activity.elapsed_ms < 0))) {
        throw new ConversationClientError("chat activity is invalid", "conversation.invalid_stream");
      }
      if (delta !== "") throw new ConversationClientError("activity cannot contain answer text", "conversation.invalid_stream");
      // The host just rejected the reply on screen, so it must not stay there or run into the corrected one.
      if (/^(unbacked-claim|response-correction|thinking-retry)-\d+$/.test(activity.activity_id)) {
        active.draft = "";
        active.draftBytes = 0;
        active.draftJsonBytes = 2;
        active.draftPrefix = "";
        active.omittedBytes = 0;
      }
      // Source308c: a model step starting is a new call. The model an earlier call of this turn reported no
      // longer names what is running, so the label shows this call's route until it reports its own.
      this._recordModelActivity(active, activity);
      this._recordActivity(handle, activity);
      active.eventCount += 1;
      this._publish(handle);
      return;
    }
    // Source308c: a backup or retry can move the turn to another model; the label follows it (the stream goes on).
    const contentDelta = event.eventType === "content.delta" ? delta : "";
    if (contentDelta && active.draft.length === 0) {
      this._recordActivity(handle, {
        activity_id: "response-text", kind: "model", status: "running",
        label: "Receiving response", detail: "", elapsed_ms: null
      });
    }
    appendDraft(active, contentDelta);
    active.eventCount += 1;
    if (observedModel !== null) active.observedModel = observedModel;
    if (finishReason !== null) active.finishReason = finishReason;
    this._publish(handle);
  }

  _validateChatOutcome(value, handle, requestId) {
    const outcome = requireObject(value, "chat outcome");
    if (
      validateExternalIdentifier(outcome.session_id, "chat outcome session_id") !==
        handle.capsule.sessionId ||
      requireRequestId(outcome.request_id, "chat outcome request_id") !== requestId
    ) {
      throw new ConversationClientError(
        "chat outcome crossed conversation identity",
        "conversation.invalid_response"
      );
    }
    if (outcome.status === "waiting_approval") {
      exactFields(
        outcome,
        ["session_id", "request_id", "status", "pause", "replayed"],
        "chat outcome"
      );
      requireBoolean(outcome.replayed, "chat outcome replayed");
      const pause = exactFields(
        outcome.pause,
        ["pause_id", "reason", "details"],
        "chat outcome pause"
      );
      return Object.freeze({
        status: "waiting_approval",
        pause: Object.freeze({
          pauseId: requireText(pause.pause_id, "chat outcome pause_id", 1024),
          reason: requireText(pause.reason, "chat outcome pause reason", 4096)
        }),
        content: null,
        result: null
      });
    }
    exactFields(
      outcome,
      ["session_id", "request_id", "status", "result", "context", "replayed",
        ...(Object.hasOwn(outcome, "tool_fallback") ? ["tool_fallback"] : [])],
      "chat outcome"
    );
    if (outcome.status !== "completed") {
      throw new ConversationClientError(
        "chat outcome status is unsupported",
        "conversation.invalid_response"
      );
    }
    requireBoolean(outcome.replayed, "chat outcome replayed");
    const result = requireObject(outcome.result, "chat outcome result");
    return Object.freeze({
      status: "completed",
      pause: null,
      content: requireNullableText(result.content, "chat outcome result.content"),
      ...(outcome.tool_fallback ? {toolFallback: requireText(outcome.tool_fallback, "tool_fallback", 512)} : {}),
      result
    });
  }

  _localTurn(handle, outcome) {
    const active = handle.activeTurn;
    if (active === null) return null;
    const nextSequence = Math.max(handle.streamSequence + 1, 1);
    const occurredAtNs = Math.max(Math.trunc(active.startedAtMs * 1_000_000), 1);
    const user = Object.freeze({
      sequence: nextSequence,
      occurredAtNs,
      content: active.prompt
    });
    const assistant = outcome.status === "completed"
      ? Object.freeze({
        sequence: nextSequence + 1,
        occurredAtNs: Math.max(Math.trunc(this._now() * 1_000_000), occurredAtNs),
        content: outcome.content ?? active.draft
      })
      : null;
    return Object.freeze({
      requestId: active.requestId,
      firstSequence: nextSequence,
      lastSequence: assistant === null ? nextSequence : assistant.sequence,
      submittedAtNs: occurredAtNs,
      status: outcome.status,
      ...(outcome.toolFallback ? {toolFallback: outcome.toolFallback} : {}),
      user,
      assistant,
      result: null,
      pause: outcome.pause,
      failure: null,
      // Model work may take minutes before asking. Start the finite display
      // bridge when the host proves this pause, never when its request began.
      ...(outcome.status === "waiting_approval" ? {pauseObservedAtMs:this._now()} : {}),
      provisional: true
    });
  }

  async _reconcileAfterTurn(handle, requestId, fallbackError = null) {
    if (handle.disposed || this._handles.get(handle.key) !== handle) return null;
    const retainedError = fallbackError === null ? null : errorSummary(fallbackError);
    // _hydrateTail claims epoch+1 synchronously; a later claim (e.g. Stop) owns state.
    const epoch = handle.epoch + 1;
    const lost = () => handle.disposed || this._handles.get(handle.key) !== handle || handle.epoch !== epoch;
    try {
      await this._hydrateTail(handle, { reconcile: true });
      if (lost()) return null;
      const turn = handle.turns.find((item) => item.requestId === requestId);
      if (turn === undefined || ["unresolved", "accepted"].includes(turn.status)) {
        handle.phase = "unresolved";
      }
      const proven = turn !== undefined &&
        !["unresolved", "accepted"].includes(turn.status);
      handle.error = proven
        ? null
        : retainedError ?? Object.freeze({
          code: "conversation.outcome_unresolved",
          message: "The canonical transcript does not yet prove this turn's terminal outcome"
        });
      this._publish(handle, { immediate: true });
      return turn ?? null;
    } catch (error) {
      if (lost()) return null;
      handle.phase = fallbackError === null ? "failed" : "unresolved";
      handle.error = errorSummary(fallbackError || error);
      this._publish(handle, { immediate: true });
      return null;
    }
  }

  async _executeTurn(selected, requestId, normalizedPrompt, isolatedBuilds = null, reviewCandidateIds = [], qualifyCandidateIds = [], workspaceTask = null, executionPolicy = null, followUpSuggestion = null, afterIntake = [], reviewedSecretSha256 = [], { beforePost = null, onDefiniteRejection = null, permissionLevel = selected.permissionLevel, consensus = null } = {}) {
    this._ensureCurrentUi();
    const controller = new AbortController();
    const epoch = ++selected.epoch;
    selected.controller = controller;
    selected.phase = "streaming";
    selected.error = null;
    selected.activeTurn = {
      requestId,
      prompt: maskEndpointKeys(normalizedPrompt),
      draft: "",
      draftBytes: 0,
      draftJsonBytes: 2,
      draftPrefix: "",
      omittedBytes: 0,
      eventCount: 0,
      observedModel: null,
      modelActivity: null,
      finishReason: null,
      startedAtMs: this._now(),
      cancelRequested: false
    };
    const previousActivity = selected.activityTurns.find((turn) => turn.requestId === requestId);
    selected.activityTurns = selected.activityTurns.filter((turn) => turn.requestId !== requestId);
    selected.activityTurns.push(previousActivity || {
      requestId, startedAtMs: this._now(), entries: [], omittedCount: 0, revision: 0
    });
    selected.activityTurns = selected.activityTurns.slice(-MAX_ACTIVITY_TURNS);
    Object.assign(selected.activityTurns.at(-1), { finishedAtMs: null, status: "running" });
    this._recordActivity(selected, {
      activity_id: "chat-request", kind: "system", status: "running",
      label: "Sending your request", detail: "", elapsed_ms: null
    });
    this._touch(selected);
    this._publish(selected, { immediate: true });
    let streamWatch = null;
    try {
      if (beforePost?.() === false) {
        if (!selected.disposed) {
          selected.reviewedSecretRequests?.delete(requestId);
          this._finishActivity(selected, "cancelled");
          selected.controller = null;
          selected.activeTurn = null;
          selected.phase = "ready";
          this._publish(selected, { immediate: true });
        }
        return null;
      }
      normalizedPrompt = await prepareEndpointKeyPrompt(this._applicationClient, normalizedPrompt, controller.signal, afterIntake);
      this._assertEpoch(selected, epoch);
      this._ensureCurrentUi();
      if (beforePost?.() === false) {
        if (!selected.disposed) {
          selected.reviewedSecretRequests?.delete(requestId);
          this._finishActivity(selected, "cancelled");
          selected.controller = null;
          selected.activeTurn = null;
          selected.phase = "ready";
          this._publish(selected, { immediate: true });
        }
        return null;
      }
      if (afterIntake.length && new TextEncoder().encode(normalizedPrompt).byteLength > MAX_PROMPT_BYTES) {
        throw new RangeError("Message exceeds its durable limit after API key intake.");
      }
      selected.activeTurn.prompt = normalizedPrompt;
      streamWatch = this._watchOpenStream(selected, requestId, controller);
      const stream = await this._applicationClient.stream(CHAT_PATH, {
        method: "POST",
        body: {
          action: "send",
          capsule_id: selected.capsule.capsuleId,
          request_id: requestId,
          prompt: normalizedPrompt,
          ...(workspaceTask === null ? {} : {workspace_task:workspaceTask}),
          ...(executionPolicy === null ? {} : { execution_policy: executionPolicy }),
          ...(executionPolicy === null || !permissionLevel ? {} : { permission_level: permissionLevel }),
          ...(followUpSuggestion === null ? {} : { follow_up_suggestion: followUpSuggestion }),
          ...(reviewedSecretSha256.length ? { reviewed_secret_sha256: reviewedSecretSha256 } : {}),
          ...(consensus === null ? {} : { consensus }),
          ...(isolatedBuilds === null ? {} : { isolated_builds: { max_candidates: isolatedBuilds,
            ...(reviewCandidateIds.length ? { review_candidate_ids: reviewCandidateIds } : {}),
            ...(qualifyCandidateIds.length ? { qualify_candidate_ids: qualifyCandidateIds } : {}) } }),
          stream: true
        },
        timeoutMs: CHAT_TIMEOUT_MS,
        signal: controller.signal,
        maxResponseBytes: CHAT_STREAM_BYTES,
        maxEventBytes: APPLICATION_CLIENT_LIMITS.maximumStreamEventBytes,
        maxEvents: CHAT_STREAM_EVENTS,
        onEvent: (event) => {
          if (
            selected.disposed ||
            selected.epoch !== epoch ||
            selected.activeTurn?.requestId !== requestId
          ) return;
          this._validateStreamEvent(selected, event);
        }
      });
      this._assertEpoch(selected, epoch);
      const outcome = this._validateChatOutcome(stream.result, selected, requestId);
      if (outcome.status !== "waiting_approval") selected.reviewedSecretRequests?.delete(requestId);
      const local = this._localTurn(selected, outcome);
      if (local !== null) selected.turns = trimNewest(mergeTurns(selected.turns, [local]));
      this._finishActivity(selected, outcome.status);
      selected.activeTurn = null;
      selected.controller = null;
      selected.phase = outcome.status === "waiting_approval" ? "waiting_approval" : "ready";
      this._publish(selected, { immediate: true });
      await this._reconcileAfterTurn(selected, requestId);
      return this.state(selected);
    } catch (error) {
      if (selected.disposed || this._handles.get(selected.key) !== selected) throw error;
      if (selected.releasedTurn === requestId) {
        selected.releasedTurn = null;
        return this.state(selected);
      }
      const cancelling = selected.activeTurn?.cancelRequested === true;
      if (selected.epoch === epoch) {
        if (error?.code === "ui.outdated" ||
            (error instanceof ApplicationClientError && error.status === 409 && POLICY_REJECTION_CODES.has(error.code))) {
          // These errors are known before chat dispatch. Other errors need reconciliation.
          selected.reviewedSecretRequests?.delete(requestId);
          this._finishActivity(selected, "failed");
          selected.controller = null;
          selected.activeTurn = null;
          selected.phase = "failed";
          selected.error = errorSummary(error);
          onDefiniteRejection?.();
          this._publish(selected, { immediate: true });
          throw error;
        }
        this._finishActivity(selected, "unconfirmed");
        selected.controller = null;
        selected.activeTurn = null;
        selected.phase = cancelling ? "reconciling" : "unresolved";
        selected.error = errorSummary(error);
        this._publish(selected, { immediate: true });
        const reconciled = await this._reconcileAfterTurn(
          selected,
          requestId,
          cancelling ? null : error
        );
        if (reconciled !== null) {
          selected.activityTurns.at(-1).status = reconciled.status;
          selected.activityTurns.at(-1).revision += 1;
          this._publish(selected);
        }
        if (
          reconciled !== null &&
          !["accepted", "unresolved"].includes(reconciled.status)
        ) {
          return this.state(selected);
        }
      }
      if (cancelling && error?.name === "AbortError") return this.state(selected);
      throw error;
    } finally {
      streamWatch?.stop();
      if (selected.cancelConfirmationTimer?.controller === controller) {
        this._clearTimeout(selected.cancelConfirmationTimer.id);
        delete selected.cancelConfirmationTimer;
      }
    }
  }

  // Source309b: the person pressed "Start it" on a follow-up card. It is an ordinary message of theirs: the text and
  // request id the server saved for the card, plus the card's id. The composer's own options are left alone.
  async startFollowUp(handle, suggestionId) {
    this._ensureLive();
    this._ensureCurrentUi();
    const selected = this._resolveHandle(handle);
    if (selected.phase !== "ready" || !selected.hydrated || this._activityBlocked(selected)) {
      throw new ConversationClientError("conversation is not ready for a new turn", "conversation.busy");
    }
    const card = selected.turns.flatMap((turn) => turn.followUps ?? [])
      .find((row) => row.suggestionId === suggestionId);
    if (!card || !["open", "pressed"].includes(card.state)) {
      throw new ConversationClientError("this follow-up can't be started", "conversation.follow_up_unavailable");
    }
    this._pauseActivity(selected);
    this._scheduleActivity(selected, selected.activityWatcher, 0);
    // The client reads the transcript again after every turn, so the earlier turn's card shows the server's new state.
    return this._executeTurn(selected, card.pressRequestId, card.pressPrompt, null, [], [], null, null,
      card.suggestionId);
  }

  async send(handle, prompt, afterIntake = [], { reviewedSecretSha256 = [], supersedeSlotId = null, queueIntent = false, queueOwner = null, isOwnerActive = null, consensus = null } = {}) {
    this._ensureLive();
    this._ensureCurrentUi();
    const selected = this._resolveHandle(handle);
    selected.lastSendRejected = true;
    const slot = selected.followUp;
    const queueing = queueIntent === true;
    const replacesCard = selected.phase === "waiting_approval" && selected.activeTurn === null;  // approve1 (C)
    const supersedes = replacesCard && slot?.slotId === supersedeSlotId && ["queued", "held"].includes(slot.state);
    const ownerActive = isOwnerActive === null || (typeof isOwnerActive === "function" && isOwnerActive() === true);
    if (queueing
      ? (!this._queueBase(selected) || typeof queueOwner !== "function" || !selected.subscribers.has(queueOwner) || !ownerActive)
      : ((selected.phase !== "ready" && !replacesCard) || !selected.hydrated || this._activityBlocked(selected) || (slot !== null && slot.state !== "paused" && !supersedes))) {
      throw new ConversationClientError(
        "conversation is not ready for a new turn",
        "conversation.busy"
      );
    }
    if (!CHAT_STATES.has(selected.capsule.status)) {
      throw new ConversationClientError(
        "selected orchestrator does not currently accept chat",
        "conversation.capsule_unavailable"
      );
    }
    if (typeof prompt !== "string" || prompt.trim().length === 0) {
      throw new TypeError("prompt must be nonempty text");
    }
    if (!Array.isArray(reviewedSecretSha256) ||
        reviewedSecretSha256.some(digest => typeof digest !== "string" || !HASH.test(digest))) {
      throw new TypeError("Reviewed occurrences must be SHA-256 digests");
    }
    const reviewed = [...reviewedSecretSha256];
    const normalizedPrompt = prompt.trim();
    if (new TextEncoder().encode(normalizedPrompt).byteLength > MAX_PROMPT_BYTES) {
      throw new RangeError(`prompt exceeds the ${MAX_PROMPT_BYTES}-byte durable limit`);
    }
    if (selected.workspaceTaskDraftError) throw new TypeError(selected.workspaceTaskDraftError);
    const workspaceTask = workspaceTaskFromDraft(selected.workspaceTaskDraft);
    const reviewCandidateIds = selected.isolatedBuildDraft === null ? [] : parseReviewCandidateIds(selected.reviewCandidateDraft);
    const qualifyCandidateIds = selected.isolatedBuildDraft !== null && selected.qualifySavedCandidateDraft ? reviewCandidateIds : [];
    if (selected.isolatedBuildDraft !== null && selected.qualifySavedCandidateDraft && !qualifyCandidateIds.length) {
      throw new TypeError("Enter the saved candidate IDs before allowing qualification.");
    }
    const requestId = requireRequestId(this._requestIdFactory(), "request_id");
    const frozenIntake = afterIntake.map((item) => (item && typeof item === "object" ? Object.freeze({ ...item }) : item));
    const prep = {
      requestId,
      prompt: normalizedPrompt,
      isolatedBuilds: selected.isolatedBuildDraft,
      review: reviewCandidateIds,
      qualify: qualifyCandidateIds,
      workspaceTask,
      executionPolicy: selected.executionPolicyDraft,
      permissionLevel: selected.permissionLevel ?? null,
      consensus: consensus && typeof consensus === "object" ? Object.freeze({ ...consensus }) : null,
      afterIntake: frozenIntake,
      reviewed,
      recovery: Object.freeze({
        prompt: maskEndpointKeys(normalizedPrompt),
        isolatedBuildDraft: selected.isolatedBuildDraft,
        workspaceTaskDraft: selected.workspaceTaskDraft,
        reviewCandidateDraft: selected.reviewCandidateDraft,
        qualifySavedCandidateDraft: selected.qualifySavedCandidateDraft,
        executionPolicyDraft: selected.executionPolicyDraft,
        permissionLevel: selected.permissionLevel ?? null,
      }),
    };
    if (supersedes) selected.followUp = null;
    selected.lastSendRejected = false;
    selected.isolatedBuildDraft = null;
    selected.workspaceTaskDraft = null;
    selected.reviewCandidateDraft = "";
    selected.qualifySavedCandidateDraft = false;
    selected.executionPolicyDraft = selected.levelPolicy ?? readStandingMode(selected.capsule.capsuleId);
    if (!queueing) return this._commitSend(selected, prep);
    selected.followUp = {
      slotId: requestId,
      owner: queueOwner,
      isOwnerActive: typeof isOwnerActive === "function" ? isOwnerActive : null,
      parentId: selected.activeTurn.requestId,
      prep,
      state: "queued",
      parentDone: false,
      editGenAfter: selected.draftEditGen,
    };
    this._publish(selected, { immediate: true });
    return requestId;
  }

  _commitSend(selected, prep, { beforePost = null, onDefiniteRejection = null } = {}) {
    const retainedForLiveTurn = trimNewest(selected.turns, MAX_MESSAGES - 2);
    if (retainedForLiveTurn.length < selected.turns.length) {
      selected.turns = retainedForLiveTurn;
      selected.hasOlder = true;
      selected.olderBeforeSequence = retainedForLiveTurn[0]?.firstSequence ??
        selected.olderBeforeSequence;
    }
    this._pauseActivity(selected);
    this._scheduleActivity(selected, selected.activityWatcher, 0);
    // The person's explicit "Send anyway" is remembered for this request only, so resuming its approved turn
    // re-sends the same saved message under the same choice.
    if (prep.reviewed.length) (selected.reviewedSecretRequests ??= new Map()).set(prep.requestId, prep.reviewed);
    return this._executeTurn(
      selected, prep.requestId, prep.prompt, prep.isolatedBuilds, prep.review, prep.qualify,
      prep.workspaceTask, prep.executionPolicy, null, prep.afterIntake, prep.reviewed,
      { beforePost, onDefiniteRejection, permissionLevel: prep.permissionLevel, consensus: prep.consensus ?? null }
    );
  }

  _sameApprovalTurn(selected, requestId, invocationId, epoch, phase) {
    const current = selected.turns.at(-1) ?? null;
    return !this._disposed && !selected.disposed && this._handles.get(selected.key) === selected &&
      selected.epoch === epoch && selected.phase === phase && current?.status === "waiting_approval" &&
      current.requestId === requestId && current.pause?.pauseId === invocationId;
  }

  async pendingApproval(handle, { signal = null } = {}) {
    this._ensureLive();
    const selected = this._resolveHandle(handle);
    const turn = selected.turns.at(-1) ?? null;
    if (
      selected.phase !== "waiting_approval" ||
      turn?.status !== "waiting_approval" ||
      turn.pause === null
    ) {
      throw new ConversationClientError(
        "conversation has no pending approval",
        "conversation.approval_not_pending"
      );
    }
    const resumeActivity = this._suspendActivity(selected);
    try {
      const requestId = turn.requestId;
      const pauseId = turn.pause.pauseId;
      const epoch = selected.epoch;
      const response = validatePendingApprovals(
        await this._applicationClient.invoke(CHAT_PATH, {
          method: "POST",
          body: {
            action: "pending",
            capsule_id: selected.capsule.capsuleId,
            request_id: requestId
          },
          timeoutMs: 30_000,
          signal
        })
      );
      if (!this._sameApprovalTurn(selected, requestId, pauseId, epoch, "waiting_approval")) {
        throw new ConversationClientError(
          "approval changed while its review was loading",
          "conversation.stale_result"
        );
      }
      if (response.expired) {
        const detail = response.turnClosed === true
          ? "This turn expired and is closed. Send a new request to continue from saved work."
          : response.closeDeferred === "session_busy"
            ? "This approval expired. Closure is waiting for active work in this session; refresh after it finishes. Nothing was approved or executed."
            : "This turn expired. No new approval can be saved; stop this response, then send a new request to continue from saved work.";
        throw new ConversationClientError(detail, "conversation.approval_expired");
      }
      const matching = response.pending.filter(
        (item) => item.invocation.invocationId === pauseId
      );
      if (matching.length === 0) {
        const status = await this._readApprovalStatus(selected, requestId, pauseId, { signal });
        if (!this._sameApprovalTurn(selected, requestId, pauseId, epoch, "waiting_approval")) {
          throw new ConversationClientError("Approval changed while its saved status was loading", "conversation.stale_result");
        }
        if (status.state === "approved" && status.receipt === null && status.pending === null) {
          return Object.freeze({ requestId, invocationId: pauseId, alreadyApproved: true, ...(response.deadlineAtMs !== null ? { deadlineAtMs: response.deadlineAtMs } : {}) });
        }
      }
      if (matching.length !== 1) {
        throw new ConversationClientError(
          "the paused turn does not have one exact pending invocation",
          "conversation.approval_identity_mismatch"
        );
      }
      return Object.freeze({
        requestId,
        operationId: response.operationId,
        deadlineAtMs: response.deadlineAtMs,
        ...matching[0]
      });
    } finally { resumeActivity(); }
  }

  // 5b: a card held inside a running own-tools turn. The same pending, approve and decline actions as a paused
  // card; the server answers resume_required false and the running turn goes on, so the page never resumes it.
  _heldCard(handle) {
    if (handle.activeTurn !== null) {
      return handle.activeTurn.cancelRequested !== true &&
        handle.heldCard === handle.activeTurn.requestId
        ? handle.heldCard
        : null;
    }
    if (handle.phase === "cancelling" || handle.activityError !== null) {
      return null;
    }
    const row = handle.remoteRequests.find((item) => item.card === "held" && item.status === "working");
    return row?.request_id ?? null;
  }

  _heldInvocationId(handle) {
    if (handle.activeTurn !== null) {
      return handle.activeTurn.cancelRequested !== true &&
        handle.heldCard === handle.activeTurn.requestId
        ? (handle.heldInvocationId ?? null)
        : null;
    }
    if (handle.phase === "cancelling" || handle.activityError !== null) {
      return null;
    }
    const row = handle.remoteRequests.find((item) => item.card === "held" && item.status === "working");
    return row?.held_invocation_id ?? null;
  }

  // Wave 14 (P2-2) + Issue #14: suppress stale echoes of the answered invocation within ANSWERED_HELD_TTL_MS.
  // A read reporting no card, another request, or a different held_invocation_id ends suppression immediately.
  _freshHeld(handle, requestId, invocationId = null) {
    const now = this._now();
    for (const [answered, entry] of handle.recentlyAnsweredHeld) {
      if (
        answered !== requestId ||
        now - entry.answeredAtMs > ANSWERED_HELD_TTL_MS ||
        (invocationId !== null && entry.invocationId !== invocationId)
      ) {
        handle.recentlyAnsweredHeld.delete(answered);
      }
    }
    return requestId !== null && handle.recentlyAnsweredHeld.has(requestId) ? null : requestId;
  }

  _heldRequest(selected) {
    const requestId = this._heldCard(selected);
    if (requestId === null) {
      throw new ConversationClientError("conversation has no held approval", "conversation.approval_not_pending");
    }
    return requestId;
  }

  async heldApproval(handle, { signal = null } = {}) {
    this._ensureLive();
    const selected = this._resolveHandle(handle);
    const requestId = this._heldRequest(selected);
    const response = validatePendingApprovals(await this._applicationClient.invoke(CHAT_PATH, {
      method: "POST",
      body: { action: "pending", capsule_id: selected.capsule.capsuleId, request_id: requestId },
      timeoutMs: 30_000,
      signal
    }));
    if (this._heldRequest(selected) !== requestId) {
      throw new ConversationClientError("approval changed while its review was loading", "conversation.stale_result");
    }
    if (response.expired) {
      throw new ConversationClientError("This turn's time ran out. Nothing was approved or run.",
        "conversation.approval_expired");
    }
    if (response.pending.length !== 1) {
      throw new ConversationClientError("the held call does not have one exact pending invocation",
        "conversation.approval_identity_mismatch");
    }
    return Object.freeze({
      requestId, held: true, operationId: response.operationId, deadlineAtMs: response.deadlineAtMs,
      ...response.pending[0]
    });
  }

  async _answerHeld(handle, action, invocationId, expectedInvocationSha256, extra) {
    this._ensureLive();
    this._ensureCurrentUi();
    const selected = this._resolveHandle(handle);
    const reviewedInvocationId = validateExternalIdentifier(invocationId, "invocationId");
    const reviewedHash = requireHash(expectedInvocationSha256, "expectedInvocationSha256");
    const resumeActivity = this._suspendActivity(selected);
    try {
      const reviewed = await this.heldApproval(selected);
      this._ensureCurrentUi();
      if (reviewed.invocation.invocationId !== reviewedInvocationId || reviewed.invocationSha256 !== reviewedHash) {
        throw new ConversationClientError("pending approval changed after review", "conversation.approval_changed");
      }
      const result = await this._applicationClient.invoke(CHAT_PATH, {
        method: "POST",
        body: { action, capsule_id: selected.capsule.capsuleId, request_id: reviewed.requestId,
          invocation_id: reviewedInvocationId, expected_invocation_sha256: reviewedHash, ...extra },
        timeoutMs: 30_000
      });
      if (action === "approve") validateApprovalResult(result, reviewed, false, extra.expected_plan_hash ?? null);
      else validateDeclineResult(result, reviewed, false);
      selected.recentlyAnsweredHeld.set(reviewed.requestId,
        Object.freeze({ invocationId: reviewedInvocationId, answeredAtMs: this._now() }));
      if (selected.heldCard === reviewed.requestId) {
        selected.heldCard = null;  // The running turn goes on; the next activity read shows any new card.
        selected.heldInvocationId = null;
      }
      if (selected.remoteRequests.some((row) => row.request_id === reviewed.requestId && row.card === "held")) {
        selected.remoteRequests = Object.freeze(selected.remoteRequests.map((row) => (
          row.request_id === reviewed.requestId && row.card === "held"
            ? Object.freeze({ request_id: row.request_id, status: row.status })
            : row
        )));
      }
      this._publish(selected, { immediate: true });
      selected._streamWatcher?.wake?.();
      return this.state(selected);
    } finally {
      resumeActivity();
    }
  }

  async approveHeld(handle, { invocationId, expectedInvocationSha256, expectedPlanHash = null, approvalId = null,
    lifetimeMs = DEFAULT_APPROVAL_LIFETIME_MS }) {
    if (!Number.isSafeInteger(lifetimeMs) || lifetimeMs < 1_000 || lifetimeMs > MAX_APPROVAL_LIFETIME_MS) {
      throw new RangeError(`lifetimeMs must be within [1000, ${MAX_APPROVAL_LIFETIME_MS}]`);
    }
    return this._answerHeld(handle, "approve", invocationId, expectedInvocationSha256, {
      approval_id: approvalId === null ? createApprovalId() : validateExternalIdentifier(approvalId, "approvalId"),
      expires_at_ns: Math.trunc((this._now() + lifetimeMs) * 1_000_000),
      ...(expectedPlanHash === null ? {} : { expected_plan_hash: requireHash(expectedPlanHash, "expectedPlanHash") })
    });
  }

  async declineHeld(handle, { invocationId, expectedInvocationSha256 }) {
    return this._answerHeld(handle, "decline", invocationId, expectedInvocationSha256, {});
  }

  async _readApprovalStatus(selected, requestId, invocationId, { signal = null } = {}) {
    return validateApprovalStatus(
      await this._applicationClient.invoke(CHAT_PATH, {
        method: "POST",
        body: {
          action: "status",
          capsule_id: selected.capsule.capsuleId,
          request_id: requestId,
          invocation_id: invocationId
        },
        timeoutMs: 30_000,
        signal
      })
    );
  }

  async resumeApproved(handle, { requestId, invocationId }) {
    this._ensureLive();
    this._ensureCurrentUi();
    const selected = this._resolveHandle(handle);
    const exactRequestId = requireRequestId(requestId);
    const exactInvocationId = validateExternalIdentifier(invocationId, "invocationId");
    const resumeActivity = this._suspendActivity(selected);
    try {
      const epoch = selected.epoch;
      if (!this._sameApprovalTurn(selected, exactRequestId, exactInvocationId, epoch, "waiting_approval")) {
        throw new ConversationClientError("The saved approval no longer matches this paused turn", "conversation.approval_not_pending");
      }
      const turn = selected.turns.at(-1);
      // Claim this handle before the first await. A second click cannot queue a
      // second continuation while the exact saved approval is being checked.
      selected.phase = "reconciling";
      selected.error = null;
      this._publish(selected, { immediate: true });
      try {
        const status = await this._readApprovalStatus(selected, exactRequestId, exactInvocationId);
        if (!this._sameApprovalTurn(selected, exactRequestId, exactInvocationId, epoch, "reconciling")) {
          throw new ConversationClientError("The paused turn changed while approval was checked", "conversation.stale_result");
        }
        if (status.state !== "approved" || status.receipt !== null || status.pending !== null) {
          throw new ConversationClientError("This request needs approval before it can continue.", "conversation.approval_not_saved");
        }
        return await this._resumeApprovedTurn(selected, turn, epoch);
      } catch (error) {
        if (this._sameApprovalTurn(selected, exactRequestId, exactInvocationId, epoch, "reconciling")) {
          selected.phase = "waiting_approval";
          selected.error = errorSummary(error);
          this._publish(selected, { immediate: true });
        }
        throw error;
      }
    } finally { resumeActivity(); }
  }

  async approve(
    handle,
    {
      invocationId,
      expectedInvocationSha256,
      expectedPlanHash = null,
      approvalId = null,
      lifetimeMs = DEFAULT_APPROVAL_LIFETIME_MS
    }
  ) {
    this._ensureLive();
    this._ensureCurrentUi();
    const selected = this._resolveHandle(handle);
    const reviewedInvocationId = validateExternalIdentifier(invocationId, "invocationId");
    const reviewedHash = requireHash(expectedInvocationSha256, "expectedInvocationSha256");
    if (expectedPlanHash !== null) requireHash(expectedPlanHash, "expectedPlanHash");
    if (
      !Number.isSafeInteger(lifetimeMs) ||
      lifetimeMs < 1_000 ||
      lifetimeMs > MAX_APPROVAL_LIFETIME_MS
    ) {
      throw new RangeError(`lifetimeMs must be within [1000, ${MAX_APPROVAL_LIFETIME_MS}]`);
    }
    const resumeActivity = this._suspendActivity(selected);
    try {
      const reviewed = await this.pendingApproval(selected);
      this._ensureCurrentUi();
      if (reviewed.alreadyApproved === true) {
        throw new ConversationClientError(
          "Authorization already saved. Review request status and continue the approved request.",
          "conversation.approval_already_saved"
        );
      }
      if (
        reviewed.invocation.invocationId !== reviewedInvocationId ||
        reviewed.invocationSha256 !== reviewedHash
      ) {
        throw new ConversationClientError(
          "pending approval changed after review",
          "conversation.approval_changed"
        );
      }
      const turn = selected.turns.at(-1);
      const requestId = reviewed.requestId;
      const epoch = selected.epoch;
      const exactApprovalId = approvalId === null
        ? createApprovalId()
        : validateExternalIdentifier(approvalId, "approvalId");
      const expiresAtNs = Math.trunc((this._now() + lifetimeMs) * 1_000_000);
      selected.phase = "reconciling";
      selected.error = null;
      this._publish(selected, { immediate: true });
      try {
        const result = await this._applicationClient.invoke(CHAT_PATH, {
          method: "POST",
          body: {
            action: "approve",
            capsule_id: selected.capsule.capsuleId,
            request_id: requestId,
            invocation_id: reviewedInvocationId,
            expected_invocation_sha256: reviewedHash,
            approval_id: exactApprovalId,
            expires_at_ns: expiresAtNs,
            ...(expectedPlanHash === null ? {} : { expected_plan_hash: expectedPlanHash })
          },
          timeoutMs: 30_000
        });
        validateApprovalResult(result, reviewed, true, expectedPlanHash);
      } catch (error) {
        let status = null;
        try {
          status = await this._readApprovalStatus(
            selected,
            requestId,
            reviewedInvocationId
          );
        } catch (_statusError) {
          selected.phase = "unresolved";
          selected.error = errorSummary(error);
          this._publish(selected, { immediate: true });
          throw error;
        }
        if (status.state !== "approved" || status.receipt !== null || status.pending !== null) {
          selected.phase = status.state === "approval_required"
            ? "waiting_approval"
            : "unresolved";
          selected.error = errorSummary(error);
          this._publish(selected, { immediate: true });
          throw error;
        }
      }
      return this._resumeApprovedTurn(selected, turn, epoch);
    } finally { resumeActivity(); }
  }

  async decline(handle, { invocationId, expectedInvocationSha256 }) {
    this._ensureLive();
    this._ensureCurrentUi();
    const selected = this._resolveHandle(handle);
    const reviewedInvocationId = validateExternalIdentifier(invocationId, "invocationId");
    const reviewedHash = requireHash(expectedInvocationSha256, "expectedInvocationSha256");
    const resumeActivity = this._suspendActivity(selected);
    try {
      const reviewed = await this.pendingApproval(selected);
      this._ensureCurrentUi();
      if (reviewed.alreadyApproved === true) {
        throw new ConversationClientError("This request is already approved; it can't be declined now.",
          "conversation.approval_already_saved");
      }
      if (reviewed.invocation.invocationId !== reviewedInvocationId || reviewed.invocationSha256 !== reviewedHash) {
        throw new ConversationClientError("pending approval changed after review", "conversation.approval_changed");
      }
      const turn = selected.turns.at(-1);
      const requestId = reviewed.requestId;
      const epoch = selected.epoch;
      selected.phase = "reconciling";
      selected.error = null;
      this._publish(selected, { immediate: true });
      try {
        const result = await this._applicationClient.invoke(CHAT_PATH, {
          method: "POST",
          body: {
            action: "decline",
            capsule_id: selected.capsule.capsuleId,
            request_id: requestId,
            invocation_id: reviewedInvocationId,
            expected_invocation_sha256: reviewedHash
          },
          timeoutMs: 30_000
        });
        validateDeclineResult(result, reviewed);
      } catch (error) {
        let status = null;
        try {
          status = await this._readApprovalStatus(selected, requestId, reviewedInvocationId);
        } catch (_statusError) {
          selected.phase = "unresolved";
          selected.error = errorSummary(error);
          this._publish(selected, { immediate: true });
          throw error;
        }
        if (status.state !== "failed" || status.receipt?.error_code !== "approval_declined") {
          selected.phase = status.state === "approval_required" ? "waiting_approval" : "unresolved";
          selected.error = errorSummary(error);
          this._publish(selected, { immediate: true });
          throw error;
        }
      }
      return this._resumeApprovedTurn(selected, turn, epoch);
    } finally { resumeActivity(); }
  }

  async _resumeApprovedTurn(selected, turn, epoch) {
    const requestId = turn.requestId;
    if (!this._sameApprovalTurn(selected, requestId, turn.pause.pauseId, epoch, "reconciling")) {
      throw new ConversationClientError("The approved turn changed before continuation", "conversation.stale_result");
    }
    if (this._applicationClient.isUiOutdated?.()) {
      selected.phase = "waiting_approval";
      this._publish(selected, { immediate: true });
      this._ensureCurrentUi();
    }
    if (turn.notification) {
      selected.phase = "reconciling";
      this._publish(selected, { immediate: true });
      try {
        const identityKey = turn.notification.wakeId ? "wake_id" : turn.notification.modelBackupId ? "model_backup_id" : turn.notification.applicationUpdateId ? "application_update_id" : turn.notification.productionId ? "production_id" : "workflow_id";
        const identity = turn.notification.wakeId ?? turn.notification.modelBackupId ?? turn.notification.applicationUpdateId ?? turn.notification.productionId ?? turn.notification.workflowId;
        const resumed = exactFields(await this._applicationClient.invoke(CHAT_PATH, {
          method: "POST", timeoutMs: 30_000,
          body: { action: "resume_notification", capsule_id: selected.capsule.capsuleId,
            request_id: requestId, [identityKey]: identity }
        }), ["capsule_id", "request_id", identityKey, "status"], "notification resume");
        if (resumed.capsule_id !== selected.capsule.capsuleId || resumed.request_id !== requestId ||
            resumed[identityKey] !== identity || resumed.status !== "resume_requested") {
          throw new ConversationClientError("Notification resume crossed identity", "conversation.invalid_response");
        }
      } catch (error) {
        await this._reconcileAfterTurn(selected, requestId, error);
        throw error;
      }
      // Owned background delivery exposes progress through the existing activity
      // watcher. Never invent a local user turn or resend completion as a prompt.
      await this._hydrateTail(selected, { reconcile: true });
      return this.state(selected);
    }
    return this._executeTurn(selected, requestId, turn.user.content, null, [], [], null, null, null, [],
      selected.reviewedSecretRequests?.get(requestId));
  }

  async cancel(handle) {
    this._ensureLive();
    const selected = this._resolveHandle(handle);
    const active = selected.activeTurn;
    const lastTurn = selected.turns.at(-1) ?? null;
    const waiting = selected.phase === "waiting_approval" &&
      active === null &&
      lastTurn?.status === "waiting_approval"
      ? lastTurn
      : null;
    const notification = this._cancellableNotification(selected);
    const cut = this._cancellableCutTurn(selected);
    const remote = this._cancellableRemoteRequest(selected);
    if (active === null && waiting === null && notification === null && cut === null && remote === null) return false;
    if (active !== null && (!LIVE_PHASES.has(selected.phase) || active.cancelRequested)) {
      return false;
    }
    const requestId = active?.requestId ?? waiting?.requestId ?? notification?.requestId ?? cut?.requestId ??
      remote.request_id;
    const previousPhase = selected.phase;
    // Invalidate an activity GET/hydration admitted before this exact Stop.
    // Its stale transcript must not restore a ready phase while POST is pending.
    if (active === null) this._pauseActivity(selected);
    // Nonlocal Stop also supersedes an earlier Refresh/reconciliation read.
    if (active === null) selected.epoch = (selected.epoch ?? 0) + 1;
    const stopEpoch = selected.epoch;
    // Late POST settlement owns nothing after dispose, settlement, new turn or epoch.
    const owned = () => !selected.disposed && (!this._handles || this._handles.get(selected.key) === selected) &&
      selected.activeTurn === active && selected.epoch === stopEpoch && selected.phase === "cancelling";
    const yieldStop = () => {
      if (active === null) this._scheduleActivity(selected, selected.activityWatcher, 5000);
      return false;
    };
    if (active !== null) active.cancelRequested = true;
    if (["queued", "held"].includes(selected.followUp?.state)) {
      this._recoverFollowUp(selected, selected.followUp);
    }
    selected.phase = "cancelling";
    selected.error = null;
    this._publish(selected, { immediate: true });
    try {
      const response = exactFields(
        await this._applicationClient.invoke(CHAT_PATH, {
          method: "POST",
          body: {
            action: "cancel",
            capsule_id: selected.capsule.capsuleId,
            request_id: requestId
          },
          timeoutMs: 30_000
        }),
        ["capsule_id", "session_id", "request_id", "status", "accepted"],
        "chat cancel response"
      );
      if (
        validateExternalIdentifier(response.capsule_id, "cancel capsule_id") !==
          selected.capsule.capsuleId ||
        validateExternalIdentifier(response.session_id, "cancel session_id") !==
          selected.capsule.sessionId ||
        requireRequestId(response.request_id, "cancel request_id") !== requestId
      ) {
        throw new ConversationClientError(
          "chat cancel response crossed conversation identity",
          "conversation.invalid_response"
        );
      }
      requireBoolean(response.accepted, "cancel accepted");
      if (response.status === "working" && response.accepted === false) {
        throw new ConversationClientError(
          "Conversation is busy. Try Stop response again.", "conversation.busy"
        );
      }
      if (!CANCEL_STATES.has(response.status)) {
        throw new ConversationClientError(
          "chat cancel status is unsupported",
          "conversation.invalid_response"
        );
      }
      if (!owned()) return yieldStop();
      // This exact response confirms a requested stop, not completed work.
      // A later activity observation supplies final settlement. Do not leave a
      // second Stop enabled solely because its previous observation is stale.
      selected.remoteRequests = Object.freeze(selected.remoteRequests.flatMap(row =>
        row.request_id !== requestId ? [row] : response.status === "cancel_requested"
          ? [Object.freeze({ request_id: row.request_id, status: "stopping" })] : []));
      if (selected.heldCard === requestId) {
        selected.heldCard = null;
        selected.heldInvocationId = null;
      }
    } catch (error) {
      // Late failure after takeover/settlement: no restore, no stale error.
      if (!owned()) return yieldStop();
      if (active !== null) active.cancelRequested = false;
      selected.phase = previousPhase;
      const detail = errorSummary(error);
      selected.error = Object.freeze({ ...detail,
        message: `Stop could not be confirmed. Check the request status; if it is still running or waiting, try Stop again. ${detail.message}` });
      this._publish(selected, { immediate: true });
      if (active === null) this._scheduleActivity(selected, selected.activityWatcher, 5000);
      throw error;
    }
    if (active !== null) {
      // Keep the stream long enough to receive the server's terminal receipt.
      // A missing confirmation still aborts and reconciles within a fixed bound.
      if (selected.activeTurn === active && selected.controller !== null) {
        const controller = selected.controller;
        const id = this._setTimeout(() => {
          if (selected.cancelConfirmationTimer?.controller === controller) delete selected.cancelConfirmationTimer;
          if (selected.activeTurn === active) controller.abort();
        }, CANCEL_CONFIRMATION_MS);
        selected.cancelConfirmationTimer = { id, controller };
      }
      this._publish(selected, { immediate: true });
      return true;
    }
    // _hydrateTail claims epoch+1 synchronously; a later claim or dispose owns state.
    const reconcileEpoch = selected.epoch + 1;
    const lost = () => selected.disposed ||
      (this._handles
        ? (this._handles.get(selected.key) !== selected || selected.epoch !== reconcileEpoch)
        : selected.epoch !== stopEpoch);
    try {
      await this._hydrateTail(selected, { reconcile: true });
      // A subscriber of the success publication may dispose or start a newer read.
      if (lost()) return false;
    } catch (error) {
      if (lost()) return false;
      selected.phase = "failed";
      selected.error = errorSummary(error);
      this._publish(selected, { immediate: true });
      throw error;
    } finally {
      this._scheduleActivity(selected, selected.activityWatcher, 5000);
    }
    return true;
  }

  _disposeHandle(handle) {
    this._pauseActivity(handle);
    if (handle.cancelConfirmationTimer !== undefined) {
      this._clearTimeout(handle.cancelConfirmationTimer.id);
      delete handle.cancelConfirmationTimer;
    }
    handle.epoch += 1;
    handle.controller?.abort();
    handle.controller = null;
    handle.subscribers.clear();
    handle.turns = [];
    handle.activityTurns = [];
    handle.composerDraft = "";
    handle.isolatedBuildDraft = null;
    handle.workspaceTaskDraft = null;
    handle.workspaceTaskDraftError = null;
    handle.reviewCandidateDraft = "";
    handle.qualifySavedCandidateDraft = false;
    handle.activeTurn = null;
    handle.hot = false;
    handle.hydrated = false;
    if (handle.drainTimer !== null) this._clearTimeout(handle.drainTimer);
    handle.drainTimer = null;
    handle.followUp = null;
    handle.phase = "disposed";
    handle.disposed = true;
    this._handles.delete(handle.key);
  }

  dispose(handle) {
    this._ensureLive();
    this._disposeHandle(this._resolveHandle(handle));
  }

  disposeAll() {
    if (this._disposed) return false;
    for (const handle of Array.from(this._handles.values())) this._disposeHandle(handle);
    this._disposed = true;
    return true;
  }
}

// stuckfix1: the page's words for a turn a restart cut, from the same rule Stop uses (no live handler owns it).
export function restartCutTurn(snapshot) {
  return snapshot?.phase === "unresolved" && snapshot.stopAllowed === true && snapshot.activeTurn === null &&
    snapshot.remoteRequests.length === 0 && snapshot.activityError === null &&
    snapshot.turns.at(-1)?.status === "unresolved";
}

export const CONVERSATION_CLIENT_LIMITS = Object.freeze({
  maxMessages: MAX_MESSAGES,
  maxHandles: MAX_HANDLES,
  maxHotHandles: MAX_HOT_HANDLES,
  maxPromptBytes: MAX_PROMPT_BYTES,
  maxContentBytes: MAX_CONTENT_BYTES,
  transcriptPageSize: TRANSCRIPT_PAGE_SIZE,
  maxTranscriptPageSize: MAX_TRANSCRIPT_PAGE_SIZE,
  maxStreamEvents: CHAT_STREAM_EVENTS,
  maxStreamBytes: CHAT_STREAM_BYTES
});
