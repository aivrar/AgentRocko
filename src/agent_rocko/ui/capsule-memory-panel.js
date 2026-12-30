"use strict";

const KINDS = ["note", "knowledge", "shared", "episode", "block"];
const OUTCOMES = ["unknown", "succeeded", "failed", "mixed"];
const CATEGORIES = ["fact", "preference", "pattern", "warning", "tip", "tool_insight"];
const RECALL_MODES = [["off", "Off"], ["pinned", "Always include"], ["relevant", "When relevant"]];
const ATTRIBUTE_DEFAULTS = { category: "fact", confidence: null, valid_from_ms: null, valid_to_ms: null, invalidated: false, read_only: false };
const validTime = (value) => value === null || (Number.isSafeInteger(value) && value >= 0 && value <= 253402300799999);
function validAttributes(value, version = null) {
  const hasRecall = value && Object.hasOwn(value, "recall_mode");
  const hasSource = value && Object.hasOwn(value, "source_block");
  return value && (version === null || (version === 5 ? !hasSource : hasRecall === (version >= 3) && hasSource === (version === 4))) &&
    Object.keys(value).length === (hasSource ? 8 : hasRecall ? 7 : 6) && (!hasRecall || RECALL_MODES.some(([key]) => key === value.recall_mode)) &&
    (!hasSource || (hasRecall && ["off", "pinned"].includes(value.recall_mode) && value.source_block &&
      Object.keys(value.source_block).length === 2 && typeof value.source_block.capsule_id === "string" &&
      typeof value.source_block.memory_id === "string" && ID.test(value.source_block.capsule_id) && ID.test(value.source_block.memory_id))) &&
    Object.keys(ATTRIBUTE_DEFAULTS).every((key) => Object.hasOwn(value, key)) &&
    CATEGORIES.includes(value.category) && (value.confidence === null || (typeof value.confidence === "number" && Number.isFinite(value.confidence) && value.confidence >= 0 && value.confidence <= 1)) &&
    validTime(value.valid_from_ms) && validTime(value.valid_to_ms) &&
    (value.valid_from_ms === null || value.valid_to_ms === null || value.valid_from_ms < value.valid_to_ms) &&
    typeof value.invalidated === "boolean" && typeof value.read_only === "boolean";
}
function localDate(value) {
  if (value === null || !validTime(value)) return "";
  const date = new Date(value);
  return new Date(value - date.getTimezoneOffset() * 60000).toISOString().slice(0, 23);
}
const dateValue = (value) => value ? new Date(value).getTime() : null;
const ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/;
const bytes = (value) => new TextEncoder().encode(value).length;
const EPISODE_DEFAULTS = { score: null, learnings: "", session_id: "" };
const validEpisode = value => value && Object.keys(value).length === 3 &&
  (value.score === null || (typeof value.score === "number" && Number.isFinite(value.score) && value.score >= 0 && value.score <= 1)) &&
  typeof value.learnings === "string" && bytes(value.learnings) <= 4096 && !value.learnings.includes("\0") &&
  typeof value.session_id === "string" && (value.session_id === "" || ID.test(value.session_id));
const uid = (prefix) => `${prefix}-${globalThis.crypto.randomUUID()}`;
const cleanupPolicy = value => value && Object.keys(value).length === 5 && typeof value.enabled === 'boolean' &&
  ['expired', 'invalidated', 'low_confidence'].includes(value.attention) &&
  Number.isSafeInteger(value.interval_seconds) && value.interval_seconds >= 60 && value.interval_seconds <= 86400 &&
  Number.isSafeInteger(value.batch_size) && value.batch_size >= 1 && value.batch_size <= 8 &&
  (value.attention === 'low_confidence' ? typeof value.max_confidence === 'number' && Number.isFinite(value.max_confidence) &&
    value.max_confidence >= 0 && value.max_confidence <= 1 : value.max_confidence === null);
function cleanupState(value, scope) {
  if (!value || value.schema_version !== 1 || value.capsule_id !== scope || value.automatic_deletion !== false ||
      !cleanupPolicy(value.policy) || !Number.isSafeInteger(value.revision) || value.revision < 0 || value.revision > 32768 ||
      (value.policy.enabled ? !Number.isSafeInteger(value.next_due_ms) || value.next_due_ms < 0 : value.next_due_ms !== null) ||
      (value.revision === 0 ? value.record !== null : !value.record || value.record.capsule_id !== scope ||
        value.record.revision !== value.revision || !/^[0-9a-f]{64}$/.test(value.record.sha256) ||
        Object.keys(value.policy).some(key => value.record.policy?.[key] !== value.policy[key]))) {
    throw new Error('Cleanup policy response is invalid. Reload before changing it.');
  }
  const last = value.last_run;
  if (last !== null && (!last || !['completed', 'blocked'].includes(last.status) ||
      !Number.isSafeInteger(last.policy_revision) || last.policy_revision < 1 || last.policy_revision > value.revision ||
      !Number.isSafeInteger(last.observed_at_ms) || !Array.isArray(last.records) || last.records.length > 8 ||
      typeof last.more_pending !== 'boolean' || last.records.some(row => !ID.test(row.memory_id) ||
        !Number.isSafeInteger(row.revision) || row.revision < 1 || row.archived !== true || !/^[0-9a-f]{64}$/.test(row.sha256)))) {
    throw new Error('Cleanup result response is invalid.');
  }
  if (!Array.isArray(value.runs) || value.runs.length > 8 || value.runs.some((pass, index) =>
      !pass || pass.capsule_id !== scope || !Number.isSafeInteger(pass.sequence) || pass.sequence < 1 || pass.sequence > 32768 ||
      (index > 0 && pass.sequence >= value.runs[index - 1].sequence) || !Number.isSafeInteger(pass.policy_revision) ||
      pass.policy_revision < 1 || pass.policy_revision > value.revision || !Number.isSafeInteger(pass.observed_at_ms) ||
      !/^[0-9a-f]{64}$/.test(pass.sha256) || !/^[0-9a-f]{64}$/.test(pass.policy_sha256) ||
      !Array.isArray(pass.records) || pass.records.length < 1 || pass.records.length > 8 || pass.records.some(row =>
        !ID.test(row.memory_id) || !Number.isSafeInteger(row.revision) || row.revision < 1 || row.archived !== true || !/^[0-9a-f]{64}$/.test(row.sha256))) ||
      (value.next_before_sequence !== null && (value.runs.length !== 8 || value.next_before_sequence !== value.runs.at(-1).sequence))) {
    throw new Error('Cleanup history response is invalid.');
  }
  return value;
}
const el = (tag, text = null, className = "") => {
  const node = document.createElement(tag);
  if (text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
};

function record(value, scope, id = null, revision = null) {
  if (!value || ![1, 2, 3, 4, 5].includes(value.schema_version) || value.instruction_authority !== false ||
      (value.schema_version >= 2 && !validAttributes(value.attributes, value.schema_version)) ||
      (value.schema_version === 1 && value.kind === "block") ||
      (value.schema_version === 4 && value.kind !== "block") ||
      (value.schema_version === 5 ? value.kind !== "episode" || !validEpisode(value.episode) : Object.hasOwn(value, "episode")) ||
      value.capsule_id !== scope || !ID.test(value.memory_id) ||
      (id !== null && value.memory_id !== id) || (revision !== null && value.revision !== revision) ||
      !Number.isSafeInteger(value.revision) || value.revision < 1 || value.revision > 32768 ||
      !KINDS.includes(value.kind) || !OUTCOMES.includes(value.outcome) || typeof value.archived !== "boolean" ||
      !Array.isArray(value.tags) || value.tags.length > 16 || value.tags.some((tag) => typeof tag !== "string" || bytes(tag) > 64) ||
      typeof value.title !== "string" || bytes(value.title) > 256 ||
      typeof value.content !== "string" || bytes(value.content) > 16384 ||
      typeof value.source !== "string" || bytes(value.source) > 512) {
    throw new Error("Saved memory response was invalid. Reload and try again.");
  }
  return value;
}

export function createCapsuleMemoryPanel({ applicationClient, capsuleId = null }) {
  const root = el("details", null, "panel capsule-memory");
  const body = el("div", null, "wo-stack");
  root.append(el("summary", "Saved memory"), body);
  let scope = capsuleId, controller = null, suspended = false, disposed = false;
  let page = null, selected = null, draft = null, historical = null, dirty = false;
  let query = "", kind = "", status = "active", filters = null, message = "", error = "", pending = null;
  let category = "", order = "id", minimumConfidence = "", validAt = "";
  let attention = "", reviewConfidence = "0.3";
  let searchOptionsOpen = false;
  let usage = null;
  let cleanup = null, cleanupPending = null;
  let maintenance = null, maintenanceDraft = null, maintenancePending = null, maintenanceOpen = false;
  const archiveCommands = new Map();
  let guardedButtons = [], dirtyFeedback = null, closeButton = null;
  const cancel = () => { controller?.abort(); controller = null; };
  const run = async (label, read, accept) => {
    if (disposed || suspended || controller || !scope) return;
    const current = new AbortController(); controller = current;
    message = label; error = ""; draw();
    try {
      const value = await read(current.signal);
      if (controller === current && !current.signal.aborted && !disposed && !suspended) accept(value);
    } catch (failure) {
      if (controller === current && !disposed && !suspended && failure?.name !== "AbortError") {
        message = ""; error = failure?.message || "Memory request failed. Your edits are still here.";
      }
    } finally {
      if (controller === current) { controller = null; draw(); }
    }
  };
  const browse = (afterId = "") => {
    let requestedFilters = filters;
    if (!afterId) {
      requestedFilters = { query: query.trim(), kind, status, category, order };
      if (attention) {
        requestedFilters.attention = attention;
        if (attention === "expired") requestedFilters.attention_at_ms = String(Date.now());
        if (attention === "low_confidence") {
          const value = Number(reviewConfidence);
          if (!reviewConfidence.trim() || !Number.isFinite(value) || value < 0 || value > 1) {
            error = "Enter a review confidence ceiling from 0 to 1."; draw(); return;
          }
          requestedFilters.max_confidence = String(value);
        }
      }
      if (minimumConfidence !== "") {
        const value = Number(minimumConfidence);
        if (!Number.isFinite(value) || value < 0 || value > 1) { error = "Minimum confidence must be0 to1."; draw(); return; }
        requestedFilters.min_confidence = String(value);
      }
      if (validAt && !attention) {
        const value = dateValue(validAt);
        if (!validTime(value)) { error = "Choose a valid date and time."; draw(); return; }
        requestedFilters.valid_at_ms = String(value);
      }
    }
    const params = new URLSearchParams({ action: "memory_search", capsule_id: scope, ...requestedFilters, after_id: afterId, limit: "12" });
    return run("Searching saved memory…", (signal) => applicationClient.invoke(`/history?${params}`, { signal }), (value) => {
      if (value?.schema_version !== 1 || value.capsule_id !== scope || value.instruction_authority !== false ||
          !Array.isArray(value.hits) || value.hits.length > 12 ||
          !(value.next_after_id === null || (typeof value.next_after_id === "string" && ID.test(value.next_after_id))) ||
          value.hits.some((hit) => hit.capsule_id !== scope || !ID.test(hit.memory_id) || typeof hit.title !== "string" || typeof hit.excerpt !== "string")) {
        throw new Error("Saved memory results were invalid. Search again.");
      }
      filters = requestedFilters;
      page = value; message = `${value.hits.length} ${value.hits.length === 1 ? "note" : "notes"} shown${value.next_after_id ? " · More available" : value.truncated ? filters.order === "recent" ? " · Latest saves only" : " · Top matches only" : ""}.`;
      archiveCommands.clear();
    });
  };
  const open = (id, revision = null) => {
    const params = new URLSearchParams({ action: "memory_get", capsule_id: scope, memory_id: id });
    if (revision !== null) params.set("revision", String(revision));
    return run("Reading saved memory…", (signal) => applicationClient.invoke(`/history?${params}`, { signal }), (value) => {
      const item = record(value, scope, id, revision);
      if (revision !== null) { historical = item; message = `Revision ${item.revision} · Read only`; }
      else { selected = item; draft = { ...item, attributes: { ...ATTRIBUTE_DEFAULTS, ...item.attributes }, tags: item.tags.join(", ") }; historical = null; dirty = false; pending = null; usage = null; message = `Revision ${item.revision} loaded.`; }
    });
  };
  const readMaintenance = (signal, before = 0) => applicationClient.invoke(`/history?action=memory_cleanup_policy&capsule_id=${encodeURIComponent(scope)}&before_sequence=${before}`, { signal });
  const loadMaintenance = () => run('Reading cleanup policy…', readMaintenance, value => {
    maintenance = cleanupState(value, scope); maintenanceDraft = { ...maintenance.policy }; maintenanceOpen = true;
    message = 'Cleanup policy loaded.';
  });
  const saveMaintenance = () => {
    if (!maintenance || draft) return;
    if (!maintenancePending) {
      if (!cleanupPolicy(maintenanceDraft)) { error = 'Use an interval of60–86400 seconds,1–8 notes per pass, and a confidence ceiling from0 to1 when needed.'; draw(); return; }
      const policy = { ...maintenanceDraft };
      if (policy.max_confidence === null) delete policy.max_confidence;
      maintenancePending = { action: 'memory_cleanup_configure', capsule_id: scope, policy,
        expected_revision: maintenance.revision, command_id: uid('memory-policy') };
    }
    const sent = maintenancePending;
    return run('Saving cleanup policy…', async signal => {
      const ack = await applicationClient.invoke('/orchestrators/actions', { method: 'POST', body: sent, signal });
      if (!ack || typeof ack.replayed !== 'boolean' || ack.record?.capsule_id !== scope ||
          ack.record.revision !== sent.expected_revision + 1 || !/^[0-9a-f]{64}$/.test(ack.record.sha256) ||
          !cleanupPolicy(ack.record.policy) || Object.keys(ack.record.policy).some(key => ack.record.policy[key] !== ({ max_confidence: null, ...sent.policy })[key])) {
        throw new Error('Cleanup change was not confirmed. Retry the same policy request.');
      }
      return readMaintenance(signal);
    }, value => {
      maintenance = cleanupState(value, scope); maintenanceDraft = { ...maintenance.policy }; maintenancePending = null;
      message = maintenance.policy.enabled ? 'Automatic archival enabled. First pass waits one interval.' : 'Automatic archival is off.';
    });
  };
  const readUsage = (more = false) => {
    const id = selected?.memory_id;
    if (!id) return;
    const cursor = more ? usage?.next_cursor : null;
    if (more && !cursor) return;
    const params = new URLSearchParams({ action: "memory_usage", capsule_id: scope, memory_id: id, ...cursor });
    return run("Checking accepted memory inputs…", (signal) => applicationClient.invoke(`/history?${params}`, { signal }), (value) => {
      const next = value?.next_cursor;
      if (value?.schema_version !== 1 || value.capsule_id !== scope || value.memory_id !== id ||
          value.instruction_authority !== false || value.scope !== "this_agent_accepted_inputs" ||
          !Number.isSafeInteger(value.accepted_inputs_scanned) || value.accepted_inputs_scanned < 0 || value.accepted_inputs_scanned > 64 ||
          !Array.isArray(value.evidence) || value.evidence.length > value.accepted_inputs_scanned ||
          value.captures_in_page !== value.evidence.length || value.history_complete !== (next === null) ||
          !(next === null || (next && ID.test(next.after_stream_id) && Number.isSafeInteger(next.after_sequence) && next.after_sequence >= 0 && next.after_sequence <= 1000000)) ||
          (cursor && next && next.after_stream_id === cursor.after_stream_id && next.after_sequence <= cursor.after_sequence) ||
          value.evidence.some((row) => !ID.test(row.event_id) || !ID.test(row.stream_id) ||
            !Number.isSafeInteger(row.revision) || row.revision < 1 || row.revision > 32768 ||
            !Number.isSafeInteger(row.sequence) || row.sequence < 1 ||
            !/^[a-f0-9]{64}$/.test(row.sha256) || !/^[a-f0-9]{64}$/.test(row.event_hash) ||
            !validTime(row.accepted_at_ms) || row.accepted_at_ms === null || !["chat", "worker_or_reviewer"].includes(row.kind))) {
        throw new Error("Memory usage response was invalid. Restart the check.");
      }
      usage = { ...value, captures: (more ? usage.captures : 0) + value.captures_in_page,
        scanned: (more ? usage.scanned : 0) + value.accepted_inputs_scanned };
      message = `Usage checked${next ? " · More history available" : " · End of retained history"}.`;
    });
  };
  const previewCleanup = (more = false) => {
    if (draft || !attention) return;
    const policy = more ? cleanup?.policy : { attention };
    if (!policy) return;
    if (!more && attention === "expired") policy.attention_at_ms = Date.now();
    if (!more && attention === "low_confidence") {
      const value = Number(reviewConfidence);
      if (!reviewConfidence.trim() || !Number.isFinite(value) || value < 0 || value > 1) {
        error = "Maximum confidence must be 0 to 1."; draw(); return;
      }
      policy.max_confidence = value;
    }
    const params = new URLSearchParams({ action: "memory_cleanup_preview", capsule_id: scope,
      ...policy, after_id: more ? cleanup.next_after_id : "" });
    return run("Previewing policy cleanup…", (signal) => applicationClient.invoke(`/history?${params}`, { signal }), (value) => {
      if (value?.schema_version !== 1 || value.capsule_id !== scope || value.instruction_authority !== false ||
          value.automatic_deletion !== false || JSON.stringify(value.policy) !== JSON.stringify(policy) ||
          !Array.isArray(value.candidates) || value.candidates.length > 32 ||
          !Number.isSafeInteger(value.locked_in_page) || value.locked_in_page < 0 || value.locked_in_page > 32 ||
          !(value.next_after_id === null || ID.test(value.next_after_id)) ||
          value.candidates.some((row) => !ID.test(row.memory_id) || typeof row.title !== "string" || bytes(row.title) > 256 ||
            !Number.isSafeInteger(row.revision) || row.revision < 1 || row.revision > 32768 || !/^[a-f0-9]{64}$/.test(row.sha256)) ||
          new Set(value.candidates.map((row) => row.memory_id)).size !== value.candidates.length) {
        throw new Error("Cleanup preview was invalid. Preview again.");
      }
      cleanup = { ...value, archived: false }; cleanupPending = null;
      message = "Cleanup preview ready. Inspect the listed notes before archiving.";
    });
  };
  const applyCleanup = () => {
    if (draft || !cleanup?.candidates.length || cleanup.archived) return;
    cleanupPending ??= { action: "memory_cleanup", capsule_id: scope, policy: { ...cleanup.policy },
      selections: cleanup.candidates.map(({ memory_id, revision, sha256 }) => ({ memory_id, revision, sha256 })),
      command_id: uid("memory-cleanup") };
    const sent = cleanupPending;
    return run("Archiving the inspected batch…", (signal) => applicationClient.invoke("/orchestrators/actions", {
      method: "POST", body: sent, signal,
    }), (value) => {
      if (value?.schema_version !== 1 || value.capsule_id !== scope || value.instruction_authority !== false ||
          value.automatic_deletion !== false || !Array.isArray(value.records) || value.records.length !== sent.selections.length ||
          value.records.some((row, index) => row.memory_id !== sent.selections[index].memory_id ||
            row.revision !== sent.selections[index].revision + 1 || row.archived !== true || !/^[a-f0-9]{64}$/.test(row.sha256))) {
        throw new Error("Cleanup response was invalid. Retry the same batch to confirm its receipt.");
      }
      cleanup = { ...cleanup, archived: true }; cleanupPending = null; page = null;
      message = `Archived ${value.records.length} ${value.records.length === 1 ? "note" : "notes"}${value.replayed ? " · Previous completion confirmed" : ""}. All revisions are retained.`;
    });
  };
  const archiveHit = (hit) => {
    if (draft || !Number.isSafeInteger(hit.revision) || hit.revision < 1 || hit.archived || hit.attributes?.read_only) return;
    const key = `${hit.memory_id}:${hit.revision}`;
    if (!archiveCommands.has(key)) archiveCommands.set(key, {
      action: "memory_archive", capsule_id: scope, memory_id: hit.memory_id,
      expected_revision: hit.revision, command_id: uid("memory-archive"),
    });
    const sent = archiveCommands.get(key);
    return run(`Archiving ${hit.title}…`, (signal) => applicationClient.invoke("/orchestrators/actions", {
      method: "POST", body: sent, signal,
    }), (value) => {
      const saved = record(value?.record, scope, hit.memory_id, hit.revision + 1);
      if (!saved.archived) throw new Error("Archive response was invalid. Reload the note to check its state.");
      page = { ...page, hits: page.hits.filter((item) => item.memory_id !== hit.memory_id) };
      archiveCommands.delete(key);
      message = `Archived ${hit.title}. Content and previous revisions are retained. Use Archived to inspect or restore it.`;
    });
  };
  const save = (archived = draft?.archived) => {
    const tags = draft.tags.split(",").map((tag) => tag.trim()).filter(Boolean);
    if (!ID.test(draft.memory_id)) { error = "Memory ID must start with a letter or digit and use letters, digits, period, colon, slash, underscore or hyphen (192 characters maximum)."; draw(); return; }
    if (!validAttributes(draft.attributes)) { error = "Check source IDs, confidence (0 to1) and validity dates. Valid until must follow valid from."; draw(); return; }
    if (draft.kind === "episode" && !validEpisode(draft.episode ?? EPISODE_DEFAULTS)) {
      error = "Use a quality score from 0 to 1 or leave it blank, learnings up to 4 KiB, and a valid session ID or blank."; draw(); return;
    }
    if (!draft.title.trim() || (!draft.content.trim() && !draft.attributes.source_block) || bytes(draft.title) > 256 || bytes(draft.content) > 16384 ||
        bytes(draft.source) > 512 || tags.length > 16 || tags.some((tag) => bytes(tag) > 64)) {
      error = "Enter a title and content, or choose a source block. Limits: title 256 bytes, content 16 KiB, source 512 bytes, 16 tags of 64 bytes each."; draw(); return;
    }
    const payload = { action: "memory_save", capsule_id: scope, memory_id: draft.memory_id,
      expected_revision: draft.revision, kind: draft.kind, title: draft.title, content: draft.content,
      tags, source: draft.source, outcome: draft.outcome, archived, attributes: { ...draft.attributes } };
    if (draft.kind === "episode") payload.episode = { ...EPISODE_DEFAULTS, ...draft.episode };
    const signature = JSON.stringify(payload);
    if (pending?.signature !== signature) pending = { signature, body: { ...payload, command_id: uid("memory-save") } };
    const sent = pending.body;
    return run("Saving memory…", (signal) => applicationClient.invoke("/orchestrators/actions", { method: "POST", body: sent, signal }), (value) => {
      const item = record(value?.record, scope, sent.memory_id, sent.expected_revision + 1);
      if (sent.episode && Object.keys(sent.episode).some(key => sent.episode[key] !== item.episode?.[key])) {
        throw new Error("Episode metadata was not confirmed. Retry the same save.");
      }
      selected = item; draft = { ...item, attributes: { ...ATTRIBUTE_DEFAULTS, ...item.attributes }, tags: item.tags.join(", ") }; historical = null; dirty = false;
      pending = null; page = null; usage = null; cleanup = null; cleanupPending = null;
      message = `${item.archived ? "Archived" : "Saved"} · Revision ${item.revision}${value.replayed ? " · Previous save confirmed" : ""}.`;
    });
  };
  const edit = (key, value) => {
    draft[key] = value; dirty = true;
    for (const [node, guard] of guardedButtons) node.disabled = Boolean(controller) || guard();
    if (dirtyFeedback) dirtyFeedback.hidden = false;
    if (closeButton) closeButton.textContent = "Discard edits";
  };
  const editAttribute = (key, value) => edit("attributes", { ...draft.attributes, [key]: value });
  function button(label, action, disabled = false) {
    const node = el("button", label, "button secondary"); node.type = "button";
    const guard = typeof disabled === "function" ? disabled : () => disabled;
    node.disabled = Boolean(controller) || guard(); guardedButtons.push([node, guard]);
    node.addEventListener("click", () => { if (!node.disabled) action(); }); return node;
  }
  function input(label, value, change, { area = false, readonly = false, maximum = 16384, type = "text", min, max, step, rows = 7 } = {}) {
    const wrap = el("label", null, "creator-field"); const node = el(area ? "textarea" : "input", null, "creator-input");
    node.setAttribute("aria-label", label); node.value = value; node.maxLength = maximum;
    node.disabled = Boolean(controller); node.readOnly = readonly;
    if (area) node.rows = rows;
    else { node.type = type; if (min !== undefined) node.min = min; if (max !== undefined) node.max = max; if (step !== undefined) node.step = step; }
    node.addEventListener("input", () => change(node.value)); wrap.append(el("span", label), node); return wrap;
  }
  function checkbox(label, value, change, readonly = false) {
    const wrap = el("label", null, "creator-check"), node = el("input", null, "creator-checkbox");
    node.type = "checkbox"; node.checked = value; node.disabled = Boolean(controller) || readonly;
    node.setAttribute("aria-label", label); node.addEventListener("change", () => change(node.checked));
    wrap.append(node, el("span", label)); return wrap;
  }
  function choice(label, value, entries, change, readonly = false) {
    const wrap = el("label", null, "creator-field"); const node = el("select", null, "creator-input");
    node.setAttribute("aria-label", label); node.disabled = Boolean(controller) || readonly;
    for (const [key, name] of entries) { const option = el("option", name); option.value = key; node.append(option); }
    node.value = value; node.addEventListener("change", () => change(node.value)); wrap.append(el("span", label), node); return wrap;
  }
  function draw() {
    if (disposed) return;
    guardedButtons = []; dirtyFeedback = null; closeButton = null;
    const description = el("p", "Reusable notes, knowledge and outcomes for this agent. Automatic recall is off unless you enable it for a note. Recalled notes are context data; they grant no new permissions.", "execution-history-note");
    const form = el("form", null, "execution-history-form");
    form.append(input("Search memory", query, (value) => { query = value; }, { maximum: 512 }),
      choice("Memory type", kind, [["", "All types"], ...KINDS.map((key) => [key, key[0].toUpperCase() + key.slice(1)])], (value) => { kind = value; }),
      choice("Memory status", status, [["active", "Active"], ["archived", "Archived"]], (value) => { status = value; }),
      button("Search notes", () => browse()), button("New note", () => {
        selected = null; historical = null; draft = { memory_id: uid("note"), revision: 0, kind: "note", title: "", content: "", tags: "", source: "", outcome: "unknown", archived: false, attributes: { ...ATTRIBUTE_DEFAULTS } };
        dirty = false; pending = null; error = ""; message = "New note · Not saved"; draw();
      }, draft !== null));
    const searchOptions = el("details", null, "memory-search-options");
    searchOptions.open = searchOptionsOpen;
    searchOptions.addEventListener("toggle", () => {
      if (searchOptions.isConnected) searchOptionsOpen = searchOptions.open;
    });
    const optionFields = el("div", null, "memory-search-options-grid");
    optionFields.append(
      choice("Order", order, [["id", "All matching words · Paged"], ["relevance", "Most relevant · Top matches"], ["recent", "Recently saved · Latest first"]], (value) => { order = value; }),
      choice("Category filter", category, [["", "All categories"], ...CATEGORIES.map((value) => [value, value.replaceAll("_", " ")])], (value) => { category = value; }),
      input("Minimum confidence (0–1)", minimumConfidence, (value) => { minimumConfidence = value; }, { type: "number", min: "0", max: "1", step: "0.01" }),
      input("Valid at (local time)", validAt, (value) => { validAt = value; }, { type: "datetime-local", step: "0.001", readonly: Boolean(attention) }));
    optionFields.append(
      choice("Review filter", attention, [["", "None"], ["expired", "Expired"], ["invalidated", "Invalidated"],
        ["low_confidence", "Low confidence"]], (value) => { attention = value; if (value) validAt = ""; searchOptionsOpen = true; draw(); }));
    if (attention === "low_confidence") optionFields.append(
      input("Maximum confidence (0–1)", reviewConfidence, (value) => { reviewConfidence = value; },
        { type: "number", min: "0", max: "1", step: "0.01" }));
    searchOptions.append(el("summary", "Search options"), optionFields,
      el("p", "Leave confidence and date blank to include all records. A review filter replaces the valid-at date. Relevance matches words. Recently saved includes edits and shows one page; use paged order to browse all notes.", "execution-history-note"),
      el("p", "Review filters only find candidates. Archive a note after inspecting it. Locked notes need an operator to unlock them. Archiving preserves history and does not free storage.", "execution-history-note"));
    searchOptions.append(button("Preview policy cleanup", () => previewCleanup(), () => !attention || draft !== null),
      el("p", "Cleanup applies its review rules to all of this agent’s memory, regardless of the search, type or category filters. Preview the affected notes before making changes.", "execution-history-note"));
    form.append(searchOptions);
    form.addEventListener("submit", (event) => { event.preventDefault(); browse(); });
    const feedback = el("p", message || "Search or create a note. Scheduled archival runs only when enabled.", "execution-history-note");
    feedback.setAttribute("role", "status"); body.replaceChildren(description, form, feedback); body.setAttribute("aria-busy", String(Boolean(controller)));
    if (error) { const failure = el("p", error, "inline-error"); failure.setAttribute("role", "alert"); body.append(failure); }
    const maintenanceSection = el('details'); maintenanceSection.open = maintenanceOpen;
    maintenanceSection.addEventListener('toggle', () => { maintenanceOpen = maintenanceSection.open; });
    maintenanceSection.append(el('summary', 'Automatic archival'));
    const maintenanceButtons = el('div', null, 'creator-actions');
    maintenanceButtons.append(button(maintenance ? 'Reload policy' : 'Load policy', loadMaintenance, () => maintenancePending !== null));
    maintenanceSection.append(maintenanceButtons);
    if (maintenanceDraft) {
      const locked = maintenancePending !== null;
      const grid = el('div', null, 'creator-form-grid two');
      grid.append(checkbox('Enable scheduled archival', maintenanceDraft.enabled, value => { maintenanceDraft.enabled = value; }, locked),
        choice('Archive notes that are', maintenanceDraft.attention,
          [['expired', 'Expired'], ['invalidated', 'Invalidated'], ['low_confidence', 'Low confidence']], value => {
            maintenanceDraft.attention = value; maintenanceDraft.max_confidence = value === 'low_confidence' ? 0.3 : null; draw();
          }, locked),
        input('Interval (seconds)', maintenanceDraft.interval_seconds, value => { maintenanceDraft.interval_seconds = Number(value); },
          { type: 'number', min: 60, max: 86400, step: 1, readonly: locked }),
        input('Notes per pass', maintenanceDraft.batch_size, value => { maintenanceDraft.batch_size = Number(value); },
          { type: 'number', min: 1, max: 8, step: 1, readonly: locked }));
      if (maintenanceDraft.attention === 'low_confidence') grid.append(input('Confidence ceiling', maintenanceDraft.max_confidence,
        value => { maintenanceDraft.max_confidence = String(value ?? '').trim() === '' ? NaN : Number(value); }, { type: 'number', min: 0, max: 1, step: 0.01, readonly: locked }));
      maintenanceSection.append(grid, el('p', 'Applies to this agent’s entire memory. Locked notes are skipped. History is preserved; archival uses storage. The app must be running and the agent active. No confidence decay or model calls.', 'execution-history-note'));
      maintenanceButtons.append(button(locked ? 'Retry same policy' : 'Save policy', saveMaintenance, () => draft !== null));
      maintenanceSection.append(el('p', maintenance.policy.enabled ? `Enabled · Next check at or after ${new Date(maintenance.next_due_ms).toLocaleString()}.` : 'Off', 'execution-history-note'));
      if (maintenance.last_run) {
        const last = maintenance.last_run;
        const reason = { PermissionError: 'check access and agent state', MemoryCapacityError: 'memory storage full', MemoryConflict: 'policy or note changed' }[last.reason] || 'check access and capacity';
        maintenanceSection.append(el('p', `Last pass: ${last.status === 'completed' ? `${last.records.length} archived` : `Blocked: ${reason}`} · ${new Date(last.observed_at_ms).toLocaleString()}${last.more_pending ? ' · More eligible notes remain.' : ''}`, 'execution-history-note'));
        for (const row of last.records) maintenanceSection.append(el('p', `${row.memory_id} · revision ${row.revision}`, 'execution-history-note'));
      }
      if (maintenance.runs?.length) {
        const history = el('details'); history.append(el('summary', 'Archived passes'));
        for (const pass of maintenance.runs) history.append(el('p', `${new Date(pass.observed_at_ms).toLocaleString()} · Policy revision ${pass.policy_revision} · ${pass.records.length} archived`, 'execution-history-note'));
        if (maintenance.next_before_sequence) history.append(button('Older passes', () => run('Reading older passes…',
          signal => readMaintenance(signal, maintenance.next_before_sequence), value => {
            const next = cleanupState(value, scope); maintenance = { ...maintenance, runs: next.runs, next_before_sequence: next.next_before_sequence };
            message = 'Older archival passes loaded.';
          }), () => maintenancePending !== null));
        maintenanceSection.append(history);
      }
    }
    body.append(maintenanceSection);
    const capacity = page?.capacity;
    if (capacity && ["bytes", "records", "revisions", "max_bytes", "max_records", "max_revisions"].every((key) =>
        Number.isSafeInteger(capacity[key]) && capacity[key] >= 0) && capacity.max_bytes > 0) {
      const storage = el("details");
      storage.append(el("summary", `Memory storage · ${(100 * capacity.bytes / capacity.max_bytes).toFixed(1)}% used`),
        el("p", `${(capacity.bytes / 1048576).toFixed(2)} / ${(capacity.max_bytes / 1048576).toFixed(0)} MiB retained · ${capacity.records} / ${capacity.max_records} notes · ${capacity.revisions} / ${capacity.max_revisions} revisions. Shared app capacity; includes archived notes and previous revisions. Archiving does not free storage.`, "execution-history-note"));
      if (Number.isSafeInteger(capacity.reserved_bytes) && capacity.reserved_bytes > 0) storage.append(
        el('p', `${capacity.reserved_bytes} bytes and ${capacity.reserved_revisions} revisions are reserved so enabled archival policies can always be stopped.`, 'execution-history-note'));
      body.append(storage);
    }
    if (page && !page.hits.length) body.append(el("p", "No matching notes.", "execution-history-note"));
    for (const hit of page?.hits ?? []) {
      const card = el("section", null, "execution-history-record");
      card.append(el("h4", hit.title), el("p", hit.excerpt, "history-message"),
        button("Open note", () => open(hit.memory_id), () => dirty || historical !== null));
      if (!hit.archived && filters?.attention) {
        if (hit.attributes?.read_only) card.append(el("p", "Locked · Open the note to review it.", "execution-history-note"));
        else {
          const archive = button("Archive", () => archiveHit(hit), () => draft !== null);
          archive.setAttribute("aria-label", `Archive ${hit.title}`); card.append(archive);
        }
      }
      body.append(card);
    }
    if (page?.next_after_id) body.append(button("Next notes", () => browse(page.next_after_id)));
    if (cleanup) {
      const review = el("section", null, "panel wo-stack");
      review.append(el("h4", "Cleanup preview"), el("p", `${cleanup.candidates.length} ${cleanup.candidates.length === 1 ? "candidate" : "candidates"} · ${cleanup.locked_in_page} locked excluded. Policy: ${cleanup.policy.attention.replaceAll("_", " ")}${cleanup.policy.attention_at_ms !== undefined ? ` at ${new Date(cleanup.policy.attention_at_ms).toLocaleString()}` : cleanup.policy.max_confidence !== undefined ? ` ≤ ${cleanup.policy.max_confidence}` : ""}. Archiving preserves history; it does not free storage.`, "execution-history-note"));
      for (const row of cleanup.candidates) {
        const note = el("p", `${row.title} · ${row.memory_id} · Revision ${row.revision} `, "execution-history-note");
        note.append(button("Inspect note", () => open(row.memory_id), () => dirty || historical !== null));
        review.append(note);
      }
      const cleanupActions = el("div", null, "creator-actions");
      if (cleanup.candidates.length && !cleanup.archived) cleanupActions.append(button(
        cleanupPending ? "Retry same batch" : `Archive ${cleanup.candidates.length} ${cleanup.candidates.length === 1 ? "note" : "notes"}`, applyCleanup, () => draft !== null));
      if (cleanup.archived) review.append(el("p", "This batch is archived. Previous revisions remain available.", "execution-history-note"));
      if (cleanup.next_after_id) cleanupActions.append(button("Next cleanup page", () => previewCleanup(true), () => draft !== null || cleanupPending !== null));
      cleanupActions.append(button("Close cleanup", () => { cleanup = null; cleanupPending = null; draw(); }));
      review.append(cleanupActions);
      body.append(review);
    }
    if (!draft) return;
    const item = historical ?? draft, readonly = historical !== null;
    const attrs = item.attributes ?? ATTRIBUTE_DEFAULTS;
    const locked = !readonly && selected?.attributes?.read_only && draft.attributes.read_only;
    const contentReadonly = readonly || locked;
    const editor = el("section", null, "panel wo-stack");
    editor.append(el("h4", readonly ? `Revision ${item.revision} · Read only` : `${item.revision ? "Edit note" : "New note"}${item.archived ? " · Archived" : ""}`),
      input("Note title", item.title, (value) => edit("title", value), { readonly: contentReadonly, maximum: 256 }),
      input(attrs.source_block ? "Local override (optional)" : "Note content", item.content, (value) => edit("content", value), { readonly: contentReadonly, area: true, rows: attrs.source_block ? 3 : 7 }),
      choice("Note type", item.kind, KINDS.map((key) => [key, key[0].toUpperCase() + key.slice(1)]), (value) => {
        edit("kind", value);
        if (value !== "block" && draft.attributes.source_block) {
          const next = { ...draft.attributes }; delete next.source_block; edit("attributes", next);
        }
        draw();
      }, contentReadonly));
    if (item.kind === "episode") {
      const meta = item.episode ?? EPISODE_DEFAULTS;
      const change = (key, value) => edit("episode", { ...EPISODE_DEFAULTS, ...draft.episode, [key]: value });
      const grid = el("div", null, "creator-form-grid");
      grid.append(
        choice("Episode outcome", item.outcome, OUTCOMES.map(key => [key, key === "unknown" ? "Not rated" : key[0].toUpperCase() + key.slice(1)]), value => edit("outcome", value), contentReadonly),
        input("Quality score (0–1)", meta.score ?? "", value => change("score", value.trim() ? Number(value) : null), { readonly: contentReadonly, type: "number", min: "0", max: "1", step: "0.01" }),
        input("Session ID (optional)", meta.session_id, value => change("session_id", value), { readonly: contentReadonly, maximum: 192 }));
      editor.append(grid,
        input("Learnings", meta.learnings, value => change("learnings", value), { readonly: contentReadonly, area: true, rows: 3, maximum: 4096 }),
        el("p", "Quality rates the outcome; confidence rates knowledge certainty. Leave unknown values blank. Session ID records the origin without granting access. Learnings are searchable and included in enabled recall within its existing limits.", "execution-history-note"));
    }
    if (item.kind === "block") {
      editor.append(choice("Block source", attrs.source_block ? "inherited" : "local",
        [["local", "This agent"], ["inherited", "Another saved block"]], (value) => {
          const next = { ...draft.attributes };
          if (value === "inherited") {
            next.source_block = { capsule_id: "", memory_id: "" };
            next.recall_mode = next.recall_mode === "pinned" ? "pinned" : "off";
          } else delete next.source_block;
          edit("attributes", next); draw();
        }, contentReadonly));
      if (attrs.source_block) {
        const source = attrs.source_block;
        editor.append(
          input("Source agent ID", source.capsule_id, (value) => editAttribute("source_block", { ...draft.attributes.source_block, capsule_id: value }), { readonly: contentReadonly, maximum: 192 }),
          input("Source block ID", source.memory_id, (value) => editAttribute("source_block", { ...draft.attributes.source_block, memory_id: value }), { readonly: contentReadonly, maximum: 192 }),
          el("p", "Use the agent ID from the Agent selector (for example, rocko) and the source note's Memory ID. Both you and this agent need read access to the source. Grant access in Manage before linking.", "execution-history-note"),
          el("p", "Leave local text blank to inherit the latest valid source. Local text overrides it. Accepted requests keep their captured revision. Only direct blocks can be inherited.", "execution-history-note"));
      }
    }
    editor.append(choice("Use in context", attrs.recall_mode ?? "off", attrs.source_block ? RECALL_MODES.filter(([key]) => key !== "relevant") : RECALL_MODES,
      (value) => editAttribute("recall_mode", value), contentReadonly),
      el("p", attrs.source_block
        ? "Includes this block in new requests when enabled. Unavailable sources are reported. Space is limited; accepted requests keep their saved revision."
        : "Always include takes priority. When relevant uses words in a new message to find active notes. Each request can include up to 8 notes and 4 KiB of excerpts; omitted content is identified. Requests already running keep their original notes.", "execution-history-note"));
    editor.append(el("p", "Used by this agent's chats and new worker/reviewer operations with history access. Context is fixed per accepted chat turn or worker attempt. Other agents receive only their own enabled notes or explicitly linked blocks.", "execution-history-note"));
    if (selected && !readonly) {
      const section = el("section", null, "wo-stack");
      const usageActions = el("div", null, "creator-actions");
      usageActions.append(button(usage ? "Refresh usage" : "Check usage", () => readUsage()));
      section.append(usageActions);
      if (usage) {
        section.append(el("p", `${usage.captures} ${usage.captures === 1 ? "capture" : "captures"} in ${usage.scanned} accepted inputs checked${usage.next_cursor ? " · Partial history" : " · End of retained history"}. All revisions of this note, by this agent only. Accepted input does not prove inference success or model attention.`, "execution-history-note"));
        if (usage.next_cursor) usageActions.append(button("Check more history", () => readUsage(true)));
        if (usage.evidence.length) {
          const evidence = el("details");
          evidence.append(el("summary", "Capture evidence"), el("p", "Latest page, up to 8 records shown. Refresh starts a new scan to include newly appended inputs.", "execution-history-note"));
          for (const row of usage.evidence.slice(-8)) evidence.append(el("p", `Revision ${row.revision} · ${row.kind === "chat" ? "Chat" : "Worker/reviewer"} · ${new Date(row.accepted_at_ms).toLocaleString()} · Event ${row.event_id} · ${row.stream_id} #${row.sequence} · Note SHA-256 ${row.sha256}`, "execution-history-note"));
          section.append(evidence);
        }
      }
      editor.append(section);
    }
    if (locked) editor.append(el("p", "Locked. Open Details & revisions and uncheck Locked to edit.", "execution-history-note"));
    const more = el("details");
    const flags = el("div", null, "creator-actions");
    flags.append(
      checkbox("Invalidated", attrs.invalidated, (value) => editAttribute("invalidated", value), contentReadonly),
      checkbox("Locked", attrs.read_only, (value) => { editAttribute("read_only", value); draw(); }, readonly));
    more.append(el("summary", "Details & revisions"),
      el("p", "Shared notes use this agent's existing read and publish permissions. Archiving preserves all revisions; it does not erase data.", "execution-history-note"),
      input("Memory ID", item.memory_id, (value) => edit("memory_id", value), { readonly: readonly || selected !== null, maximum: 192 }),
      input("Tags (comma-separated)", readonly ? item.tags.join(", ") : item.tags, (value) => edit("tags", value), { readonly: contentReadonly, maximum: 1040 }),
      input("Source", item.source, (value) => edit("source", value), { readonly: contentReadonly, maximum: 512 }),
      choice("Category", attrs.category, CATEGORIES.map((value) => [value, value.replaceAll("_", " ")]), (value) => editAttribute("category", value), contentReadonly),
      input("Confidence (0–1)", attrs.confidence ?? "", (value) => editAttribute("confidence", value.trim() ? Number(value) : null), { readonly: contentReadonly, type: "number", min: "0", max: "1", step: "0.01" }),
      el("p", "Confidence is an author estimate: 0 to 1, or blank for unknown. Validity uses your local time; the ending time is exclusive. Blocks are reusable context data, not system instructions.", "execution-history-note"),
      input("Valid from (local time)", localDate(attrs.valid_from_ms), (value) => editAttribute("valid_from_ms", dateValue(value)), { readonly: contentReadonly, type: "datetime-local", step: "0.001" }),
      input("Valid until (local time)", localDate(attrs.valid_to_ms), (value) => editAttribute("valid_to_ms", dateValue(value)), { readonly: contentReadonly, type: "datetime-local", step: "0.001" }),
      flags,
      el("p", `ID: ${item.memory_id} · Revision ${item.revision} · Content limit 16 KiB`, "execution-history-note"));
    if (selected?.revision > 1) more.append(button("Previous revision", () => open(selected.memory_id, item.revision - 1), () => dirty || item.revision <= 1));
    editor.append(more);
    const actions = el("div", null, "creator-actions");
    if (readonly) actions.append(button("Back to current", () => { historical = null; message = `Revision ${draft.revision} loaded.`; draw(); }));
    else {
      actions.append(button("Save note", () => save(), locked), button(draft.archived ? "Restore note" : "Archive note", () => save(!draft.archived), () => !selected || dirty || locked));
      if (selected) actions.append(button("Reload latest", () => open(selected.memory_id)));
      closeButton = button(dirty ? "Discard edits" : "Close note", () => { draft = null; selected = null; historical = null; dirty = false; pending = null; error = ""; message = "Editor closed."; draw(); });
      actions.append(closeButton);
      dirtyFeedback = el("p", "Unsaved edits. Reload latest replaces this draft with the saved version.", "execution-history-note");
      dirtyFeedback.hidden = !dirty; editor.append(dirtyFeedback);
    }
    editor.append(actions); body.append(editor);
  }
  draw();
  return { element: root,
    hasPendingChanges() {
      return Boolean(controller || dirty || pending || cleanupPending || maintenancePending ||
        (maintenanceDraft && Object.keys(maintenanceDraft).some(key => maintenanceDraft[key] !== maintenance?.policy[key])));
    },
    setCapsule(value) {
      if (scope === value) return;
      cancel(); scope = value; page = null; selected = null; draft = null; historical = null; dirty = false; usage = null; cleanup = null; cleanupPending = null;
      maintenance = null; maintenanceDraft = null; maintenancePending = null; maintenanceOpen = false;
      query = ""; kind = ""; status = "active"; filters = null; message = ""; error = ""; pending = null;
      category = ""; order = "id"; minimumConfidence = ""; validAt = "";
      attention = ""; reviewConfidence = "0.3"; searchOptionsOpen = false; archiveCommands.clear(); draw();
    },
    suspend() { suspended = true; cancel(); message = ""; draw(); },
    resume() { suspended = false; },
    dispose() { disposed = true; cancel(); },
  };
}
