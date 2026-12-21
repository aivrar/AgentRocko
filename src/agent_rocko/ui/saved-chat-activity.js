import { formatDebugError } from "./debug-report.js";
const PATH = "/orchestrators";
const HASH = /^[0-9a-f]{64}$/;
const TURN_STATES = new Set(["completed", "failed", "cancelled", "waiting_approval", "unresolved", "accepted"]);
const EVENT_STATES = {
  "mediated_tool.prepared": ["tool", "accepted"],
  "mediated_tool.succeeded": ["tool", "completed"],
  "mediated_tool.failed": ["tool", "failed"],
  "mediated_tool.indeterminate": ["tool", "unconfirmed"],
  "mediated_model_turn.model_prepared": ["model", "accepted"],
  "mediated_model_turn.model_observed": ["model", "completed"],
  "mediated_model_turn.model_failed": ["model", "failed"]
};
function check(ok) { if (!ok) throw new Error("Saved activity could not be verified."); }
function exact(value, keys) {
  check(value !== null && typeof value === "object" && !Array.isArray(value));
  check(Object.keys(value).length === keys.length && keys.every((key) => Object.hasOwn(value, key)));
}
function text(value, bytes) {
  return typeof value === "string" && new TextEncoder().encode(value).length <= bytes;
}
export function validateSavedActivity(value, capsule, requestId, afterSequence) {
  exact(value, ["schema_version", "capsule_id", "session_id", "request_id", "status", "summary",
    "entries", "after_sequence", "next_sequence", "has_more", "stream_sequence"]);
  check(value.schema_version === 1 && value.capsule_id === capsule.capsuleId &&
    value.session_id === capsule.sessionId && value.request_id === requestId);
  check(TURN_STATES.has(value.status) && text(value.summary, 6144));
  check([value.after_sequence, value.next_sequence, value.stream_sequence].every((n) => Number.isSafeInteger(n) && n >= 0));
  check(value.after_sequence === afterSequence && value.next_sequence >= afterSequence &&
    value.next_sequence <= value.stream_sequence && value.next_sequence - afterSequence <= 16);
  check(typeof value.has_more === "boolean" && value.has_more === (value.next_sequence < value.stream_sequence));
  check(!value.has_more || value.next_sequence > afterSequence);
  check(Array.isArray(value.entries) && value.entries.length <= 16);
  let sequence = afterSequence;
  for (const entry of value.entries) {
    exact(entry, ["sequence", "event_type", "occurred_at_ns", "event_hash", "kind", "status", "label", "detail"]);
    check(Number.isSafeInteger(entry.sequence) && entry.sequence > sequence && entry.sequence <= value.next_sequence);
    check(Number.isInteger(entry.occurred_at_ns) && entry.occurred_at_ns > 0 && HASH.test(entry.event_hash));
    const expected = EVENT_STATES[entry.event_type];
    check(expected && entry.kind === expected[0] && entry.status === expected[1]);
    check(text(entry.label, 512) && text(entry.detail, 6144));
    sequence = entry.sequence;
  }
  return value;
}

// Use already-loaded transcript metadata. Opening a conversation never scans
// historical execution streams or starts one watcher per saved turn.
export function activityHistory(snapshot) {
  const live = new Map((snapshot.activityTurns || []).map((turn) => [turn.requestId, turn]));
  const remote = new Map((["working", "stopping"].includes(snapshot.phase) && !snapshot.activityError
    ? snapshot.remoteRequests || [] : []).map((row) => [row.request_id, row]));
  const turns = (snapshot.turns || []).map((turn) => {
    const cached = live.get(turn.requestId);
    live.delete(turn.requestId);
    if (cached) return cached;
    const observed = ["accepted", "unresolved"].includes(turn.status) ? remote.get(turn.requestId) : null;
    // Source314a: when the turn has an answer, that answer's saved time is when it ended.
    return { requestId: turn.requestId, status: observed ? "running" : turn.status, saved: !observed,
      startedAtMs: turn.submittedAtNs / 1e6, finishedAtMs: observed ? null : turn.submittedAtNs / 1e6,
      ...(!observed && turn.assistant?.occurredAtNs ? { endedAtMs: turn.assistant.occurredAtNs / 1e6 } : {}),
      entries: [], omittedCount: 0, revision: turn.lastSequence,
      ...(observed ? { current: { label: observed.status === "stopping" ? "Stopping background work"
        : observed.card === "held" ? "Approval needed"
        : turn.notification?.wakeId ? "Processing mailbox wake"
        : turn.notification?.productionId ? "Continuing production" : "Background agent working" } } : {}) };
  });
  return [...turns, ...live.values()].sort((left, right) => left.startedAtMs - right.startedAtMs);
}

// Source314a (TRIAL16): a turn this page did not run itself has no live entries, so the strip said "0 tools" through
// a turn with 8 tool calls and gave no count once it had ended. Its count and the time of its last record come from
// the turn's saved records. Each read goes on from where the last one stopped; a turn that has ended is read to its
// end once and never again. Nothing is shown until a first page was read: no count, never a wrong one.
const COUNT_PAGES_PER_READ = 16;
const COUNT_REFRESH_MS = 15000;
const COUNT_TURNS = 32;
export function createSavedToolCounter(applicationClient, onChange, now = () => Date.now()) {
  const seen = new Map();
  let disposed = false;
  async function read(capsule, requestId, state) {
    const readForEnd = state.endedSeen;
    state.reading = true;
    state.readAtMs = now();
    state.more = false;
    state.finalPending = false;
    try {
      for (let pages = 0; pages < COUNT_PAGES_PER_READ; pages += 1) {
        const query = new URLSearchParams({ action: "saved_chat_activity", capsule_id: capsule.capsuleId,
          request_id: requestId, after_sequence: String(state.next) });
        const page = validateSavedActivity(await applicationClient.invoke(`${PATH}?${query}`, { method: "GET", poll: true }),
          capsule, requestId, state.next);
        if (disposed) return;
        for (const entry of page.entries) {
          if (entry.event_type === "mediated_tool.prepared") state.tools += 1;  // One per tool call.
          state.lastAtMs = entry.occurred_at_ns / 1e6;
        }
        state.next = page.next_sequence;
        state.known = true;
        state.more = page.has_more;
        if (!page.has_more) { state.complete = readForEnd && !state.finalPending; break; }
      }
    } catch { /* A record that can't be read or verified shows no new count. The next read tries again. */
      state.more = false;
    } finally {
      state.reading = false;
      if (!disposed) onChange();
    }
  }
  return {
    // What is known now, or null. Starts the next read when one is due.
    count(capsule, requestId, ended) {
      const key = `${capsule.capsuleId}/${capsule.sessionId}/${requestId}`;
      let state = seen.get(key);
      if (!state) {
        if (seen.size >= COUNT_TURNS) seen.delete(seen.keys().next().value);
        state = { next: 0, tools: 0, lastAtMs: null, known: false, complete: false, more: false, reading: false,
          endedSeen: false, finalPending: false, readAtMs: -Infinity };
        seen.set(key, state);
      }
      if (ended && !state.endedSeen) {
        state.endedSeen = true;
        state.finalPending = true;
      }
      if (!state.complete && !state.reading && (state.more || state.finalPending || now() - state.readAtMs >= COUNT_REFRESH_MS)) {
        void read(capsule, requestId, state);
      }
      return state.known ? { tools: state.tools, lastAtMs: state.lastAtMs } : null;
    },
    dispose() { disposed = true; seen.clear(); }
  };
}

const EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"];
// Source297 (auditor 081500): a label names the CLI, and never shows the raw "configured-default".
const CLI_NAMES = { "xai.grok-cli": "Grok", "openai.codex-cli": "Codex", "anthropic.claude-sdk": "Claude", "google.antigravity-cli": "Antigravity" };
const CLAUDE_NAMES = { opus: "Opus", sonnet: "Sonnet", haiku: "Haiku" };
const claudeVersion = model => /^(?:claude-)?(opus|sonnet|haiku)(?:-(\d{1,2})(?:-(\d{1,2}))?)?(?:-\d{8})?$/.exec(model);
export const isAccountModelProvider = providerId => Object.hasOwn(CLI_NAMES, providerId);

export function modelLabel(model, providerId) {
  const name = isAccountModelProvider(providerId) ? CLI_NAMES[providerId] : "";
  const version = (providerId === "anthropic.claude-sdk" || (!providerId && model?.startsWith("claude-")))
    ? claudeVersion(model) : null;
  const shown = version ? CLAUDE_NAMES[version[1]] + (version[2] ? ` ${version.slice(2).filter(Boolean).join(".")}` : "")
    : !model || model === "configured-default" ? "Account default" : model;
  return name ? `${name} · ${shown}` : shown;
}

// The level a call ran with. Nothing recorded (older replies) shows nothing, never a guess.
export function reasoningLabel(effort) {
  if (effort === "xhigh") return "Reasoning: Extra high";
  if (effort === "max") return "Reasoning: Maximum";
  if (EFFORTS.includes(effort)) return `Reasoning: ${effort[0].toUpperCase()}${effort.slice(1)}`;
  return "";
}

// The saved reply's line after "Agent Rocko": the model that answered and the level its call ran with. A provider
// that names no answering model (Codex) shows the model its call asked for.
export function replyModelParts(result) {
  const parts = [];
  const model = result?.observedModel || result?.requestedModel;
  if (model) parts.push(modelLabel(model, result.providerId));
  const reasoning = reasoningLabel(result?.reasoningEffort);
  if (reasoning) parts.push(reasoning);
  return parts;
}

// Identity comes from this request's recorded model step, never the future
// model picker. Legacy steps can show the observed model without guessed effort.
export function conversationModelMetadata(snapshot, loaded = null) {
  const active = snapshot.activeTurn;
  if (!active) return null;
  const turn = (snapshot.activityTurns || []).find((row) => row.requestId === active.requestId);
  const rows = [active.modelActivity, turn?.current, ...(turn?.entries || []).slice().reverse()];
  let identity = null;
  for (const row of rows) {
    if (row?.kind !== "model" || typeof row.detail !== "string") continue;
    try {
      const value = JSON.parse(row.detail);
      const model = value?.model ?? value?.requested_model;
      if (!(text(model, 512) && model)) continue;
      identity = { ...value, model };
      break;
    } catch { /* Older activity details may be plain text. */ }
  }
  const model = active.observedModel || identity?.model;
  if (!model) return loaded;
  if (!identity && model === loaded?.observedModel) return loaded;
  // A Claude alias and its reported version refer to the same call's reasoning flag.
  const family = identity?.provider_id === "anthropic.claude-sdk" && claudeVersion(model)?.[1];
  const sameCall = identity?.model === model || (family && family === claudeVersion(identity.model)?.[1]);
  return { observedModel: model, providerId: identity?.provider_id,
    reasoningEffort: sameCall ? identity.reasoning_effort : null,
    reasoningSource: sameCall ? identity.reasoning_source : null };
}

export function loadedChatModel(selection) {
  const observedModel = selection?.default_display_model ?? selection?.default_model;
  if (typeof observedModel !== "string" || !observedModel) return null;
  return { observedModel, providerId: selection.default_provider_id,
    reasoningEffort: selection.default_reasoning_effort, reasoningSource: selection.default_reasoning_source };
}

export function conversationSelectedModel(selection) {
  if (!selection?.selected_route_ref) return loadedChatModel(selection);
  const row = selection.routes?.find(route => route.route_ref === selection.selected_route_ref);
  if (!row?.model) return null;
  return { observedModel: row.model, providerId: row.provider_id, reasoningEffort: row.reasoning_effort };
}

// Describe only the current request. A finished tool is evidence of a completed
// step, not evidence that it is still running or that the whole task is done.
export function conversationWaitState(snapshot) {
  if (snapshot.phase === "waiting_approval") return { busy: false, label: "Review the request to continue." };
  if (["cancelling", "stopping"].includes(snapshot.phase)) return { busy: true, label: "Stopping; waiting for the saved result…" };
  if (snapshot.heldCard != null) return { busy: false, label: "Approval needed — review the request to continue." };
  if (["reconciling", "checking_activity"].includes(snapshot.phase)) return { busy: true, label: "Checking saved activity…" };
  if (snapshot.phase === "loading") return { busy: true, label: "Opening the conversation…" };
  if (snapshot.phase === "working") return { busy: true, label: "The agent is working; waiting for recorded activity…" };
  if (snapshot.phase !== "streaming" || !snapshot.activeTurn) return null;
  const turn = (snapshot.activityTurns || []).find((item) => item.requestId === snapshot.activeTurn.requestId);
  const current = turn?.current;
  if (current?.status === "running") {
    const label = current.label || "Current step";
    if (current.activity_id === "account-tool-startup") return { busy: true, label };
    return { busy: true, label: current.kind === "model"
      ? `Waiting for model response · ${label}` : `Running · ${label}` };
  }
  return { busy: true, label: current?.label
    ? `Preparing the next step… Last activity: ${current.label}` : "Preparing your request…" };
}

function node(tag, className, value = "") {
  const result = document.createElement(tag);
  result.className = className;
  result.textContent = value;
  return result;
}

const STATUS_LABELS = { completed: "Response complete", failed: "Request failed", cancelled: "Request stopped",
  waiting_approval: "Approval needed", unresolved: "Outcome unconfirmed", accepted: "Request accepted" };
export function requestFailureTitle(code, statusCode = null) {
  if (code === "upstream_status" && statusCode === 413) return "Provider request limit";
  if (code === "upstream_status" && statusCode === 429) return "Provider rate limit";
  switch (code) {
    case "tool_turn_limit": return "Step limit reached";
    case "workflow_timeout": return "Time limit reached";
    case "output_budget_exhausted": return "Response limit reached";
    case "context_budget_exhausted": return "Context limit reached";
    case "invalid_json_output": return "Response format error";
    case "empty_response": return "No model response";
    case "unauthorized_tool_call": return "Model asked for a missing tool";
    case "timeout": return "Model stopped responding";
    case "truncated_response": return "Model reply cut off";
    case "provider_rate_limited": return "Provider rate limit";
    case "provider_account_unavailable": return "Model login unavailable";
    case "provider_server_error":
    case "provider_unavailable":
    case "transport_error":
    case "name_resolution_failed": return "Model connection failed";
    case "provider_failed": return "Model run failed";
    case "upstream_status": return "Connection rejected";
    case "task_timeout": return "Task timed out";
    case "resource_not_admitted": return "Model capacity unavailable";
    case "runtime_error": return "Agent run failed";
    default: return "Turn failed";
  }
}
// Source281: size limits AR itself enforces (harness_reportable_errors.REPORTABLE). Exact sizes are in the operation log.
export const HARNESS_LIMIT_EXPLANATIONS = Object.freeze({
  public_evidence_over_bound: "The researcher recorded more web results than its reviewer can check at once. No source was dropped silently. Ask for fewer page reads, or have the reviewer check copied excerpts.",
  public_evidence_rounds_over_bound: "This task's rounds together recorded more web results than a reviewer can check at once. Start a new task that reuses the saved research instead of reading again.",
  evidence_artifact_over_bound: "One earlier task's saved output is too large for a reviewer's evidence. Ask for a shorter output, or split the work.",
  evidence_prompt_over_bound: "The evidence for this review is too large to send at once. Review fewer outputs together, or split the work.",
  observation_evidence_over_bound: "This task's recorded host observations are too large for its review. Split the work into smaller tasks.",
});
export function requestFailureExplanation(code, statusCode = null) {
  if (code === "paused_model_settings_changed") return "The model settings changed while this was waiting. Send the request again.";
  if (Object.hasOwn(HARNESS_LIMIT_EXPLANATIONS, code)) return HARNESS_LIMIT_EXPLANATIONS[code];
  if (code === "resource_not_admitted") {
    return "Model capacity is unavailable. This model step did not start. Check available resources, wait for active work to finish, and review saved activity before retrying.";
  }
  if (code === "upstream_status") {
    if (statusCode === 413) return "The provider rejected the size of this request (HTTP 413). Its request or plan limit can be smaller than the model context. Use less included history or evidence, or another authorized connection. Saved history is preserved; no automatic resend was made.";
    if (statusCode === 429) return "The provider returned HTTP 429. This can mean an account rate limit or busy provider capacity. Use an authorized backup or wait for availability. Review saved activity before retrying completed work.";
    if (Number.isInteger(statusCode) && statusCode >= 100 && statusCode <= 599) {
      return `The provider returned HTTP ${statusCode}. Review this connection's account access and limits, and saved activity before retrying completed work.`;
    }
    return "The provider rejected this request. Check your account's credits, sign-in and model access in Connections. Review saved activity before retrying completed work.";
  }
  if (code === "output_budget_exhausted") {
    return "The model reached its output limit before finishing. Review the saved activity and any partial work before starting a follow-up.";
  }
  if (code === "context_budget_exhausted") {
    return "The instructions and tool history no longer fit this model's context. Saved history remains available. Use a larger context or a smaller task for follow-up work.";
  }
  if (code === "invalid_json_output") {
    return "The model did not return the required response format. Review the saved activity for details before starting a follow-up.";
  }
  if (code === "empty_response") {
    return "The model returned no final response. Check the saved activity for any completed work before starting a follow-up.";
  }
  if (code === "provider_failed") {
    return "The model provider stopped before completing this turn. Review saved activity for completed work, then retry or choose another provider.";
  }
  if (code === "unauthorized_tool_call") {
    return "The model asked for a tool it doesn't have, so this stopped. Nothing from that reply ran. Try again, or pick another model.";
  }
  if (code === "timeout") {
    return "The model stopped responding, so this call was ended. Work saved before that remains. Try again, or pick another model.";
  }
  if (code === "truncated_response") {
    return "The model's reply was cut off before it finished. Work saved before that remains. Try again, or pick another model.";
  }
  if (code === "provider_rate_limited") {
    return "The provider is limiting requests right now. Wait a moment and try again, or pick another model.";
  }
  if (code === "provider_account_unavailable") {
    return "This model's login has run out or lost its sign-in. Pick another model, or check the account in Connections.";
  }
  if (["provider_server_error", "provider_unavailable", "transport_error", "name_resolution_failed"].includes(code)) {
    return "The connection to the model failed before this finished. Work saved before that remains. Try again, or pick another model.";
  }
  if (code === "task_timeout") {
    return "This turn reached its time limit, so it stopped here. Its work so far is saved and the agent will see it. Press Carry on to continue from there.";
  }
  if (code === "workflow_timeout") {
    return "This workflow reached its time limit. Saved results remain available. Review them before starting a follow-up.";
  }
  return code === "tool_turn_limit"
    ? "This request reached its tool-step limit before finishing. Saved results remain available. Review them before starting a follow-up."
    : null;
}
// Source323a (A5, Part B): the lines of a workflow's job report that say a job was stopped and what it kept, as AR
// recorded them, or the one line that says the report is not available. One list for the workflow's page and for
// the Chat page's team-result card. A moved time limit is not a stop and gives no line. Anything that is not a
// report in the saved shape gives no line; the lines are shown as text. Source330a: and the line that says a step's
// route was gone and no other route was connected for it.
export function jobReportLines(report) {
  if (report === null || typeof report !== "object" || Array.isArray(report) || report.schema_version !== 1) return [];
  const said = (part) => (part !== null && typeof part === "object" && typeof part.line === "string" && part.line.trim()
    ? [part.line.trim().slice(0, 1000)] : []);
  const stops = Array.isArray(report.stops) ? report.stops : [];
  const lines = [...said(report.unavailable), ...said(report.restart), ...said(report.route_gone),
    ...stops.flatMap(said), ...said(report.no_end), ...said(report.unread)];
  const earlier = Number.isSafeInteger(report.stop_count) ? report.stop_count - stops.length : 0;
  if (earlier > 0) lines.push(`${earlier} earlier stopped job${earlier === 1 ? " is" : "s are"} in AR's record of this `
    + "workflow and not listed here.");
  return lines;
}
// Part B: the same lines, read from the result notice AR itself wrote for exactly this workflow. Rocko's answer is
// never read for them.
export function teamResultStopLines(content, workflowId) {
  let notice;
  try { notice = JSON.parse(content); } catch { return []; }
  if (notice === null || typeof notice !== "object" || notice.origin !== "workflow.completion"
      || typeof workflowId !== "string" || notice.completion?.workflow_id !== workflowId) return [];
  return jobReportLines(notice.job_report);
}
// Plain names for what a stopped turn finished. The saved receipt stays the record; this is only its reading.
export function savedWorkLines(raw) {
  let value;
  try { value = JSON.parse(raw); } catch { return []; }
  if (!Array.isArray(value?.completed_actions)) return [];
  const counts = new Map();
  for (const action of value.completed_actions) {
    const name = String(action?.tool_id ?? "").split(".").at(-1).replaceAll("_", " ");
    if (name) counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  const lines = [...counts].map(([name, count]) => count > 1 ? `${name} (${count})` : name);
  if (Number.isSafeInteger(value.omitted_actions) && value.omitted_actions > 0) lines.push(`and ${value.omitted_actions} earlier`);
  return lines;
}
function duration(ms) {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}
function metric(value) { return typeof value === "number" && Number.isFinite(value) && value >= 0; }
export function savedSummaryLines(raw, status) {
  const lines = [STATUS_LABELS[status] || "Saved turn"];
  let value;
  try { value = JSON.parse(raw); } catch { return lines; }
  if (value?.status !== status || value?.metrics_scope !== "final_model_response") return lines;
  const result = value.result;
  if (result && typeof result === "object") {
    const model = typeof result.observed_model === "string" && text(result.observed_model, 512)
      ? result.observed_model : "Unknown model";
    lines.push(`Final model response · ${model}${metric(result.latency_ms) ? ` · ${duration(result.latency_ms)}` : ""}`);
    const usage = result.usage;
    const parts = [];
    if (Number.isSafeInteger(usage?.prompt_tokens) && usage.prompt_tokens >= 0) parts.push(`${usage.prompt_tokens.toLocaleString()} input tokens`);
    if (Number.isSafeInteger(usage?.completion_tokens) && usage.completion_tokens >= 0) parts.push(`${usage.completion_tokens.toLocaleString()} output tokens`);
    if (metric(result.first_output_ms)) parts.push(`Observed output ${duration(result.first_output_ms)}`);
    if (parts.length) lines.push(parts.join(" · "));
    lines.push("Metrics cover the final model call.");
    if (metric(result.first_output_ms)) lines.push("Output timing is adapter-observed. Buffered CLIs report a completed response, not the first generated token.");
  } else if (value.failure && typeof value.failure.error_code === "string" && text(value.failure.error_code, 256)) {
    lines.push((value.failure.error_code === "context_budget_exhausted" && value.failure.chat_window_message) ||
      (["output_budget_exhausted", "output_limit_changed"].includes(value.failure.error_code) && value.failure.output_limit_message) ||
      requestFailureExplanation(value.failure.error_code, value.failure.status_code) || value.failure.error_code.replaceAll("_", " "));
  } else if (status === "waiting_approval") {
    lines.push("This turn has a saved approval request.");
  }
  return lines;
}

function renderSummary(target, raw, status) {
  const lines = savedSummaryLines(raw, status);
  const details = node("details", "activity-detail");
  details.append(node("summary", "", "Summary details"), node("pre", "activity-diagnostic", raw));
  target.replaceChildren(node("strong", "", lines[0]),
    ...lines.slice(1).map((line) => node("p", "activity-note", line)), details);
}

export function createSavedActivityPanel(applicationClient) {
  const root = node("details", "saved-chat-activity");
  root.append(node("summary", "", "Saved records"));
  const note = node("p", "activity-note", "Recorded model and tool events. Preparation alone does not prove completion. CLI-internal steps may not have individual Agent Rocko receipts.");
  const status = node("p", "activity-note");
  status.setAttribute("role", "status");
  const summary = node("div", "saved-activity-summary");
  const list = node("ol", "activity-list");
  list.setAttribute("aria-label", "Saved model and tool records");
  const controls = node("div", "activity-controls");
  const reload = node("button", "button secondary", "Reload saved records");
  const next = node("button", "button secondary", "Next records");
  reload.type = next.type = "button";
  next.hidden = true;
  controls.append(reload, next);
  root.append(note, status, summary, list, controls);
  let selected = null, controller = null, visible = false, disposed = false, page = null, attempted = false, onlyIssues = false;
  const applyFilter = () => {
    for (const item of list.children) item.hidden = onlyIssues && !["failed", "unconfirmed"].includes(item.dataset.status);
  };
  function cancel() {
    if (controller) { controller.abort(); attempted = false; }
    controller = null; reload.disabled = next.disabled = false;
  }
  async function read(afterSequence = 0) {
    if (disposed || !visible || !root.open || !selected) return;
    cancel();
    const active = new AbortController();
    controller = active;
    attempted = true;
    const { capsule, requestId } = selected;
    reload.disabled = next.disabled = true;
    status.textContent = "Reading saved records…";
    try {
      const query = new URLSearchParams({ action: "saved_chat_activity", capsule_id: capsule.capsuleId,
        request_id: requestId, after_sequence: String(afterSequence) });
      const result = validateSavedActivity(await applicationClient.invoke(`${PATH}?${query}`,
        { method: "GET", signal: active.signal }), capsule, requestId, afterSequence);
      if (controller !== active || disposed || !visible || !root.open) return;
      page = result;
      renderSummary(summary, result.summary, result.status);
      list.replaceChildren(...result.entries.map((entry) => {
        const item = node("li", "activity-row");
        item.dataset.status = entry.status;
        const details = node("details", "activity-detail");
        const heading = node("summary", "");
        heading.append(node("span", "activity-name", entry.label),
          node("span", "activity-duration", new Date(entry.occurred_at_ns / 1e6).toLocaleString()));
        details.append(heading, node("pre", "activity-diagnostic",
          `${entry.detail}\n\nEvent ${entry.sequence} · ${entry.event_hash}`));
        item.append(details);
        return item;
      }));
      applyFilter();
      status.textContent = result.stream_sequence === 0
        ? "Saved turn summary. No Agent Rocko tool-operation records are available for this turn."
        : `Read records ${afterSequence + 1}–${result.next_sequence} of ${result.stream_sequence}. ${result.has_more ? "More records available." : "End of saved records."}`;
      next.hidden = !result.has_more;
    } catch (error) {
      if (controller !== active || disposed || !visible || !root.open) return;
      page = null;
      summary.textContent = "";
      list.replaceChildren();
      next.hidden = true;
      status.textContent = formatDebugError(error, "Saved activity could not be verified or read. Reload to try again.");
    } finally {
      if (controller === active) { controller = null; reload.disabled = next.disabled = false; }
    }
  }
  root.addEventListener("toggle", () => {
    if (!root.open) cancel();
    else if (!attempted && !controller) void read();
  });
  reload.addEventListener("click", () => void read());
  next.addEventListener("click", () => { if (page?.has_more) void read(page.next_sequence); });
  return { element: root,
    debugContext() { return { requestId: selected?.requestId,
      capsuleId: selected?.capsule?.capsuleId, sessionId: selected?.capsule?.sessionId,
      status: page?.status, steps: page?.entries ?? [], savedPage: page }; },
    setIssuesOnly(value) { onlyIssues = value; applyFilter(); },
    select(capsule, requestId) {
      if (selected?.capsule.capsuleId === capsule.capsuleId && selected?.capsule.sessionId === capsule.sessionId && selected?.requestId === requestId) return;
      cancel(); page = null; attempted = false; selected = { capsule, requestId };
      summary.textContent = ""; list.replaceChildren(); next.hidden = true; status.textContent = "";
    },
    setVisible(value, expand = false) {
      visible = value;
      if (!visible) { cancel(); return; }
      if (expand) root.open = true;
      if (root.open && !attempted && !controller) void read();
    },
    dispose() { disposed = true; cancel(); selected = null; page = null; list.replaceChildren(); }
  };
}
