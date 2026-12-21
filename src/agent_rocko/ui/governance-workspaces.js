"use strict";
import { promotionReadinessSummary } from "./self-build-readiness.js";
import { createAgentProfilePanel } from "./agent-profile-panel.js";
import { createModelRouteSelectionPanel } from "./model-route-selection-panel.js";

const ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}$/;
const SHA256 = /^[0-9a-f]{64}$/;
const TERMINAL = new Set(["completed", "failed", "cancelled", "archived"]);
const CAPSULE_TRANSITIONS = Object.freeze({
  active: ["waiting", "paused", "passivated", "completed", "failed", "cancelled"],
  waiting: ["active", "paused", "passivated", "completed", "failed", "cancelled"],
  paused: ["active", "passivated", "cancelled"],
  passivated: ["active", "cancelled", "archived"],
  completed: ["archived"], failed: ["archived"], cancelled: ["archived"], archived: []
});
const GOAL_TRANSITIONS = Object.freeze({
  planned: ["active", "cancelled"], active: ["blocked", "completed", "cancelled"],
  blocked: ["active", "cancelled"], completed: [], cancelled: []
});
const MESSAGE_TRANSITIONS = Object.freeze({
  queued: ["delivered", "rejected", "expired", "cancelled"],
  delivered: ["acknowledged", "rejected", "expired", "cancelled"],
  acknowledged: [], rejected: [], expired: [], cancelled: []
});
const CHECKPOINT_TRIGGERS = Object.freeze(["manual", "high_watermark", "provider_switch", "passivation", "handoff", "recovery"]);
const VISIBILITY_PERMISSIONS = Object.freeze([
  "discover", "view_resource_metadata", "receive_summary", "read_content",
  "send_messages", "publish_content", "delegate_objective", "adjust_budget",
  "control_lifecycle", "change_authority", "archive_export"
]);
const WORKER_ROUTING_PHASES = Object.freeze([
  "operation.repository-analysis.worker",
  "operation.reasoning.worker",
  "operation.pre-mortem.worker",
  "operation.debate.worker",
  "operation.synthesis.worker",
  "operation.orchestration.worker",
  "operation.application-service.worker",
  "operation.repository-tool.worker",
  "operation.repository-locate.worker",
  "operation.repository-author.worker",
  "operation.ui-author.worker",
  "operation.test-author.worker",
  "operation.docs-drift.worker",
  "operation.repository-validation.worker",
  "operation.repository-self-build.worker",
  "operation.repository-specialist.worker",
  "operation.context-history.worker",
  "operation.creative.comfy-qualification.worker",
  "operation.creative.comfy.worker",
  "operation.creative.gpu-model.worker",
  "operation.creative.omni-audio.worker",
  "operation.creative.omni-model.worker",
  "operation.creative.tts.worker",
  "operation.browser-control.worker",
  "operation.connector-observation.worker",
  "operation.connector.github.worker",
  "operation.tts-observation.worker",
  "operation.omni-comfy-observation.worker",
  "operation.vme-media-observation.worker",
  "operation.creator-orchestration.worker",
  "operation.vme.effects.worker",
  "operation.vme.local-endpoint.worker",
  "operation.vme.music-video.worker",
  "operation.vme.omni-media.worker",
  "operation.vme.tts-narration.worker",
  "operation.vme.video-direction.worker"
]);
const REVIEWER_ROUTING_PHASES = Object.freeze([
  "operation.repository-analysis.reviewer",
  "operation.repository-tool.reviewer",
  "operation.specialist-review.reviewer",
  "operation.api-contract.reviewer",
  "operation.completion.reviewer",
  "operation.persistence.reviewer",
  "operation.ui-ux.reviewer",
  "operation.creative.omni-capability-audit.reviewer",
  "operation.vme.critic.reviewer"
]);

const ROUTING_PHASE_LABELS = Object.freeze({
  "operation.repository-analysis.worker": "Analyze a task",
  "operation.reasoning.worker": "Reasoning · No tools",
  "operation.orchestration.worker": "Coordinate a team",
  "operation.application-service.worker": "Use app services",
  "operation.repository-tool.worker": "Work with project files",
  "operation.repository-author.worker": "Write code",
  "operation.repository-validation.worker": "Validate code and tests",
  "operation.repository-self-build.worker": "Build and check Agent Rocko changes",
  "operation.repository-specialist.worker": "Specialist code analysis",
  "operation.context-history.worker": "Search conversation history",
  "operation.creative.comfy-qualification.worker": "Check ComfyUI readiness",
  "operation.creative.comfy.worker": "Create with ComfyUI",
  "operation.creative.gpu-model.worker": "Manage creative GPU models",
  "operation.creative.omni-audio.worker": "Create Omni audio",
  "operation.creative.omni-model.worker": "Manage Omni models",
  "operation.creative.tts.worker": "Generate speech",
  "operation.browser-control.worker": "Browse and use web pages",
  "operation.connector-observation.worker": "Inspect connected services",
  "operation.connector.github.worker": "Work with GitHub",
  "operation.tts-observation.worker": "Inspect speech jobs",
  "operation.omni-comfy-observation.worker": "Inspect Omni and ComfyUI jobs",
  "operation.vme-media-observation.worker": "Inspect editor projects and media",
  "operation.creator-orchestration.worker": "Coordinate creative work",
  "operation.vme.effects.worker": "Add video effects",
  "operation.vme.local-endpoint.worker": "Use local creative endpoints",
  "operation.vme.music-video.worker": "Create a music video",
  "operation.vme.omni-media.worker": "Use Omni media in the editor",
  "operation.vme.tts-narration.worker": "Add narration to a video",
  "operation.vme.video-direction.worker": "Plan and direct a video",
  "operation.workspace-edit.worker": "Edit project files",
  "operation.pre-mortem.worker": "Plan risks",
  "operation.debate.worker": "Compare arguments",
  "operation.synthesis.worker": "Combine findings",
  "operation.ui-author.worker": "UI implementation",
  "operation.test-author.worker": "Test implementation",
  "operation.docs-drift.worker": "Documentation accuracy",
  "operation.repository-locate.worker": "Find code",
  "operation.repository-analysis.reviewer": "General review",
  "operation.repository-tool.reviewer": "Review workspace files and test results",
  "operation.specialist-review.reviewer": "Safety and permissions",
  "operation.api-contract.reviewer": "API contracts",
  "operation.completion.reviewer": "Completion and integration",
  "operation.persistence.reviewer": "State and recovery",
  "operation.ui-ux.reviewer": "UI and accessibility",
  "operation.creative.omni-capability-audit.reviewer": "Omni capabilities",
  "operation.vme.critic.reviewer": "Video critique"
});

function el(tagName, className = "", value = null) {
  const node = document.createElement(tagName);
  if (className) node.className = className;
  if (value !== null && value !== undefined) node.textContent = String(value);
  return node;
}

function button(label, { primary = false, danger = false, disabled = false } = {}) {
  const node = el("button", `button ${primary ? "primary" : "secondary"}${danger ? " danger" : ""}`, label);
  node.type = "button"; node.disabled = disabled;
  return node;
}

function field(label, control, help = "") {
  control.setAttribute("aria-label", label);
  if (help) control.setAttribute("aria-description", help);
  const shell = el("label", "creator-field");
  shell.append(el("span", "creator-field-label", label));
  if (help) shell.append(el("small", "creator-field-help", help));
  shell.append(control);
  return shell;
}

function input(value = "", placeholder = "") {
  const node = el("input", "creator-input"); node.value = value; node.placeholder = placeholder; node.maxLength = 16_384; return node;
}

function textarea(value = "", rows = 5, placeholder = "") {
  const node = el("textarea", "creator-input creator-textarea"); node.value = value; node.rows = rows; node.placeholder = placeholder; node.maxLength = 262_144; return node;
}

function select(values, selected = null) {
  const node = el("select", "creator-input");
  values.forEach(([value, label = value]) => { const option = el("option", "", label); option.value = value; option.selected = selected === value; node.append(option); });
  return node;
}

function panel(kicker, title, copy = "") {
  const node = el("section", "panel governance-control-panel");
  node.append(el("span", "panel-kicker", kicker), el("h3", "", title));
  if (copy) node.append(el("p", "", copy));
  return node;
}

function compactControls(stack, { initialOpenHeading = null } = {}) {
  const labels = {
    "Create a durable goal": "New goal",
    "Create a reviewed operation plan": "Plan tasks",
    "Run an existing operation": "Run tasks",
    "Control one exact operation": "Manage a run",
    "Create a child capsule": "Add an agent",
    "Create a durable team": "New team",
    "Send a durable message": "Send a message",
    "Commit a verified context checkpoint": "Save context checkpoint",
    "Rebind this idle session to installed routing": "Update model routing",
    "Grant explicit scoped authority": "Share access",
    "Retire this agent and its idle children": "Retire agent & children"
  };
  const sections = [...stack.children].map((panel) => {
    const heading = [...panel.children].find((node) => node.tagName === "H3");
    if (!heading) return panel;
    const section = el("details", "governance-section");
    if (heading.textContent === initialOpenHeading) section.open = true;
    const summary = el("summary", "", labels[heading.textContent] || heading.textContent);
    section.append(summary, panel);
    return section;
  });
  stack.replaceChildren(...sections);
  return stack;
}

function ids(value, fieldName, { allowEmpty = true } = {}) {
  const result = String(value).split(/[\s,]+/).map((item) => item.trim()).filter(Boolean);
  if (!allowEmpty && result.length === 0) throw new TypeError(`${fieldName} needs at least one identifier`);
  if (result.length > 256 || result.some((item) => !ID.test(item)) || new Set(result).size !== result.length) throw new TypeError(`${fieldName} must contain unique bounded identifiers`);
  return result;
}

function id(value, fieldName) {
  const selected = String(value).trim();
  if (!ID.test(selected)) throw new TypeError(`${fieldName} must be a bounded opaque identifier`);
  return selected;
}

function nonempty(value, fieldName, maximum = 16_384) {
  const selected = String(value).trim();
  if (!selected || new TextEncoder().encode(selected).byteLength > maximum) throw new TypeError(`${fieldName} must be bounded nonempty text`);
  return selected;
}

function whole(value, fieldName, minimum, maximum) {
  const selected = Number(String(value).trim());
  if (!Number.isSafeInteger(selected) || selected < minimum || selected > maximum) throw new TypeError(`${fieldName} must be between ${minimum} and ${maximum}`);
  return selected;
}

function epochNanoseconds() {
  return (BigInt(Date.now()) * 1_000_000n).toString();
}

function epochWire(value, fieldName, { optional = false } = {}) {
  const selected = String(value).trim();
  if (!selected && optional) return null;
  if (selected.length > 19 || !/^\d+$/.test(selected) || BigInt(selected) < 1n || BigInt(selected) > 9_223_372_036_854_775_807n) {
    throw new TypeError(`${fieldName} must be an exact positive epoch-nanosecond decimal`);
  }
  return selected;
}

// The calendar is millisecond precision; the decimal wire value remains exact.
// Calendar edits keep any retained sub-millisecond fraction unless it is edited explicitly.
function epochEditor(title, { optional = false, value = "" } = {}) {
  const root = el("div", "work-stack");
  const calendar = input(); calendar.type = "datetime-local"; calendar.step = "0.001";
  const exact = input(); exact.inputMode = "numeric"; exact.maxLength = 19;
  const advanced = el("details"); advanced.append(el("summary", "", "Scheduled time"), field(`${title} (epoch ns)`, exact));
  const notice = el("small", "creator-field-help", `Your local time (${Intl.DateTimeFormat().resolvedOptions().timeZone}).${optional ? " Leave blank for none." : ""} Exact nanoseconds are retained.`);
  root.append(field(title, calendar), notice, advanced);
  const localValue = (wire) => {
    if (!wire) return "";
    const date = new Date(Number(BigInt(epochWire(wire, title)) / 1_000_000n));
    const pad = (n, width = 2) => String(n).padStart(width, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
  };
  const set = (wire) => {
    exact.value = wire === null ? "" : String(wire);
    calendar.value = localValue(exact.value);
  };
  exact.addEventListener("input", () => {
    try { calendar.value = localValue(exact.value); }
    catch { calendar.value = ""; }
  });
  calendar.addEventListener("input", () => {
    if (!calendar.value) { exact.value = ""; return; }
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,3}))?)?$/.exec(calendar.value);
    const date = new Date(calendar.value), ms = date.getTime();
    const parts = match && [Number(match[1]), Number(match[2]), Number(match[3]), Number(match[4]),
      Number(match[5]), Number(match[6] || 0), Number((match[7] || "").padEnd(3, "0"))];
    const actual = [date.getFullYear(), date.getMonth() + 1, date.getDate(), date.getHours(),
      date.getMinutes(), date.getSeconds(), date.getMilliseconds()];
    // Reject impossible local times, including the skipped hour at a DST change.
    if (!parts || !Number.isSafeInteger(ms) || ms < 1 || parts.some((part, i) => part !== actual[i])) {
      exact.value = ""; return;
    }
    let remainder = 0n;
    try { remainder = BigInt(epochWire(exact.value, title)) % 1_000_000n; } catch { /* new value */ }
    exact.value = (BigInt(ms) * 1_000_000n + remainder).toString();
  });
  set(value);
  return { root, set, value: () => epochWire(exact.value, title, { optional }),
    exportDraft: () => ({ calendar: calendar.value, exact: exact.value, open: advanced.open === true }),
    restoreDraft(draft) {
      if (!draft || typeof draft.calendar !== "string" || typeof draft.exact !== "string") return;
      calendar.value = draft.calendar; exact.value = draft.exact; advanced.open = draft.open === true;
    } };
}

function intervalSeconds(value) {
  const text = String(value).trim();
  if (!/^[0-9]{1,10}(?:\.[0-9]{1,9})?$/.test(text)) {
    throw new TypeError("Interval must be positive seconds with at most 9 decimal places");
  }
  const [whole, fraction = ""] = text.split(".");
  return epochWire((BigInt(whole) * 1_000_000_000n + BigInt(fraction.padEnd(9, "0"))).toString(), "Interval");
}

function secondsFromNanoseconds(value) {
  const ns = BigInt(epochWire(value, "Interval"));
  const fraction = String(ns % 1_000_000_000n).padStart(9, "0").replace(/0+$/, "");
  return `${ns / 1_000_000_000n}${fraction ? "." + fraction : ""}`;
}

function sha256(value, fieldName) {
  const selected = String(value).trim().toLowerCase();
  if (!SHA256.test(selected)) throw new TypeError(`${fieldName} must be SHA-256 hex`);
  return selected;
}

function validateHostTestCommand(command, role, phase) {
  if (role !== 'worker' || phase !== 'operation.workspace-edit.worker') throw new Error('Host tests require the workspace-edit worker phase.');
  const args = command.arguments;
  const bytes = value => new TextEncoder().encode(value).length;
  if (!['python', 'bash'].includes(command.runtime) || !Array.isArray(args) || args.length < 1 || args.length > 32
      || args.some(value => typeof value !== 'string' || value.includes('\0') || bytes(value) > 4096)
      || args.reduce((sum, value) => sum + bytes(value), 0) > 16384) {
    throw new Error('Use 1-32 exact granted Python or Bash arguments within the size limit, without NUL characters.');
  }
  return { runtime: command.runtime, arguments: [...args], timeout_seconds: whole(command.timeout_seconds, 'Test timeout', 1, 1800) };
}

export function normalizeOperationWorkloads(rows) {
  if (!Array.isArray(rows) || rows.length < 2 || rows.length > 64) throw new TypeError("Operations need 2–64 workload rows");
  const normalized = rows.map((row, index) => {
    const role = row.role;
    if (!["worker", "reviewer"].includes(role)) throw new TypeError(`Workload ${index + 1} role is unsupported`);
    const routingPhase = id(row.routingPhase, `Workload ${index + 1} routing phase`);
    if (!routingPhase.endsWith(role === "worker" ? ".worker" : ".reviewer")) throw new TypeError(`Workload ${index + 1} routing phase must end in .${role}`);
    return {
      workload_id: id(row.workloadId, `Workload ${index + 1} ID`),
      capsule_id: id(row.capsuleId, `Workload ${index + 1} capsule`),
      role,
      routing_phase: routingPhase,
      prompt: nonempty(row.prompt, `Workload ${index + 1} prompt`, 256 * 1024),
      depends_on: ids(row.dependsOn, `Workload ${index + 1} dependencies`),
      max_output_tokens: whole(row.maxOutputTokens, `Workload ${index + 1} maximum output tokens`, 1, 48 * 1024),
      ...(row.testCommand ? { test_command: validateHostTestCommand(row.testCommand, role, routingPhase) } : {}),
      ...(row.reasoningEffort ? {reasoning_effort: (() => {
        if (row.testCommand || !['none','low','medium','high'].includes(row.reasoningEffort)) throw new TypeError('Invalid local model thinking control');
        return row.reasoningEffort;
      })()} : {})
    };
  });
  const identities = normalized.map((row) => row.workload_id);
  if (new Set(identities).size !== identities.length) throw new TypeError("Workload IDs must be unique");
  const known = new Set(identities);
  const workers = new Set(normalized.filter((row) => row.role === "worker").map((row) => row.workload_id));
  const reviewers = normalized.filter((row) => row.role === "reviewer");
  if (!workers.size || !reviewers.length) throw new TypeError("An operation needs at least one worker and one independent reviewer");
  normalized.forEach((row, index) => {
    if (row.depends_on.some((dependency) => !known.has(dependency) || dependency === row.workload_id)) throw new TypeError(`Workload ${index + 1} dependencies are invalid`);
    if (row.role === "reviewer" && (!row.depends_on.length || row.depends_on.some((dependency) => !workers.has(dependency)))) throw new TypeError(`Reviewer ${row.workload_id} must depend directly on worker workloads`);
  });
  const reviewed = new Set(reviewers.flatMap((row) => row.depends_on));
  if ([...workers].some((workerId) => !reviewed.has(workerId))) throw new TypeError("Every worker needs independent reviewer coverage");
  return normalized;
}

function exactJson(value) {
  return JSON.stringify(value, null, 2);
}

function errorCopy(error) {
  return error?.message || String(error || "Unknown error");
}

function reviewedForm({ kicker, title, copy, fields, buildPayload, invoke, resultNotice, onCommitted, notify, reportError, danger = false }) {
  const root = panel(kicker, title, copy);
  const grid = el("div", "creator-form-grid two");
  fields.forEach((item) => grid.append(item));
  const preview = el("pre", "media-json governance-review-preview", "Review the request before running it.");
  const notice = el("p", "creator-field-help", "No request has been sent.");
  notice.setAttribute("role", "status");
  const review = button("Review request");
  const execute = button("Run reviewed request", { primary: !danger, danger, disabled: true });
  const actions = el("div", "operation-detail-actions"); actions.append(review, execute);
  let approvedSignature = null;
  let busy = false;
  const invalidate = () => { approvedSignature = null; execute.disabled = true; preview.textContent = "Settings changed. Review them again before continuing."; };
  root.addEventListener("input", invalidate);
  root.addEventListener("change", invalidate);
  review.addEventListener("click", () => {
    try {
      const payload = buildPayload();
      approvedSignature = JSON.stringify(payload);
      preview.textContent = exactJson(payload);
      execute.disabled = false;
      notice.textContent = "Reviewed locally. Nothing has been sent yet.";
    } catch (error) {
      approvedSignature = null; execute.disabled = true; notice.textContent = errorCopy(error);
    }
  });
  execute.addEventListener("click", async () => {
    if (busy) return;
    let payload;
    try { payload = buildPayload(); } catch (error) { notice.textContent = errorCopy(error); return; }
    if (approvedSignature === null || JSON.stringify(payload) !== approvedSignature) {
      execute.disabled = true; notice.textContent = "The reviewed request is stale. Review it again."; return;
    }
    busy = true; execute.disabled = true; review.disabled = true; root.setAttribute("aria-busy", "true"); notice.textContent = "Applying the settings you reviewed…";
    try {
      const result = await invoke(payload);
      preview.textContent = exactJson(result).slice(0, 16_000);
      const resultMessage = resultNotice?.(result);
      if (resultMessage) {
        notice.textContent = resultMessage;
      } else if (payload.action === "control_operation" && payload.control === "steer") {
        notice.textContent = "Direction saved for the next dispatch. Work already running may finish on earlier instructions. Final review must use the latest direction.";
      } else {
        notice.textContent = "The reviewed request completed. Durable state is refreshing.";
        notify?.(`${title} completed`);
      }
      await onCommitted?.();
    } catch (error) {
      notice.textContent = errorCopy(error); reportError?.(title, error);
      approvedSignature = null; review.disabled = false;
    } finally {
      busy = false; root.removeAttribute("aria-busy");
      approvedSignature = null; review.disabled = false;
    }
  });
  root.append(grid, actions, notice, preview);
  return root;
}

function exactArgumentEditor(initial = [''], onChange = () => {}) {
  if (!Array.isArray(initial) || initial.length > 32 || initial.some(value => typeof value !== 'string')) {
    throw new Error('Saved test arguments must be an array of at most 32 strings.');
  }
  const root = el('div', 'work-stack'), entries = [], list = el('div', 'work-stack');
  const addButton = button('Add Python argument'); let ordinal = 0;
  const add = value => {
    if (entries.length >= 32) return;
    const control = textarea(value, 2), row = el('div', 'work-stack');
    const remove = button('Remove argument');
    // Browsers normalize textarea CRLF to LF. Retain exact saved bytes until edited.
    const entry = {control, row, original: value, displayed: control.value}; entries.push(entry);
    row.append(field(`Python argument ${++ordinal}`, control, 'One argument; spaces, empty text and line breaks are preserved.'), remove);
    remove.addEventListener('click', () => { entries.splice(entries.indexOf(entry), 1); row.remove(); addButton.disabled = false; onChange(); });
    list.append(row); addButton.disabled = entries.length >= 32;
  };
  for (const value of initial) add(value);
  addButton.addEventListener('click', () => { add(''); onChange(); });
  root.append(list, addButton);
  return {root, value: () => entries.map(entry => entry.control.value === entry.displayed ? entry.original : entry.control.value)};
}

export function workloadEditor(projection, graph, { compact = false, initialDraft = null, allowHostTests = false } = {}) {
  const root = el("section", "governance-workload-editor");
  const rowsRoot = el("div", "work-stack");
  const rows = [];
  const nextOrdinal = { worker: 1, reviewer: 1 };
  const ownerId = projection.capsule.capsule_id;
  const capsules = Array.isArray(graph?.capsules)
    ? graph.capsules
    : [projection.capsule, ...(projection.children ?? [])];
  const byId = new Map(capsules.filter((capsule) => capsule?.capsule_id)
    .map((capsule) => [capsule.capsule_id, capsule]));
  const isDescendant = (capsule) => {
    if (!ownerId || capsule.capsule_id === ownerId) return false;
    const seen = new Set([capsule.capsule_id]);
    let parentId = capsule.parent_capsule_id;
    for (let depth = 0; depth < 32; depth += 1) {
      if (!parentId || seen.has(parentId)) return false;
      if (parentId === ownerId) return true;
      seen.add(parentId);
      parentId = byId.get(parentId)?.parent_capsule_id;
    }
    return false;
  };
  const choices = (role) => [...byId.values()]
    .filter((capsule) => ["active", "waiting"].includes(capsule.status) && isDescendant(capsule))
    .filter((capsule) => role === "reviewer"
      ? capsule.capsule_kind === "reviewer"
      : ["worker", "sub_orchestrator"].includes(capsule.capsule_kind))
    .map((capsule) => [capsule.capsule_id, `${capsule.name || capsule.capsule_id} · ${capsule.capsule_kind}`]);
  const canCoordinate = (capsuleId) => {
    const capsule = byId.get(capsuleId);
    return capsule?.capsule_kind === "sub_orchestrator" && capsule.can_create_children === true &&
      Number.isInteger(capsule.max_descendant_depth) && capsule.max_descendant_depth > 0 &&
      Array.isArray(capsule.capability_ids) && capsule.capability_ids.includes("orchestrators.manage");
  };
  const refreshCoordinationChoice = (row) => {
    const option = [...row.routingPhase.children].find((item) => item.value === "operation.orchestration.worker");
    if (!option) return;
    const allowed = canCoordinate(row.capsule.value);
    option.disabled = !allowed;
    option.textContent = allowed ? "Coordinate a team" : "Coordinate a team (choose a coordinator)";
  };
  const actions = el("div", "operation-detail-actions");
  const addWorker = button("Add worker");
  const addReviewer = button("Add reviewer");
  const updateLimit = () => {
    addWorker.disabled = rows.length >= 64;
    addReviewer.disabled = rows.length >= 64;
  };
  const dispatchChange = () => {
    if (typeof root.dispatchEvent === "function" && typeof Event === "function") {
      root.dispatchEvent(new Event("input", { bubbles: true }));
    }
  };

  function add(role, draft = null) {
    if (rows.length >= 64) return;
    const usedIds = new Set(rows.map((row) => row.workloadId.value.trim()));
    let ordinal;
    for (let attempt = 0; attempt < 65; attempt += 1) {
      const candidate = nextOrdinal[role]++;
      if (!usedIds.has(`${role}-${candidate}`)) {
        ordinal = candidate;
        break;
      }
    }
    if (ordinal === undefined) throw new Error("No unique task ID is available.");
    const routingPhases = role === "reviewer" ? REVIEWER_ROUTING_PHASES :
      [...new Set([...WORKER_ROUTING_PHASES, ...(allowHostTests ? ["operation.workspace-edit.worker"] : [])])];
    const agentChoices = choices(role);
    const row = {
      role,
      workloadId: input(`${role}-${ordinal}`),
      capsule: select(agentChoices.length ? agentChoices : [["", "No agent available"]]),
      routingPhase: select(routingPhases.map((phase) => [phase,
        ROUTING_PHASE_LABELS[phase] ?? (phase === "operation.reasoning.worker" ? "Reasoning · No tools" : phase)])),
      prompt: textarea("", 4, role === "reviewer" ? "Review the worker output against the acceptance criteria." : "Complete this assigned task."),
      dependsOn: input(role === "reviewer" ? rows.filter((item) => item.role === "worker").map((item) => item.workloadId.value).join(", ") : ""),
      maxOutputTokens: input(role === "reviewer" ? "4096" : "8192"),
      reasoningEffort: select([["", "Engine default"], ["none", "Off"], ["low", "Low"], ["medium", "Medium"], ["high", "High"]], draft?.reasoningEffort || "")
    };
    if (draft) {
      for (const [name, control] of [["workloadId", row.workloadId], ["routingPhase", row.routingPhase],
        ["prompt", row.prompt], ["dependsOn", row.dependsOn], ["maxOutputTokens", row.maxOutputTokens]]) {
        if (typeof draft[name] === "string") control.value = draft[name];
      }
      if (typeof draft.capsuleId === "string") {
        if (!agentChoices.some(([id]) => id === draft.capsuleId)) {
          const unavailable = el("option", "", `Unavailable - ${draft.capsuleId || "choose an agent"}`);
          unavailable.value = draft.capsuleId; unavailable.disabled = true; row.capsule.append(unavailable);
        }
        row.capsule.value = draft.capsuleId;
      }
    }
    row.hostTest = input(); row.hostTest.type = 'checkbox'; row.hostTest.checked = draft?.hostTest === true;
    row.testArguments = exactArgumentEditor(draft?.testArguments, dispatchChange);
    row.testTimeout = input(draft?.testTimeout ?? '15'); row.testTimeout.type = 'number';
    row.testTimeout.min = '1'; row.testTimeout.max = '1800';
    const hostFields = el('div', 'work-stack');
    const syncHost = () => {
      hostFields.hidden = !row.hostTest.checked;
      row.routingPhase.disabled = row.hostTest.checked; row.maxOutputTokens.disabled = row.hostTest.checked;
      row.reasoningEffort.disabled = row.hostTest.checked;
      if (row.hostTest.checked) row.routingPhase.value = 'operation.workspace-edit.worker';
    };
    row.hostTest.addEventListener('change', syncHost); syncHost();
    row.capsule.addEventListener("change", () => refreshCoordinationChoice(row));
    refreshCoordinationChoice(row);
    row.maxOutputTokens.type = "number";
    row.maxOutputTokens.min = "1";
    row.maxOutputTokens.max = String(48 * 1024);
    const card = panel(role === "reviewer" ? "INDEPENDENT REVIEW" : "WORKLOAD", `${role === "reviewer" ? "Reviewer" : "Worker"} ${ordinal}`);
    const grid = el("div", "creator-form-grid two");
    const dependencyHelp = role === "reviewer" ? "Every worker must be covered by an independent reviewer." : "Optional worker dependencies.";
    if (compact) {
      grid.append(field("Agent", row.capsule), field("Assignment", row.prompt));
      const options = el("details", "work-stack");
      const summary = el("summary");
      summary.textContent = "Options";
      options.open = draft?.optionsOpen === true;
      row.options = options;
      const advanced = el("div", "creator-form-grid two");
      advanced.append(
        field("Task ID", row.workloadId),
        field("Phase", row.routingPhase, role === "reviewer" ? "Choose the review specialty. The model route is set on the agent." : "Choose the task's tools and instructions."),
        field("Output limit", row.maxOutputTokens, "Tokens per model call, including reasoning and tool requests. A short final reply still needs working room within the model's context."),
        field("Dependencies", row.dependsOn, dependencyHelp),
        field("Local model thinking", row.reasoningEffort, "Explicit request control for a Rocko-owned local HTTP route only. Leave Engine default for CLI, hosted and LM Studio routes.")
      );
      options.append(summary, advanced);
      card.append(grid, options);
    } else {
      grid.append(
        field("Task ID", row.workloadId),
        field("Agent", row.capsule, `Only ${role === "reviewer" ? "reviewer" : "worker or sub-orchestrator"} capsules are listed.`),
        field("Routing phase", row.routingPhase, role === "reviewer" ? "Choose the review specialty. The model route is set on the agent." : "Choose the task's tools and instructions."),
        field("Maximum output tokens", row.maxOutputTokens, "Per model call, including reasoning and tool requests. Keep enough working room within the model's context."),
        field("Prompt", row.prompt),
        field("Depends on workload IDs", row.dependsOn, dependencyHelp),
        field("Local model thinking", row.reasoningEffort, "For Rocko-owned local HTTP models only; leave Engine default for CLI, hosted and LM Studio routes.")
      );
      card.append(grid);
    }
    if (allowHostTests && role === 'worker') {
      hostFields.append(row.testArguments.root,
        field('Test timeout (seconds)', row.testTimeout, 'Must match the original chat permission, between 1 and 1800 seconds.'));
      card.append(field('Run granted tests without a model', row.hostTest,
        'Uses the original chat test permission and shared attempt limit. No model call. Independent review is still required.'), hostFields);
    } else if (row.hostTest.checked) {
      throw new Error('This editor cannot discard or run a host test descriptor. Open it as a workflow.');
    }
    const remove = button(compact ? "Remove" : "Remove workload", { danger: true });
    remove.addEventListener("click", () => {
      const index = rows.indexOf(row);
      if (index >= 0) rows.splice(index, 1);
      card.remove();
      updateLimit();
      dispatchChange();
    });
    card.append(remove);
    row.card = card;
    rows.push(row);
    rowsRoot.append(card);
    updateLimit();
    dispatchChange();
  }

  function updateScope(nextProjection, nextGraph) {
    if (nextProjection?.capsule?.capsule_id !== ownerId) {
      throw new Error("Assignment scope cannot change to another owner.");
    }
    const nextCapsules = Array.isArray(nextGraph?.capsules)
      ? nextGraph.capsules
      : [nextProjection.capsule, ...(nextProjection.children ?? [])];
    byId.clear();
    for (const capsule of nextCapsules) {
      if (capsule?.capsule_id) byId.set(capsule.capsule_id, capsule);
    }
    const available = { worker: choices("worker"), reviewer: choices("reviewer") };
    for (const row of rows) {
      const selectedId = row.capsule.value;
      const options = available[row.role];
      row.capsule.replaceChildren();
      if (!options.some(([id]) => id === selectedId)) {
        const unavailable = el("option");
        unavailable.value = selectedId;
        unavailable.textContent = selectedId ? `Unavailable · ${selectedId}` : "No agent available";
        unavailable.disabled = true;
        unavailable.selected = true;
        row.capsule.append(unavailable);
      }
      for (const [id, title] of options) {
        const option = el("option");
        option.value = id;
        option.textContent = title;
        row.capsule.append(option);
      }
      row.capsule.value = selectedId;
      refreshCoordinationChoice(row);
    }
  }

  if (Array.isArray(initialDraft) && initialDraft.length <= 64 &&
      initialDraft.every(row => row && ["worker", "reviewer"].includes(row.role))) {
    for (const row of initialDraft) add(row.role, row);
  } else {
    add("worker"); add("reviewer");
  }
  addWorker.addEventListener("click", () => add("worker"));
  addReviewer.addEventListener("click", () => add("reviewer"));
  actions.append(addWorker, addReviewer);
  root.append(rowsRoot, actions);
  return Object.freeze({
    root,
    updateScope,
    loadWorkloads: (workloads) => {
      if (!Array.isArray(workloads) || workloads.length < 2 || workloads.length > 64
          || workloads.some(row => !row || !['worker', 'reviewer'].includes(row.role))) {
        throw new TypeError('A workflow draft needs2–64 worker/reviewer assignments.');
      }
      const draft = workloads.map(row => ({role:row.role, workloadId:row.workload_id,
        capsuleId:row.capsule_id, routingPhase:row.routing_phase, prompt:row.prompt,
        dependsOn:row.depends_on.join(', '), maxOutputTokens:String(row.max_output_tokens), reasoningEffort:row.reasoning_effort || '',
        ...(row.test_command ? {hostTest:true, testArguments:[...row.test_command.arguments],
          testTimeout:String(row.test_command.timeout_seconds)} : {})}));
      rows.splice(0); rowsRoot.replaceChildren(); nextOrdinal.worker = 1; nextOrdinal.reviewer = 1;
      for (const row of draft) add(row.role, row);
    },
    exportDraft: () => rows.map(row => ({ role: row.role, workloadId: row.workloadId.value,
      capsuleId: row.capsule.value, routingPhase: row.routingPhase.value, prompt: row.prompt.value,
      dependsOn: row.dependsOn.value, maxOutputTokens: row.maxOutputTokens.value, reasoningEffort: row.reasoningEffort.value,
      optionsOpen: row.options?.open === true,
      ...(row.hostTest.checked ? {hostTest:true, testArguments:row.testArguments.value(), testTimeout:row.testTimeout.value} : {}) })),
    value: () => {
      const available = {
        worker: new Set(choices("worker").map(([id]) => id)),
        reviewer: new Set(choices("reviewer").map(([id]) => id))
      };
      for (const row of rows) {
        if (!available[row.role].has(row.capsule.value)) {
          throw new Error(`Choose an available agent for task ${row.workloadId.value}.`);
        }
        if (row.routingPhase.value === "operation.orchestration.worker" && !canCoordinate(row.capsule.value)) {
          throw new Error("Team coordination needs a coordinator with permission to create child agents.");
        }
      }
      return normalizeOperationWorkloads(rows.map((row) => ({
        role: row.role,
        workloadId: row.workloadId.value,
        capsuleId: row.capsule.value,
        routingPhase: row.routingPhase.value,
        prompt: row.prompt.value,
        dependsOn: row.dependsOn.value,
        maxOutputTokens: row.maxOutputTokens.value,
        reasoningEffort: row.hostTest.checked ? "" : row.reasoningEffort.value,
        ...(row.hostTest.checked ? {testCommand:{runtime:'python', arguments:row.testArguments.value(),
          timeout_seconds:row.testTimeout.value}} : {})
      })));
    }
  });
}

export function buildProcessGovernanceControls({ governanceClient, projection, graph = null, makeIdentity, onCommitted, notify, reportError, initialDraft = null }) {
  // Explicit bindings retain incomplete input without preserving a reviewed request.
  const bound = new Map(), editors = new Map();
  const bind = (name, control) => {
    bound.set(name, control);
    const value = initialDraft?.fields?.[name];
    if (typeof value === "string") {
      if (control.tagName === "SELECT" && ![...control.children].some(option => option.value === value)) {
        const unavailable = el("option", "", `Unavailable - ${value}`);
        unavailable.value = value; unavailable.disabled = true; control.append(unavailable);
      }
      control.value = value;
    }
    return control;
  };
  const retainEditor = (name, editor) => {
    editors.set(name, editor); editor.restoreDraft(initialDraft?.editors?.[name]); return editor;
  };
  const stack = el("section", "work-stack governance-controls");
  const capsule = projection.capsule;
  const goalId = bind("goalId", input("", "goal-research-brief"));
  const objective = bind("objective", textarea("", 4, "Describe the result you want and how completion should be checked."));
  const parentGoal = bind("parentGoal", input("", "Optional parent goal ID"));
  const acceptance = bind("acceptance", input("", "check-one, check-two"));
  const goalCommand = makeIdentity("goal-create");
  const goalDeadline = retainEditor("goalDeadline", epochEditor("Goal deadline", { optional: true }));
  stack.append(reviewedForm({
    kicker: "REVIEWED GOAL", title: "Create a durable goal",
    copy: "The selected agent owns this goal. An optional deadline is saved without rounding.",
    fields: [field("Goal ID", goalId), field("Objective", objective), field("Parent goal", parentGoal, "Optional"), field("Acceptance check IDs", acceptance, "Comma or space separated"), goalDeadline.root],
    buildPayload: () => ({ action: "create_goal", goal_id: id(goalId.value, "Goal ID"), owner_capsule_id: capsule.capsule_id, parent_goal_id: parentGoal.value.trim() ? id(parentGoal.value, "Parent goal") : null, objective: nonempty(objective.value, "Objective"), acceptance_check_ids: ids(acceptance.value, "Acceptance checks"), deadline_at_ns: goalDeadline.value(), command_id: goalCommand }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  if (projection.goals.length) {
    const selectedGoal = bind("selectedGoal", select(projection.goals.map((goal) => [goal.goal_id, `${goal.goal_id} · ${goal.state}`])));
    const nextState = bind("nextState", select([]));
    const repopulate = () => {
      const goal = projection.goals.find((item) => item.goal_id === selectedGoal.value);
      nextState.replaceChildren();
      (GOAL_TRANSITIONS[goal?.state] ?? []).forEach((value) => { const option = el("option", "", value); option.value = value; nextState.append(option); });
    };
    selectedGoal.addEventListener("change", repopulate); repopulate();
    if ([...nextState.children].some(option => option.value === initialDraft?.fields?.nextState)) nextState.value = initialDraft.fields.nextState;
    const command = makeIdentity("goal-transition");
    stack.append(reviewedForm({
      kicker: "GOAL LIFECYCLE", title: "Change this goal’s status",
      copy: "Only actions available in the current state are shown.",
      fields: [field("Goal", selectedGoal), field("Next state", nextState)],
      buildPayload: () => ({ action: "goal_transition", goal_id: id(selectedGoal.value, "Goal"), state: nonempty(nextState.value, "Next state", 32), command_id: command }),
      invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError,
      danger: ["cancelled"].includes(nextState.value)
    }));
  }

  const operationId = bind("operationId", input("", "operation-research-brief"));
  const attachedClients = bind("attachedClients", input("", "Optional client IDs"));
  const operationCommand = makeIdentity("operation-create");
  const editor = workloadEditor(projection, graph, { initialDraft: initialDraft?.workloads });
  stack.append(reviewedForm({
    kicker: "MANAGED OPERATION", title: "Create a reviewed operation plan",
    copy: "Plan tasks and assign independent reviewers. Saving the plan does not run it. Each task needs an independent reviewer.",
    fields: [field("Operation ID", operationId), field("Attached client IDs", attachedClients, "Optional comma- or space-separated identities"), field("Typed workloads", editor.root)],
    buildPayload: () => ({ action: "create_operation", operation_id: id(operationId.value, "Operation ID"), owner_capsule_id: capsule.capsule_id, workloads: editor.value(), attached_client_ids: ids(attachedClients.value, "Attached client IDs"), command_id: operationCommand }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  const runOperationId = bind("runOperationId", input("", "Exact created operation ID"));
  const runId = bind("runId", input("", "run-1"));
  const maxWorkers = bind("maxWorkers", input("4")); maxWorkers.type = "number"; maxWorkers.min = "1"; maxWorkers.max = "16";
  stack.append(reviewedForm({
    kicker: "EXECUTION", title: "Run an existing operation",
    copy: "Run the saved plan for this job. Workers can continue after you leave this page; closing the view does not cancel them.",
    fields: [field("Operation ID", runOperationId), field("Run ID", runId), field("Maximum concurrent workers", maxWorkers)],
    buildPayload: () => ({ action: "run_operation", operation_id: id(runOperationId.value, "Operation ID"), run_id: id(runId.value, "Run ID"), max_workers: whole(maxWorkers.value, "Maximum workers", 1, 16) }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  const controlOperationId = bind("controlOperationId", input("", "Exact operation ID"));
  const control = bind("control", select([["pause", "Pause"], ["resume", "Resume"], ["steer", "Steer"], ["cancel", "Cancel"]]));
  const steeringId = bind("steeringId", input("", "Required only for Steer"));
  const instruction = bind("instruction", textarea("", 4, "Required only for Steer"));
  const controlCommand = makeIdentity("operation-control");
  stack.append(reviewedForm({
    kicker: "LIFECYCLE", title: "Control one exact operation",
    copy: "Steering updates the next dispatch; it does not interrupt running work. Managed workflows refresh stale reviews within their existing round and time limits.",
    fields: [field("Operation ID", controlOperationId), field("Control", control), field("Steering ID", steeringId), field("Steering instruction", instruction)],
    buildPayload: () => {
      const selected = control.value;
      const steer = selected === "steer";
      return { action: "control_operation", operation_id: id(controlOperationId.value, "Operation ID"), control: selected, command_id: controlCommand, steering_id: steer ? id(steeringId.value, "Steering ID") : null, instruction: steer ? nonempty(instruction.value, "Steering instruction") : null };
    },
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError,
    danger: true
  }));

  const dispatchObserved = bind("dispatchObserved", input(epochNanoseconds()));
  const maxDispatches = bind("maxDispatches", input("32")); maxDispatches.type = "number"; maxDispatches.min = "1"; maxDispatches.max = "32";
  stack.append(reviewedForm({
    kicker: "SCHEDULE DISPATCH", title: "Dispatch due schedules",
    copy: "Choose when to check and how many tasks may start. Only schedules due at the reviewed time are included.",
    fields: [field("Observed at (epoch ns)", dispatchObserved), field("Maximum dispatches", maxDispatches)],
    buildPayload: () => ({ action: "dispatch_schedules", observed_at_ns: epochWire(dispatchObserved.value, "Observed time"), max_dispatches: whole(maxDispatches.value, "Maximum dispatches", 1, 32) }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  const scheduleId = bind("scheduleId", input("", "daily-check"));
  const scheduleGoal = bind("scheduleGoal", select(projection.goals.map(goal => [goal.goal_id, goal.goal_id])));
  const scheduleKind = bind("scheduleKind", select([["once", "Once"], ["interval", "Repeat"]], "once"));
  const scheduleInterval = bind("scheduleInterval", input("60")); scheduleInterval.inputMode = "decimal";
  const intervalField = field("Interval (seconds)", scheduleInterval, "Positive seconds, up to 9 decimal places.");
  const due = retainEditor("due", epochEditor("First due"));
  const enabled = bind("enabled", select([["true", "Enabled"], ["false", "Paused"]], "true"));
  const syncKind = () => { intervalField.hidden = scheduleKind.value !== "interval"; };
  scheduleKind.addEventListener("change", syncKind); syncKind();
  const scheduleCommand = makeIdentity("schedule-create");
  stack.append(reviewedForm({
    kicker: "SCHEDULE", title: "New reminder",
    copy: "Reminders place a goal in this agent's inbox when due. They do not start a workflow. Create a goal first, then choose its time and optional repeat interval.",
    fields: [field("Schedule ID", scheduleId), field("Goal", scheduleGoal), field("Frequency", scheduleKind), intervalField, due.root, field("State", enabled)],
    buildPayload: () => ({ action: "create_schedule", schedule_id: id(scheduleId.value, "Schedule ID"),
      owner_capsule_id: capsule.capsule_id, goal_id: id(scheduleGoal.value, "Goal"),
      schedule_kind: scheduleKind.value, interval_ns: scheduleKind.value === "interval" ? intervalSeconds(scheduleInterval.value) : null,
      next_due_at_ns: due.value(), enabled: enabled.value === "true", command_id: scheduleCommand }),
    invoke: payload => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));
  if (projection.schedules?.length) {
    const choice = bind("choice", select(projection.schedules.map(schedule => [schedule.schedule_id, schedule.schedule_id])));
    const nextDue = epochEditor("Next due");
    const interval = bind("interval", input()); interval.inputMode = "decimal";
    const repeatField = field("Repeat interval (seconds)", interval, "Positive seconds, up to 9 decimal places.");
    const state = bind("state", select([["true", "Enabled"], ["false", "Paused"]]));
    const selectedSchedule = () => projection.schedules.find(schedule => schedule.schedule_id === choice.value);
    const loadSchedule = () => {
      const schedule = selectedSchedule();
      if (!schedule) return;
      nextDue.set(schedule.next_due_at_ns); state.value = String(schedule.enabled);
      repeatField.hidden = schedule.schedule_kind !== "interval";
      interval.value = schedule.interval_ns === null ? "" : secondsFromNanoseconds(schedule.interval_ns);
    };
    choice.addEventListener("change", loadSchedule); loadSchedule();
    retainEditor("nextDue", nextDue);
    bind("interval", interval); bind("state", state);
    const updateCommand = makeIdentity("schedule-update");
    stack.append(reviewedForm({
      kicker: "SCHEDULE", title: "Edit reminder", copy: "Change the next due time, interval, or enabled state. The owner, goal, and reminder kind stay attached to this schedule.",
      fields: [field("Reminder", choice), nextDue.root, repeatField, field("Reminder state", state)],
      buildPayload: () => {
        const schedule = selectedSchedule();
        if (!schedule) throw new TypeError("Choose an existing reminder");
        return { action: "update_schedule", schedule_id: schedule.schedule_id,
          interval_ns: schedule.schedule_kind === "interval" ? intervalSeconds(interval.value) : null,
          next_due_at_ns: nextDue.value(), enabled: state.value === "true", command_id: updateCommand };
      },
      invoke: payload => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
    }));
  }
  compactControls(stack);
  const sections = [...stack.children].filter(section => section.tagName === "DETAILS");
  for (const section of sections) section.open = initialDraft?.disclosures?.[section.children[0].textContent] === true;
  stack.exportDraft = () => ({
    fields: Object.fromEntries([...bound].map(([name, control]) => [name, control.value])),
    editors: Object.fromEntries([...editors].map(([name, editor]) => [name, editor.exportDraft()])),
    workloads: editor.exportDraft(),
    disclosures: Object.fromEntries(sections.map(section => [section.children[0].textContent, section.open === true]))
  });
  return stack;
}

export function buildTeamGovernanceControls({ governanceClient, projection, graph, inbox = null, makeIdentity, onCommitted, notify, reportError }) {
  const stack = el("section", "work-stack governance-controls");
  const capsule = projection.capsule;
  const lineage = el('details', 'work-stack');
  const readLineage = el('button', 'button secondary', 'Read conversation origin'); readLineage.type = 'button';
  const lineageResult = el('pre', 'governance-scope-note'); lineageResult.setAttribute('role', 'status');
  readLineage.addEventListener('click', async () => {
    readLineage.disabled = true; lineageResult.textContent = 'Reading saved origin…';
    try {
      const response = await governanceClient.conversation(capsule.capsule_id);
      lineageResult.textContent = response.conversation ? JSON.stringify(response.conversation, null, 2) : 'Original conversation — no copied context.';
    } catch (error) { lineageResult.textContent = error.message || 'Conversation origin could not be read.'; }
    finally { readLineage.disabled = false; }
  });
  lineage.append(el('summary', '', 'Conversation origin'), readLineage, lineageResult); stack.append(lineage);
  if (capsule.can_create_children && capsule.max_descendant_depth > 0) {
    const childId = input("", "research-lead"); const name = input("", "Research lead"); const objective = textarea("", 4, "Delegated objective");
    const kind = select([["sub_orchestrator", "Sub-orchestrator"], ["worker", "Worker"], ["verifier", "Verifier"], ["reviewer", "Reviewer"]]);
    const modelRoute = select([["", "Configured default"], ["model-route:worker", "Configured worker"], ["model-route:reviewer", "Configured reviewer"]], "");
    const routeSelection = createModelRouteSelectionPanel({ client: governanceClient,
      getRole: () => ({ sub_orchestrator: 'orchestrator', verifier: 'verification' })[kind.value] ?? kind.value,
      onSelect: ref => { modelRoute.value = ref; modelRoute.dispatchEvent(new Event('change', { bubbles: true })); }
    });
    const routeControls = el("div", "creator-field governance-route-controls");
    const routeFeedback = el("p", "governance-scope-note", "Refresh to include API routes and loaded LM Studio models.");
    routeFeedback.setAttribute("role", "status");
    const refreshRoutes = el("button", "button secondary", "Refresh models");
    refreshRoutes.type = "button";
    refreshRoutes.addEventListener("click", async () => {
      refreshRoutes.disabled = true;
      routeFeedback.textContent = "Reading available models…";
      try {
          const { routes, configurationError } = await governanceClient.modelRoutes();
        const previous = modelRoute.value;
        modelRoute.replaceChildren();
        for (const [value, label] of [["", "Configured default"], ...routes.map((item) => [item.route_ref, `${item.model} · ${item.provider_id}`])]) {
          const option = el("option", "", label); option.value = value; modelRoute.append(option);
        }
        modelRoute.value = routes.some((item) => item.route_ref === previous) ? previous : "";
        if (modelRoute.value !== previous) modelRoute.dispatchEvent(new Event("change", { bubbles: true }));
        routeSelection.setRoutes(routes);
          routeFeedback.textContent = `${routes.length} configured routes available.${configurationError ? ` ${configurationError}` : ""}`;
      } catch (error) {
        routeFeedback.textContent = error.message || "Model routes could not be read.";
      } finally { refreshRoutes.disabled = false; }
    });
    routeControls.append(refreshRoutes, routeFeedback, routeSelection.root);
    const projects = input(capsule.project_ids.join(", ")); const capabilities = input(capsule.capability_ids.join(", "));
    const descendants = input("0"); descendants.type = "number"; descendants.min = "0"; descendants.max = String(Math.max(0, capsule.max_descendant_depth - 1));
    const canDelegate = el("input", "creator-checkbox"); canDelegate.type = "checkbox";
    const shareChild = el('input', 'creator-checkbox'); shareChild.type = 'checkbox'; shareChild.checked = true;
    const conversation = select([['', 'Default'], ['fresh', 'Fresh chat'], ['sterile', 'Fresh, no automatic memory'], ['fork_conversation', 'Fork conversation'], ['resume_summary', 'Resume from summary'], ['fork_experiment', 'Fork with workspace'], ['new_project', 'New blank project']]);
    const newProjectPaths = textarea('index.html\nstyle.css\ngame.js\ntest_game.py', 4);
    const newProjectTest = input('test_game.py', 'Optional Python test file');
    const newProjectWrites = input('16'); newProjectWrites.type = 'number'; newProjectWrites.min = '1'; newProjectWrites.max = '1024';
    const newProjectRuns = input('4'); newProjectRuns.type = 'number'; newProjectRuns.min = '0'; newProjectRuns.max = '256';
    const newProjectFields = el('div', 'creator-form-grid two');
    newProjectFields.append(field('Project files', newProjectPaths, 'One relative file path per line. Starts empty; no application source is copied.'),
      field('Test file', newProjectTest, 'Optional exact Python test file. Leave blank for no test command.'),
      field('Write attempts', newProjectWrites), field('Test attempts', newProjectRuns),
      el('p', 'creator-hint', 'Manual creation does not grant edits. Use Workspace permissions in this project chat. A new Full auto chat request can create and authorize its own bounded project.'));
    const conversationSource = input(capsule.capsule_id);
    const conversationPoint = input('', 'Latest'); conversationPoint.type = 'number'; conversationPoint.min = '1';
    const conversationCheckpoint = input('', 'Latest verified summary');
    const conversationExperiment = input('', 'Restored experiment ID');
    const experimentField = field('Workspace copy', conversationExperiment, 'Use a restored experiment ID from Workspace checkpoints. Changes stay in this copy; Agent Rocko’s installed source is kept separate.');
    const conversationBudget = select([['2048', '2 KiB — compact'], ['8192', '8 KiB — standard'], ['16384', '16 KiB — more history']], '8192');
    const conversationOptions = el('details', 'work-stack governance-conversation-options');
    const conversationFields = el('div', 'creator-form-grid two');
    const sourceField = field('Source agent', conversationSource, 'An existing conversation you can read.');
    const pointField = field('History point', conversationPoint, 'Optional event sequence. Leave blank for the latest history.');
    const checkpointField = field('Summary checkpoint', conversationCheckpoint, 'Leave blank for the latest committed summary.');
    const budgetField = field('Copy budget', conversationBudget, 'Older history may be excerpted. The source archive is preserved.');
    conversationFields.append(
      field('Starting context', conversation, 'Start fresh or copy earlier context. Permissions and approvals stay separate.'),
      sourceField, pointField, checkpointField, budgetField, experimentField);
    conversationOptions.append(el('summary', '', 'Conversation options'), conversationFields, newProjectFields);
    const updateConversation = () => {
      const chat = kind.value === 'sub_orchestrator';
      conversation.disabled = !chat;
      const copies = chat && ['fork_conversation', 'resume_summary', 'fork_experiment'].includes(conversation.value);
      conversationSource.disabled = conversationPoint.disabled = conversationBudget.disabled = !copies;
      conversationCheckpoint.disabled = !chat || conversation.value !== 'resume_summary';
      sourceField.hidden = pointField.hidden = budgetField.hidden = !copies;
      checkpointField.hidden = conversationCheckpoint.disabled;
      experimentField.hidden = !chat || conversation.value !== 'fork_experiment';
      conversationExperiment.disabled = experimentField.hidden;
      newProjectFields.hidden = !chat || conversation.value !== 'new_project';
    };
    conversation.addEventListener('change', updateConversation); kind.addEventListener('change', updateConversation); updateConversation();
    const conversationPayload = () => {
      if (kind.value !== 'sub_orchestrator' || !conversation.value) return {};
      const options = { mode: conversation.value };
      if (options.mode === 'new_project') {
        const testPath = newProjectTest.value.trim();
        options.project_task = {editable_paths: newProjectPaths.value.split(/\r?\n/).map(p => p.trim()).filter(Boolean),
          commands: testPath ? [{runtime: 'python', arguments: [testPath], timeout_seconds: 600}] : [],
          max_writes: Number(newProjectWrites.value), max_runs: testPath ? Number(newProjectRuns.value) : 0};
      }
      if (['fork_conversation', 'resume_summary', 'fork_experiment'].includes(options.mode)) {
        options.source_capsule_id = id(conversationSource.value, 'Source agent');
        options.max_context_bytes = Number(conversationBudget.value);
        if (conversationPoint.value.trim()) options.through_sequence = Number(conversationPoint.value);
        if (options.mode === 'resume_summary' && conversationCheckpoint.value.trim()) options.checkpoint_id = id(conversationCheckpoint.value, 'Summary checkpoint');
        if (options.mode === 'fork_experiment') options.experiment_id = id(conversationExperiment.value, 'Restored workspace');
      }
      return { conversation: options };
    };
    const command = makeIdentity("capsule-create");
    const profilePanel = createAgentProfilePanel({ client: governanceClient, makeIdentity,
      readForm: () => ({ name: name.value, objective: objective.value, capsule_kind: kind.value,
        model_route_ref: modelRoute.value || null, project_ids: ids(projects.value, 'Project IDs'),
        capability_ids: ids(capabilities.value, 'Capability IDs'), can_create_children: canDelegate.checked,
        max_descendant_depth: canDelegate.checked ? Number(descendants.value) : 0 }),
      applyForm: value => {
        if (!value || !['sub_orchestrator', 'worker', 'verifier', 'reviewer'].includes(value.capsule_kind) ||
            typeof value.name !== 'string' || typeof value.objective !== 'string' ||
            !Array.isArray(value.project_ids) || !Array.isArray(value.capability_ids)) throw new Error('Saved profile is invalid.');
        if (value.max_descendant_depth > Math.max(0, capsule.max_descendant_depth - 1)) throw new Error('This profile needs more delegation depth than the selected parent allows.');
        const route = value.model_route_ref || '';
        if (route && !Array.from(modelRoute.options).some(o => o.value === route)) {
          const option = el('option', '', `${route} · Saved route`); option.value = route; modelRoute.append(option);
        }
        name.value = value.name; objective.value = value.objective; kind.value = value.capsule_kind;
        projects.value = value.project_ids.join(', '); capabilities.value = value.capability_ids.join(', ');
        canDelegate.checked = value.can_create_children; descendants.value = String(value.max_descendant_depth); modelRoute.value = route;
        for (const field of [name, objective, kind, projects, capabilities, canDelegate, descendants, modelRoute]) {
          field.dispatchEvent(new Event('input', { bubbles: true })); field.dispatchEvent(new Event('change', { bubbles: true }));
        }
      } });
    stack.append(profilePanel);
    stack.append(reviewedForm({
      kicker: "DELEGATION", title: "Create a child capsule",
      copy: "Child project and capability authority must be equal to or narrower than this parent. The exact request is reviewed before creation.",
      fields: [field("Capsule ID", childId), field("Display name", name), field("Role kind", kind), field("Model route", modelRoute, "These routes follow the configured models and don't change the main chat."), routeControls, field("Objective", objective), field("Project IDs", projects), field("Capability IDs", capabilities), field("Maximum descendant depth", descendants), field("May create children", canDelegate), field('Share with parent and operator', shareChild, 'Share inspection and messages. To chat with this agent, grant Chat and publish content in Manage > Share access. Uncheck for a private agent.'), conversationOptions],
      buildPayload: () => ({ action: "create", capsule_id: id(childId.value, "Capsule ID"), parent_capsule_id: capsule.capsule_id, capsule_kind: kind.value, origin: "delegated", name: nonempty(name.value, "Display name", 4096), objective: nonempty(objective.value, "Objective"), isolation_level: "logical", project_ids: ids(projects.value, "Project IDs"), capability_ids: ids(capabilities.value, "Capability IDs"), can_create_children: canDelegate.checked, max_descendant_depth: canDelegate.checked ? Number(descendants.value) : 0, command_id: command, share_with_creator: shareChild.checked, ...conversationPayload(), ...(modelRoute.value === "" ? {} : { model_route_ref: modelRoute.value }) }),
      invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
    }));
  }

  const teamId = input("", "research-team"); const teamName = input("", "Research team");
  const members = input([capsule.capsule_id, ...projection.children.map((item) => item.capsule_id)].join(", "));
  const projects = input(capsule.project_ids.join(", ")); const teamCommand = makeIdentity("team-create");
  stack.append(reviewedForm({
    kicker: "TEAM ASSEMBLY", title: "Create a durable team",
    copy: "The selected capsule is the coordinator and must remain among the exact member IDs.",
    fields: [field("Team ID", teamId), field("Team name", teamName), field("Team member IDs", members), field("Project IDs", projects)],
    buildPayload: () => { const memberIds = ids(members.value, "Member IDs", { allowEmpty: false }); if (!memberIds.includes(capsule.capsule_id)) throw new TypeError("Member IDs must include the selected coordinator"); return { action: "create_team", team_id: id(teamId.value, "Team ID"), name: nonempty(teamName.value, "Team name", 4096), coordinator_capsule_id: capsule.capsule_id, member_capsule_ids: memberIds, project_ids: ids(projects.value, "Project IDs"), command_id: teamCommand }; },
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  if (projection.teams.length) {
    const chosen = select(projection.teams.map((team) => [team.team_id, team.name]));
    const current = () => projection.teams.find((team) => team.team_id === chosen.value) ?? projection.teams[0];
    const updateName = input(current().name); const updateMembers = input(current().member_capsule_ids.join(", ")); const updateProjects = input(current().project_ids.join(", "));
    chosen.value = current().team_id;
    chosen.addEventListener("change", () => { const team = current(); updateName.value = team.name; updateMembers.value = team.member_capsule_ids.join(", "); updateProjects.value = team.project_ids.join(", "); });
    const updateCommand = makeIdentity("team-update");
    stack.append(reviewedForm({
      kicker: "TEAM REVISION", title: "Update one current team",
      copy: "The selected capsule remains coordinator. The backend rechecks the current team revision and rejects crossed membership or project authority.",
      fields: [field("Team", chosen), field("Team name", updateName), field("Team member IDs", updateMembers), field("Project IDs", updateProjects)],
      buildPayload: () => { const memberIds = ids(updateMembers.value, "Member IDs", { allowEmpty: false }); if (!memberIds.includes(capsule.capsule_id)) throw new TypeError("Member IDs must include the selected coordinator"); return { action: "update_team", team_id: id(chosen.value, "Team ID"), name: nonempty(updateName.value, "Team name", 4096), coordinator_capsule_id: capsule.capsule_id, member_capsule_ids: memberIds, project_ids: ids(updateProjects.value, "Project IDs"), command_id: updateCommand }; },
      invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
    }));
  }

  const recipients = [projection.parent, capsule, ...projection.children].filter(Boolean);
  const recipient = select(recipients.map((item) => [item.capsule_id, item.name]));
  const messageId = input("", "assignment-brief"); const messageType = select([["assignment"], ["status"], ["question"], ["artifact"], ["evidence"], ["blocker"], ["proposal"], ["completion"], ["control"]]);
  const messageText = textarea("", 4, "What this capsule should receive"); const messageCommand = makeIdentity("message");
  stack.append(reviewedForm({
    kicker: "CAPSULE MAIL", title: "Send a durable message",
    copy: "Send a text prompt using the current limits and permissions.",
    fields: [field("Recipient", recipient), field("Message ID", messageId), field("Type", messageType), field("Message", messageText)],
    buildPayload: () => ({ action: "message", message_id: id(messageId.value, "Message ID"), sender_capsule_id: capsule.capsule_id, recipient_capsule_id: id(recipient.value, "Recipient"), message_type: messageType.value, visibility: "private", payload: { text: nonempty(messageText.value, "Message") }, deadline_at_ns: null, command_id: messageCommand }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  const actionableMessages = (inbox?.messages ?? []).filter((message) => (MESSAGE_TRANSITIONS[message.state] ?? []).length > 0);
  if (actionableMessages.length) {
    const message = select(actionableMessages.map((item) => [item.message_id, `${item.message_id} · ${item.state}`]));
    const next = select([]);
    const repopulate = () => {
      const current = actionableMessages.find((item) => item.message_id === message.value) ?? actionableMessages[0];
      next.replaceChildren();
      for (const value of MESSAGE_TRANSITIONS[current.state] ?? []) {
        const option = el("option", "", value); option.value = value; next.append(option);
      }
    };
    message.addEventListener("change", repopulate); repopulate();
    const command = makeIdentity("message-transition");
    stack.append(reviewedForm({
      kicker: "MAILBOX LIFECYCLE", title: "Transition one Inbox message",
      copy: "Only available actions for this message are shown. Other agents’ inboxes stay unchanged.",
      fields: [field("Message", message), field("Next state", next)],
      buildPayload: () => ({ action: "message_transition", owner_capsule_id: capsule.capsule_id, message_id: id(message.value, "Message ID"), state: nonempty(next.value, "Message state", 32), command_id: command }),
      invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError,
      danger: ["rejected", "expired", "cancelled"].includes(next.value)
    }));
  } else {
    stack.append(panel("MAILBOX LIFECYCLE", "No message transition is currently available", "Only queued or delivered messages have legal next states. Terminal Inbox records remain immutable."));
  }
  return compactControls(stack);
}

export function buildManageGovernanceControls({ governanceClient, projection, routing = null, makeIdentity, onCommitted, notify, reportError }) {
  const capsule = projection.capsule;
  const stack = el("section", "work-stack governance-controls");
  const options = CAPSULE_TRANSITIONS[capsule.status] ?? [];
  if (options.length) {
    const next = select(options.map((value) => [value])); const checkpoint = input("", "Required for passivation when applicable"); const confirmation = input("", `Type ${capsule.capsule_id} for terminal states`);
    const command = makeIdentity("capsule-transition");
    stack.append(reviewedForm({
      kicker: "LIFECYCLE CONTROL", title: "Change this agent’s status",
      copy: "Only legal next states are offered. Terminal transitions require typing the capsule ID; clone and export remain absent because no backend contract exists.",
      fields: [field("Next state", next), field("Checkpoint ID", checkpoint, "Optional unless the backend requires one for this transition"), field("Terminal confirmation", confirmation)],
      buildPayload: () => { const status = next.value; if (TERMINAL.has(status) && confirmation.value.trim() !== capsule.capsule_id) throw new TypeError(`Type ${capsule.capsule_id} to review a terminal transition`); return { action: "transition", capsule_id: capsule.capsule_id, status, checkpoint_id: checkpoint.value.trim() ? id(checkpoint.value, "Checkpoint ID") : null, command_id: command }; },
      invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError, danger: TERMINAL.has(next.value)
    }));
  } else {
    stack.append(panel("LIFECYCLE COMPLETE", "No legal transition remains", `The ${capsule.status} capsule is terminal under the durable state machine.`));
  }
  if (capsule.capsule_kind !== "master_orchestrator" && capsule.status !== "archived") {
    // Wave 17: one confirmed click archives this agent and its idle children; history is kept.
    const retireTitle = "Retire this agent and its idle children";
    const retire = panel("LIFECYCLE CONTROL", retireTitle,
      "Archives this agent and every idle agent under it in one step. Archiving is permanent; chat history and records are kept.");
    const retireConfirmation = input("", `Type ${capsule.capsule_id} to confirm`);
    const retireCommand = makeIdentity("capsule-retire");
    const retireButton = button("Retire agent & children", { danger: true, disabled: true });
    const retireNotice = el("p", "creator-field-help", `Type ${capsule.capsule_id} to enable retiring.`);
    retireNotice.setAttribute("role", "status");
    const grid = el("div", "creator-form-grid two");
    grid.append(field("Retire confirmation", retireConfirmation));
    const actions = el("div", "operation-detail-actions"); actions.append(retireButton);
    let retiring = false;
    let retired = false;
    const confirmed = () => retireConfirmation.value.trim() === capsule.capsule_id;
    retireConfirmation.addEventListener("input", () => { if (!retiring && !retired) retireButton.disabled = !confirmed(); });
    retireButton.addEventListener("click", async () => {
      if (retiring || retired) return;
      if (!confirmed()) { retireButton.disabled = true; retireNotice.textContent = `Type ${capsule.capsule_id} to confirm retiring this agent.`; return; }
      retiring = true; retireButton.disabled = true; retire.setAttribute("aria-busy", "true"); retireNotice.textContent = "Retiring…";
      try {
        const result = await governanceClient.manageOrchestrator({ action: "retire_capsules", capsule_ids: [capsule.capsule_id], include_descendants: true, command_id: retireCommand });
        const count = Number.isSafeInteger(result?.retired_count) ? result.retired_count : (Array.isArray(result?.retired) ? result.retired.length : 0);
        const already = Number.isSafeInteger(result?.already_archived_count) ? result.already_archived_count : (Array.isArray(result?.already_archived) ? result.already_archived.length : 0);
        retired = true;
        retireNotice.textContent = `Retired ${count} ${count === 1 ? "agent" : "agents"}${already ? ` (${already} already archived)` : ""}.`;
        notify?.(retireNotice.textContent);
        await onCommitted?.();
      } catch (error) {
        retireNotice.textContent = errorCopy(error); reportError?.(retireTitle, error);
        retireButton.disabled = !confirmed();
      } finally {
        retiring = false; retire.removeAttribute("aria-busy");
      }
    });
    retire.append(grid, actions, retireNotice);
    stack.append(retire);
  }

  const checkpointId = input("", "checkpoint-manual-1");
  const trigger = select(CHECKPOINT_TRIGGERS.map((value) => [value]));
  const summary = textarea("", 5, "Summarize the saved context and what was left out.");
  const maxProjectedBytes = input(String(128 * 1024)); maxProjectedBytes.type = "number"; maxProjectedBytes.min = "1024"; maxProjectedBytes.max = String(256 * 1024);
  const checkpointObserved = input(epochNanoseconds());
  const checkpointCommand = makeIdentity("context-checkpoint");
  stack.append(reviewedForm({
    kicker: "CONTEXT", title: "Commit a verified context checkpoint",
    copy: "The recovery point is saved with the conversation. This page shows fingerprints and counts rather than private conversation content.",
    fields: [field("Checkpoint ID", checkpointId), field("Trigger", trigger), field("Summary", summary), field("Maximum projected bytes", maxProjectedBytes), field("Observed at (epoch ns)", checkpointObserved)],
    buildPayload: () => ({ action: "context_checkpoint", capsule_id: capsule.capsule_id, checkpoint_id: id(checkpointId.value, "Checkpoint ID"), trigger: trigger.value, summary: nonempty(summary.value, "Checkpoint summary", 32 * 1024), max_projected_bytes: whole(maxProjectedBytes.value, "Maximum projected bytes", 1024, 256 * 1024), observed_at_ns: epochWire(checkpointObserved.value, "Observed time"), command_id: checkpointCommand }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  const routingValue = routing?.available ? routing.value : null;
  const previousPolicy = input(routingValue?.persisted_policy_sha256 ?? "", "Current persisted policy SHA-256");
  const routingObserved = input(epochNanoseconds());
  const routingCommand = makeIdentity("routing-rebind");
  const routingProof = el("details", "governance-section");
  routingProof.append(el("summary", "", "Technical details"),
    field("Expected previous policy SHA-256", previousPolicy),
    field("Observed at (epoch ns)", routingObserved));
  if (routingValue?.status !== "uninitialized" && routingValue?.system_policy_match !== false) stack.append(reviewedForm({
    kicker: "ROUTING", title: "Rebind this idle session to installed routing",
    copy: routingValue?.exact_policy_match === true
      ? "This agent uses the current role and skill instructions. No update is needed."
      : routingValue?.persisted_policy_sha256
        ? "Update this idle agent to the installed role and skill instructions. Conversation history is preserved. Technical details are filled in automatically; active work and conflicting updates block the change."
        : "Routing status is unavailable. Technical details are not filled in: provide this session's exact persisted policy SHA-256 before reviewing an update. Active work and conflicting updates still block the change.",
    fields: [routingProof],
    buildPayload: () => ({ action: "routing_rebind", capsule_id: capsule.capsule_id, expected_previous_policy_sha256: sha256(previousPolicy.value, "Previous policy"), observed_at_ns: epochWire(routingObserved.value, "Observed time"), command_id: routingCommand }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  const grantId = input("", "grant-research-read");
  const grantSubjects = [capsule, ...(projection.children ?? [])];
  const grantSubject = select(grantSubjects.map((item) => [
    item.capsule_id,
    `${item.name || item.capsule_id} · ${item.capsule_id}`
  ]), capsule.capsule_id);
  const granteeKind = select([["capsule", "Agent"], ["user", "User"]]);
  const granteeId = input("", "Exact capsule or user ID");
  const scopeKind = select([["capsule", "Agent"], ["project", "Project"], ["operation", "Operation"], ["artifact", "Artifact"]]);
  const scopeId = input(grantSubject.value || capsule.capsule_id, "Exact scope identity");
  const alignCapsuleScope = () => {
    if (scopeKind.value === "capsule") scopeId.value = grantSubject.value;
  };
  grantSubject.addEventListener("change", alignCapsuleScope);
  scopeKind.addEventListener("change", alignCapsuleScope);
  const expiry = input("", "Optional exact epoch ns");
  const permissionRoot = el("fieldset", "governance-permission-list");
  permissionRoot.append(el("legend", "creator-field-label", "Permissions"));
  const permissionControls = VISIBILITY_PERMISSIONS.map((permission) => {
    const label = el("label", "creator-check"); const control = el("input"); control.type = "checkbox";
    control.checked = ["discover", "receive_summary"].includes(permission);
    label.append(control, el("span", "", permission === "publish_content" ? "Chat and publish content" : permission)); permissionRoot.append(label);
    return [permission, control];
  });
  const grantCommand = makeIdentity("visibility-grant");
  stack.append(reviewedForm({
    kicker: "VISIBILITY", title: "Grant explicit scoped authority",
    copy: "A grant names this capsule or one exact direct child as subject, plus one grantee, scope, permission set, and optional exact expiry. It never changes capability assignments or grants across an unrelated subtree.",
    fields: [field("Subject capsule", grantSubject), field("Grant ID", grantId), field("Grantee kind", granteeKind), field("Grantee ID", granteeId), field("Scope kind", scopeKind), field("Scope ID", scopeId), field("Expires at (epoch ns)", expiry, "Leave blank for no expiry"), permissionRoot],
    buildPayload: () => ({ action: "grant", grant_id: id(grantId.value, "Grant ID"), subject_capsule_id: id(grantSubject.value, "Subject capsule"), grantee_kind: granteeKind.value, grantee_id: id(granteeId.value, "Grantee ID"), scope_kind: scopeKind.value, scope_id: id(scopeId.value, "Scope ID"), permissions: permissionControls.filter(([, control]) => control.checked).map(([permission]) => permission), expires_at_ns: epochWire(expiry.value, "Expiry", { optional: true }), command_id: grantCommand }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));

  const activeGrants = projection.grants.filter((grant) => grant.revoked_at_ns === null);
  if (activeGrants.length) {
    const selectedGrant = select(activeGrants.map((grant) => [grant.grant_id, `${grant.grant_id} · ${grant.grantee_kind}:${grant.grantee_id}`]));
    const revokeCommand = makeIdentity("visibility-revoke");
    stack.append(reviewedForm({
      kicker: "VISIBILITY", title: "Revoke one active grant",
      copy: "Remove this access permission. Its history is kept.",
      fields: [field("Active grant", selectedGrant)],
      buildPayload: () => ({ action: "revoke", grant_id: id(selectedGrant.value, "Grant ID"), command_id: revokeCommand }),
      invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError,
      danger: true
    }));
  }

  const reason = input("ui-reviewed", "Bounded reconciliation reason");
  stack.append(reviewedForm({
    kicker: "RECOVERY", title: "Check and repair saved agent state",
    copy: "Check and repair existing saved records. This does not start AI work or recreate missing data.",
    fields: [field("Reason", reason)],
    buildPayload: () => ({ action: "reconcile", reason: nonempty(reason.value, "Reason", 256) }),
    invoke: (payload) => governanceClient.manageOrchestrator(payload), onCommitted, notify, reportError
  }));
  return compactControls(stack, {
    initialOpenHeading: routingValue?.status === "rebind_ready" && routingValue?.rebind_required === true && routingValue?.rebind_allowed === true
      ? "Rebind this idle session to installed routing" : null
  });
}

function boundedJson(value, maximum = 24_000) {
  const rendered = exactJson(value); return rendered.length > maximum ? `${rendered.slice(0, maximum)}\n… bounded display` : rendered;
}

function readJson(textValue, fieldName) {
  let value; try { value = JSON.parse(textValue); } catch (_error) { throw new TypeError(`${fieldName} must be valid JSON`); }
  return value;
}

async function sha256Hex(value) {
  if (typeof globalThis.crypto?.subtle?.digest !== "function") throw new Error("Browser SHA-256 is unavailable");
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function buildImplementationBrowser(governanceClient) {
  const root = el("details", "work-stack");
  root.append(el("summary", "", "Browse code"));
  const prefix = input("", "src/agent_rocko");
  const browse = button("Browse files"), next = button("Next page", { disabled: true });
  const status = el("p", "workspace-status", "Browse the saved index. Refresh the graph when source changes.");
  status.setAttribute("role", "status");
  const listing = el("div", "work-stack"), detail = el("pre", "media-json");
  const actions = el("div", "operation-detail-actions"); actions.append(browse, next);
  root.append(field("Code folder", prefix, "Optional workspace-relative folder."), actions, status, listing, detail);
  let cursor = null, revision = 0, detailRevision = 0, controller = null, detailController = null;
  const reset = () => {
    revision += 1; detailRevision += 1;
    controller?.abort(); detailController?.abort(); cursor = null;
    browse.disabled = false; next.disabled = true;
    listing.replaceChildren(); detail.textContent = "";
    status.textContent = "Folder changed. Browse to load its files.";
  };
  prefix.addEventListener("input", reset);
  async function load(continuation) {
    const version = ++revision; detailRevision += 1;
    controller?.abort(); detailController?.abort(); controller = new AbortController();
    browse.disabled = true; next.disabled = true; listing.replaceChildren(); detail.textContent = "";
    status.textContent = "Reading indexed files…";
    try {
      const result = await governanceClient.implementationInventory({ prefix: prefix.value.trim(), cursor: continuation, signal: controller.signal });
      if (version !== revision) return;
      cursor = result.next_cursor ?? null;
      const files = Array.isArray(result.files) ? result.files : [];
      status.textContent = files.length ? `${files.length} files · index ${result.generation}` : "No indexed files in this folder. Refresh the graph if needed.";
      for (const file of files) {
        const choice = button(file.path);
        choice.classList.add("ar-choice-wrap");
        choice.addEventListener("click", async () => {
          const selected = ++detailRevision; detailController?.abort(); detailController = new AbortController();
          detail.textContent = `Reading ${file.path}…`;
          try {
            const item = await governanceClient.describeImplementation(file.path, { signal: detailController.signal });
            if (version !== revision || selected !== detailRevision) return;
            detail.textContent = item.requires_refresh
              ? `${file.path}\nSource ${item.source_status}. Refresh the graph before using this description.`
              : boundedJson({ path: item.file?.path, summary: item.file?.summary, analysis: item.analysis_kind,
                  symbols: item.symbols, imports_and_calls: item.relations, incoming: item.incoming,
                  related_tests: item.related_tests, truncated: item.truncated });
          } catch (error) {
            if (version === revision && selected === detailRevision) detail.textContent = errorCopy(error);
          }
        });
        listing.append(choice);
      }
    } catch (error) {
      if (version === revision) { cursor = null; status.textContent = errorCopy(error); }
    } finally {
      if (version === revision) { browse.disabled = false; next.disabled = !cursor; }
    }
  }
  browse.addEventListener("click", () => load(null));
  next.addEventListener("click", () => { if (cursor) return load(cursor); });
  return root;
}

export function buildSelfAwarenessWorkbench({ governanceClient, initialSelfModel, initialImplementationStatus, initialSelfBuildStatus, makeIdentity, notify, reportError }) {
  const root = el("section", "work-stack governance-controls");
  const awareness = panel("ABOUT ROCKO", "What Rocko knows about itself", "Browse the app’s current tools, model connections, jobs, resources and creative services.");
  const facts = el("dl", "state-list");
  const domains = initialSelfModel?.durable_state?.application_services?.domains ?? [];
  const implementationGeneration = Number.isSafeInteger(initialImplementationStatus?.generation) ? initialImplementationStatus.generation : 0;
  [["Build", initialSelfModel?.identity?.build_id], ["Python", initialSelfModel?.runtime?.python_version], ["Default venv", initialSelfModel?.runtime?.virtual_environment === null ? "none" : initialSelfModel?.runtime?.virtual_environment ?? "unavailable"], ["Harness", initialSelfModel?.runtime?.model_harness_enabled === true ? "enabled" : "disabled"], ["Agents", initialSelfModel?.durable_state?.capsule_count], ["Unified domains", domains.length], ["Implementation integrity", initialImplementationStatus?.ok === true ? "verified" : "failed"], ["Implementation generation", implementationGeneration], ["Source index", implementationGeneration > 0 ? "populated" : "not refreshed"], ["Self-update controls", initialSelfBuildStatus?.available === true ? "available" : "unavailable"]].forEach(([name, value]) => { const row = el("div"); row.append(el("dt", "", name), el("dd", "", value ?? "unavailable")); facts.append(row); });
  const runtimeDetails=el("details", "inbox-payload");
  runtimeDetails.append(el("summary", "", "Technical details"),facts);
  awareness.append(runtimeDetails);
  const { retained_source_note: retainedStatus, ...indexStatus } = initialImplementationStatus ?? {};
  if (retainedStatus) {
    const [message, ...paths] = retainedStatus.split("\n");
    awareness.append(el("p", "", message));
    if (paths.length) {
      const files = el("details", "inbox-payload");
      files.append(el("summary", "", "Files that differ"));
      const list = el("ul", "");
      for (const path of paths) list.append(el("li", "", path));
      files.append(list);
      awareness.append(files);
    }
  }
  const domainGrid = el("div", "work-list");
  domains.forEach((domain) => { const card = el("article", "work-card"); card.append(el("strong", "", domain.domain_id ?? "domain"), el("p", "", `${domain.capability_count ?? domain.capability_ids?.length ?? 0} capabilities`)); domainGrid.append(card); });
  const domainDetails = el("details", "inbox-payload");
  domainDetails.append(el("summary", "", `Domains (${domains.length})`), domainGrid);
  const raw = el("details", "inbox-payload");
  const rawOutput = el("pre", "media-json", boundedJson(initialSelfModel));
  raw.append(el("summary", "", "Inspect runtime details"), rawOutput);
  const donorCheck = el("p", "muted");
  donorCheck.setAttribute("role", "status");
  const showDonorCheck = (model) => {
    const state = model?.durable_state?.donor_source_verification?.status;
    donorCheck.textContent = state === "verified"
      ? "Original source files verified. Source preservation does not establish working feature parity."
      : state === "failed"
        ? "Original source file verification needs attention. Inspect runtime details for the recorded errors."
        : "Original source files have not been checked.";
  };
  showDonorCheck(initialSelfModel);
  const verifyDonors = button("Verify original source files");
  verifyDonors.addEventListener("click", async () => {
    if (verifyDonors.disabled) return;
    verifyDonors.disabled = true;
    donorCheck.setAttribute("aria-busy", "true");
    donorCheck.textContent = "Checking original source files and integrity. This can take a moment.";
    try {
      const model = await governanceClient.verifyDonorSources();
      rawOutput.textContent = boundedJson(model);
      showDonorCheck(model);
    } catch (error) {
      donorCheck.textContent = `Verification incomplete: ${errorCopy(error)}`;
      reportError?.("Donor source verification", error);
    } finally {
      donorCheck.setAttribute("aria-busy", "false");
      verifyDonors.disabled = false;
    }
  });
  const sourceDetails=el("details","inbox-payload");sourceDetails.append(el("summary","","Original source files"),donorCheck,verifyDonors);
  awareness.append(domainDetails,raw,sourceDetails); root.append(awareness);

  const searchPanel = panel("IMPLEMENTATION GRAPH", "Search code and capability ownership", "These read-only searches inspect the installed code. Results do not grant permission to run it.");
  const searchInput = input("", "canvas routing ownership"); const searchButton = button("Search implementation"); const searchOutput = el("pre", "media-json", "No search run.");
  const refreshButton = button("Refresh implementation graph"); const refreshOutput = el("pre", "media-json", boundedJson(initialImplementationStatus && indexStatus));
  const skillQuery = input("", "browser automation"); const roleId = input("orchestrator", "role ID"); const authorities = input("", "browser.control, artifacts.read"); const skillButton = button("Find qualified skills"); const skillOutput = el("pre", "media-json", "No skill search run.");
  const donorPayload = input("", "Optional donor payload ID"); const donorStatus = input("", "Optional disposition status"); const donorButton = button("Read donor dispositions"); const donorOutput = el("pre", "media-json", "No donor-disposition page read.");
  const searchGrid = el("div", "creator-form-grid two");
  searchGrid.append(field("Implementation query", searchInput), field("Qualified-skill query", skillQuery), field("Role ID", roleId), field("Role permissions", authorities), field("Donor payload", donorPayload), field("Disposition status", donorStatus));
  searchPanel.append(searchGrid, refreshOutput, searchOutput, skillOutput, donorOutput);
  const searchActions = el("div", "operation-detail-actions"); searchActions.append(refreshButton, searchButton, skillButton, donorButton); searchPanel.insertBefore(searchActions, refreshOutput);
  refreshButton.addEventListener("click", async () => { refreshButton.disabled = true; try { refreshOutput.textContent = boundedJson(await governanceClient.refreshImplementation()); notify?.("Implementation graph refreshed"); } catch (error) { refreshOutput.textContent = errorCopy(error); reportError?.("Implementation refresh", error); } finally { refreshButton.disabled = false; } });
  searchButton.addEventListener("click", async () => { searchButton.disabled = true; try { searchOutput.textContent = boundedJson(await governanceClient.searchImplementation(nonempty(searchInput.value, "Implementation query"))); } catch (error) { searchOutput.textContent = errorCopy(error); reportError?.("Implementation search", error); } finally { searchButton.disabled = false; } });
  skillButton.addEventListener("click", async () => { skillButton.disabled = true; try { skillOutput.textContent = boundedJson(await governanceClient.qualifiedSkills({ query: nonempty(skillQuery.value, "Skill query", 512), roleId: id(roleId.value, "Role ID"), roleAuthorities: ids(authorities.value, "Role permissions"), limit: 16 })); } catch (error) { skillOutput.textContent = errorCopy(error); reportError?.("Qualified skill search", error); } finally { skillButton.disabled = false; } });
  donorButton.addEventListener("click", async () => { donorButton.disabled = true; try { donorOutput.textContent = boundedJson(await governanceClient.donorFeatureDispositions({ payloadId: donorPayload.value.trim() || null, status: donorStatus.value.trim() || null, offset: 0, limit: 64 })); } catch (error) { donorOutput.textContent = errorCopy(error); reportError?.("Donor disposition read", error); } finally { donorButton.disabled = false; } });
  searchPanel.append(buildImplementationBrowser(governanceClient));
  root.append(searchPanel);

  const assessmentId = input("", "assessment-capability-gap"); const capabilityId = input("", "capability.requested"); const requirements = input("", "requirement.one, requirement.two"); const evidence = input("", "Optional sha256 hashes");
  let lastAssessment = null; let lastProposal = null; let lastCandidateId = null;
  const assessmentPanel = reviewedForm({
    kicker: "SELF-BUILD 1/6", title: "Assess a capability gap",
    copy: "Check the current capability catalog and record the requirements for qualification.",
    fields: [field("Assessment ID", assessmentId), field("Requested capability", capabilityId), field("Requirement IDs", requirements), field("Evidence SHA-256", evidence)],
    buildPayload: () => {
      const evidenceHashes = String(evidence.value).split(/[\s,]+/).filter(Boolean);
      if (evidenceHashes.some((value) => !SHA256.test(value))) throw new TypeError("Evidence values must be SHA-256 hex");
      return {
        action: "assess", assessment_id: id(assessmentId.value, "Assessment ID"),
        capability_id: id(capabilityId.value, "Capability ID"),
        requirement_ids: ids(requirements.value, "Requirement IDs", { allowEmpty: false }),
        evidence_sha256: evidenceHashes,
      };
    },
    invoke: async (payload) => {
      lastAssessment = await governanceClient.selfBuild(payload);
      if (lastAssessment.observed_status === "unknown") lastProposal = null;
      return lastAssessment;
    },
    resultNotice: (result) => result.observed_status === "unknown" ? result.guidance : null,
    notify, reportError,
  });
  root.append(assessmentPanel);

  const operationId = input("", "operation-self-build"); const proposer = input("rocko", "Agent ID");
  const changes = textarea('[\n  {\n    "path": "src/agent_rocko/example.py",\n    "action": "add",\n    "expected_after_sha256": "",\n    "after_content": ""\n  }\n]', 10, "Changes (JSON array)");
  const assessmentHash = input("", "Paste assessment_sha256 or run assessment above");
  const proposalPanel = reviewedForm({
    kicker: "SELF-BUILD 2/6", title: "Propose a sealed candidate change",
    copy: "Expert JSON is limited to the backend's closed change-array contract. This proposes only; it does not mutate the running repository or qualify anything.",
    fields: [
      field("Operation ID", operationId), field("Proposing agent", proposer), field("Assessment SHA-256", assessmentHash),
      field("Changes JSON", changes, "Patch: supply a prior SHA-256 and 1–8 exact old/new edits. The host computes the result hash."),
    ],
    buildPayload: () => {
      const enteredHash = assessmentHash.value.trim();
      if (lastAssessment?.observed_status === "unknown" && (!enteredHash || enteredHash === lastAssessment.assessment_sha256)) {
        throw new TypeError(lastAssessment.guidance);
      }
      const hash = enteredHash || (lastAssessment?.gap_present === true ? lastAssessment.assessment_sha256 : null);
      if (!SHA256.test(hash ?? "")) throw new TypeError("A valid assessment SHA-256 is required");
      const parsed = readJson(changes.value, "Changes");
      if (!Array.isArray(parsed) || parsed.length < 1 || parsed.length > 8) throw new TypeError("Changes must contain 1–8 closed-contract entries");
      return {
        action: "propose", operation_id: id(operationId.value, "Operation ID"),
        proposer_capsule_id: id(proposer.value, "Proposing agent"),
        gap_assessment_sha256: hash, changes: parsed,
      };
    },
    invoke: async (payload) => {
      const assessment = lastAssessment;
      const proposal = await governanceClient.selfBuild(payload);
      if (lastAssessment === assessment) lastProposal = proposal;
      return proposal;
    },
    notify, reportError,
  });
  const hashChanges = button("Hash content");
  hashChanges.addEventListener("click", async () => {
    hashChanges.disabled = true;
    try {
      const parsed = readJson(changes.value, "Changes");
      if (!Array.isArray(parsed) || parsed.length < 1 || parsed.length > 8) throw new TypeError("Changes must contain 1–8 entries");
      for (const change of parsed) {
        if (change?.action === "delete" || change?.action === "patch") continue;
        if (!["add", "replace"].includes(change?.action) || typeof change?.after_content !== "string") throw new TypeError("Add/replace changes need after_content text");
        change.expected_after_sha256 = await sha256Hex(change.after_content);
      }
      changes.value = exactJson(parsed);
      changes.dispatchEvent(new Event("input", { bubbles: true }));
    } catch (error) { reportError?.("Hash self-build changes", error); }
    finally { hashChanges.disabled = false; }
  });
  proposalPanel.append(hashChanges);
  root.append(proposalPanel);

  const approvalId = input("", "approval-self-build");
  const preparePanel = reviewedForm({ kicker: "SELF-BUILD 3/6", title: "Approve and prepare this proposal", copy: "Preparation uses the proposal you reviewed and checks its fingerprint. It creates a separate update workspace without changing the running app’s source.", fields: [field("Approval ID", approvalId)], buildPayload: () => { if (!lastProposal?.proposal || !SHA256.test(lastProposal?.request_sha256 ?? "")) throw new TypeError(lastAssessment?.observed_status === "unknown" ? lastAssessment.guidance : "Run and inspect a proposal in this mounted workbench first"); return { action: "prepare", proposal: lastProposal.proposal, expected_request_sha256: lastProposal.request_sha256, approval_id: id(approvalId.value, "Approval ID") }; }, invoke: async (payload) => { const result = await governanceClient.selfBuild(payload); lastCandidateId = result.candidate_id; return result; }, notify, reportError });
  root.append(preparePanel);

  const inspectCandidateId = input("", "candidate ID (or use prepared candidate)");
  const candidatePanel = panel("SELF-BUILD 4/6", "Inspect or independently qualify a sealed candidate", "Candidate reads expose sealed identity and state. Qualification runs only against that candidate; neither action promotes or replaces the installed product.");
  const inspectCandidate = button("Inspect candidate"); const candidateOutput = el("pre", "media-json", "No candidate read.");
  inspectCandidate.addEventListener("click", async () => { inspectCandidate.disabled = true; try { candidateOutput.textContent = boundedJson(await governanceClient.selfBuild({ action: "candidate", candidate_id: id(inspectCandidateId.value.trim() || lastCandidateId, "Candidate ID") })); } catch (error) { candidateOutput.textContent = errorCopy(error); reportError?.("Candidate read", error); } finally { inspectCandidate.disabled = false; } });
  candidatePanel.append(field("Candidate ID", inspectCandidateId), inspectCandidate, candidateOutput); root.append(candidatePanel);
  const qualifyCandidateId = input("", "candidate ID (or use prepared candidate)");
  const qualify = reviewedForm({ kicker: "QUALIFICATION", title: "Run independent candidate qualification", copy: "Checks run against the prepared update within its resource limits.", fields: [field("Candidate ID", qualifyCandidateId)], buildPayload: () => ({ action: "qualify", candidate_id: id(qualifyCandidateId.value.trim() || lastCandidateId, "Candidate ID") }), invoke: (payload) => governanceClient.selfBuild(payload), notify, reportError });
  root.append(qualify);

  const reviewCandidateId = input("", "candidate ID (or use prepared candidate)"); const reviewId = input("", "review-candidate"); const verdict = select([["approved"], ["rejected"]]); const reviewEvidence = input("", "evidence IDs from qualification");
  root.append(reviewedForm({ kicker: "SELF-BUILD 5/6", title: "Record an independent review", copy: "The authenticated UI principal becomes the reviewer. Evidence IDs must refer to qualification evidence already produced for this candidate.", fields: [field("Candidate ID", reviewCandidateId), field("Review ID", reviewId), field("Verdict", verdict), field("Evidence IDs", reviewEvidence)], buildPayload: () => ({ action: "review", candidate_id: id(reviewCandidateId.value.trim() || lastCandidateId, "Candidate ID"), review_id: id(reviewId.value, "Review ID"), verdict: verdict.value, evidence_ids: ids(reviewEvidence.value, "Evidence IDs", { allowEmpty: false }) }), invoke: (payload) => governanceClient.selfBuild(payload), notify, reportError, danger: verdict.value === "rejected" }));

  const promotionPanel = panel("SELF-BUILD 6/6", "Readiness and guardian handoff", "This checks readiness only. Sending the request asks the portable builder and restart helper to prepare the update; it does not install it or restart Agent Rocko.");
  const promotionCandidateId = input("", "candidate ID (or use prepared candidate)"); const readinessButton = button("Check readiness"); const checkpointId = input("", "checkpoint-self-build"); const handoffReview = button("Review handoff"); const handoffRun = button("Create handoff", { primary: true, disabled: true }); const promotionOutput = el("pre", "media-json", "No readiness check or handoff run."); let handoffSignature = null;
  const promotionStatus = el("p", "inline-notice self-build-readiness-status", "Check the candidate before preparing its handoff.");
  promotionStatus.setAttribute("role", "status");
  const promotionDetails = el("details", "inbox-payload");
  promotionDetails.append(el("summary", "", "Technical details"), promotionOutput);
  readinessButton.addEventListener("click", async () => {
    readinessButton.disabled = true; promotionCandidateId.disabled = true;
    promotionStatus.textContent = "Checking source review and retained-data formats…";
    try {
      const result = await governanceClient.selfBuild({ action: "promotion_readiness", candidate_id: id(promotionCandidateId.value.trim() || lastCandidateId, "Candidate ID") });
      promotionStatus.textContent = promotionReadinessSummary(result);
      promotionOutput.textContent = boundedJson(result);
    } catch (error) { promotionStatus.textContent = errorCopy(error); promotionOutput.textContent = errorCopy(error); reportError?.("Promotion readiness", error); }
    finally { readinessButton.disabled = false; promotionCandidateId.disabled = false; }
  });
  checkpointId.addEventListener("input", () => { handoffSignature = null; handoffRun.disabled = true; });
  promotionCandidateId.addEventListener("input", () => { handoffSignature = null; handoffRun.disabled = true; });
  const handoffPayload = () => ({ action: "promotion_handoff", candidate_id: id(promotionCandidateId.value.trim() || lastCandidateId, "Candidate ID"), checkpoint_id: id(checkpointId.value, "Checkpoint ID") });
  handoffReview.addEventListener("click", () => { try { const payload = handoffPayload(); handoffSignature = JSON.stringify(payload); promotionOutput.textContent = exactJson(payload); promotionDetails.open = true; promotionStatus.textContent = "Review this transfer. Agent Rocko checks approval and data compatibility before creating it."; handoffRun.disabled = false; } catch (error) { promotionStatus.textContent = errorCopy(error); } });
  handoffRun.addEventListener("click", async () => {
    let payload;
    try { payload = handoffPayload(); } catch (error) { promotionStatus.textContent = errorCopy(error); return; }
    if (JSON.stringify(payload) !== handoffSignature) { handoffRun.disabled = true; promotionStatus.textContent = "Handoff changed. Review it again."; return; }
    handoffRun.disabled = true; handoffReview.disabled = true; promotionCandidateId.disabled = true; checkpointId.disabled = true;
    promotionStatus.textContent = "Checking and saving the reviewed handoff…";
    try { promotionOutput.textContent = boundedJson(await governanceClient.selfBuild(payload)); promotionStatus.textContent = "Handoff saved. Portable build and guardian admission are still required."; }
    catch (error) { promotionStatus.textContent = errorCopy(error); promotionOutput.textContent = errorCopy(error); reportError?.("Promotion handoff", error); handoffReview.disabled = false; }
    finally { promotionCandidateId.disabled = false; checkpointId.disabled = false; handoffSignature = null; handoffReview.disabled = false; }
  });
  const promotionActions = el("div", "operation-detail-actions"); promotionActions.append(readinessButton, handoffReview, handoffRun);
  promotionPanel.append(el("div", "creator-form-grid two"), promotionActions, promotionStatus, promotionDetails);
  promotionPanel.children[3].append(field("Candidate ID", promotionCandidateId), field("Recovery checkpoint ID", checkpointId)); root.append(promotionPanel);
  const updatePanel = panel("APPLICATION UPDATE", "Apply changes and restart", "Apply reviewed Python, UI and supported engine script changes without rebuilding Linux. Agent Rocko keeps recovery files and verifies the update after restart. Library and native changes use their separate update paths.");
  const applyUpdate = button("Apply changes and restart", { primary: true });
  const updateStatus = el("p", "inline-notice", "Check the candidate above, then apply its reviewed changes.");
  updateStatus.setAttribute("role", "status"); updateStatus.setAttribute("aria-live", "polite");
  const refreshUpdate = button("Check update status");
  const sourceBackupNotice = el("p", "inline-notice", "");
  sourceBackupNotice.hidden = true;
  let updateTimer = null;
  const showUpdate = (result) => {
    const state = result.state;
    updateStatus.textContent = state === "completed" ? `Update verified. Accepted source revision ${result.request.source_revision}.` :
      state === "rolled_back" ? "The new version did not pass startup. The guardian restored the previous working code." :
      state === "queued" ? "Update saved. Waiting for the current task and other jobs to finish." :
      state === "restarting" ? "Applying checked changes and restarting Agent Rocko…" :
      state === "unavailable" ? result.reason : state === "cancelled" ? "Update cancelled. No new restart will be requested." :
      "Ready for a qualified application update.";
    const sourceNotice = result.active_source?.notice;
    sourceBackupNotice.textContent = typeof sourceNotice === "string" ? sourceNotice.slice(0, 1024) : "";
    sourceBackupNotice.hidden = !sourceBackupNotice.textContent;
    applyUpdate.disabled = ["queued", "restarting"].includes(state);
    applyUpdate.setAttribute("aria-busy", String(applyUpdate.disabled));
    updateStatus.setAttribute("aria-busy", String(applyUpdate.disabled));
    return applyUpdate.disabled;
  };
  const checkUpdate = async (waiting = false) => {
    clearTimeout(updateTimer);
    try {
      const busy = showUpdate(await governanceClient.applicationUpdate());
      if (busy && updatePanel.isConnected) updateTimer = setTimeout(() => checkUpdate(true), 1500);
    } catch (error) {
      if (waiting && updatePanel.isConnected) {
        updateStatus.textContent = "Agent Rocko is restarting. Waiting for the verified result…";
        updateTimer = setTimeout(() => checkUpdate(true), 2000);
      } else { updateStatus.textContent = errorCopy(error); refreshUpdate.disabled = false; }
    }
  };
  applyUpdate.addEventListener("click", async () => {
    if (applyUpdate.disabled) return;
    applyUpdate.disabled = true; applyUpdate.setAttribute("aria-busy", "true"); updateStatus.setAttribute("aria-busy", "true");
    updateStatus.textContent = "Checking this update and saving a recovery point…";
    try {
      showUpdate(await governanceClient.applicationUpdate({ action: "apply",
        candidate_id: id(promotionCandidateId.value.trim() || lastCandidateId, "Candidate ID"),
        checkpoint_id: id(checkpointId.value, "Recovery checkpoint ID") }));
      updateTimer = setTimeout(() => checkUpdate(true), 1500);
    } catch (error) { updateStatus.textContent = errorCopy(error); applyUpdate.disabled = false; applyUpdate.setAttribute("aria-busy", "false"); updateStatus.setAttribute("aria-busy", "false"); }
  });
  refreshUpdate.addEventListener("click", () => checkUpdate());
  updatePanel.append(applyUpdate, refreshUpdate, updateStatus, sourceBackupNotice); root.append(updatePanel);
  return root;
}
