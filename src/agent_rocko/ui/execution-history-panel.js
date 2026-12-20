"use strict";

const HASH = /^[0-9a-f]{64}$/;
const ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}$/;
const SELECTORS = new Set(["arguments", "result", "receipt", "output"]);
const STATUSES = new Set(["prepared", "succeeded", "failed", "indeterminate", "recorded"]);
const FIELDS = ["schema_version", "record_id", "stream_id", "sequence", "selector", "capsule_id",
  "operation_id", "workload_id", "attempt", "tool_id", "tool_version", "role_id", "status", "event_type",
  "event_hash", "payload_sha256", "content_sha256", "size_bytes", "representation", "graph_event_hash",
  "graph_sha256", "prepared_event_hash", "plan_event_hash", "receipt_sha256"];
const LABELS = { arguments: "Tool inputs", result: "Tool result", receipt: "Tool failure", output: "Published output" };

function requireValue(condition) {
  if (!condition) throw new TypeError("Saved execution evidence failed verification");
}

export function validateExecutionRecord(value, capsuleId = null) {
  requireValue(value !== null && typeof value === "object" && !Array.isArray(value));
  requireValue(Object.keys(value).length === FIELDS.length && FIELDS.every((key) => Object.hasOwn(value, key)));
  requireValue(value.schema_version === "1.0.0" && SELECTORS.has(value.selector) && STATUSES.has(value.status));
  for (const key of ["stream_id", "capsule_id", "operation_id", "workload_id", "role_id", "event_type"]) requireValue(typeof value[key] === "string" && ID.test(value[key]));
  for (const key of ["tool_id", "tool_version"]) requireValue(value[key] === null || (typeof value[key] === "string" && ID.test(value[key])));
  for (const key of ["record_id", "event_hash", "payload_sha256", "content_sha256", "graph_event_hash", "graph_sha256", "receipt_sha256"]) requireValue(HASH.test(value[key]));
  for (const key of ["prepared_event_hash", "plan_event_hash"]) requireValue(value[key] === null || HASH.test(value[key]));
  for (const key of ["sequence", "attempt", "size_bytes"]) requireValue(Number.isSafeInteger(value[key]) && value[key] > 0);
  requireValue(value.size_bytes <= 2097152 && ["canonical_json", "artifact_utf8"].includes(value.representation));
  requireValue(capsuleId === null || value.capsule_id === capsuleId);
  return value;
}

export function validateExecutionPage(value, capsuleId = null) {
  requireValue(value?.schema_version === "1.0.0" && Array.isArray(value.hits) && value.hits.length <= 32);
  requireValue(value.coverage?.body_indexed === false && value.coverage?.coverage_complete === false);
  requireValue(value.next_cursor === null || (typeof value.next_cursor === "string" && value.next_cursor.length <= 1024));
  value.hits.forEach((hit) => validateExecutionRecord(hit, capsuleId));
  return value;
}

export function validateExecutionRecall(value, expected, offset = 0) {
  requireValue(value !== null && typeof value === "object" && !Array.isArray(value));
  const { content, next_offset: next, offset: actualOffset, ...metadata } = value;
  validateExecutionRecord(metadata, expected.capsule_id);
  requireValue(FIELDS.every((key) => metadata[key] === expected[key]));
  requireValue(actualOffset === offset && Number.isSafeInteger(offset) && offset >= 0);
  requireValue(typeof content === "string");
  const bytes = new TextEncoder().encode(content).length;
  requireValue(bytes <= 16000 && offset + bytes <= metadata.size_bytes);
  requireValue(next === null ? offset + bytes === metadata.size_bytes :
    Number.isSafeInteger(next) && next === offset + bytes && next > offset && next < metadata.size_bytes);
  return value;
}

function el(tag, text = null, className = "") {
  const node = document.createElement(tag);
  if (text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function createExecutionHistoryPanel({ applicationClient, capsuleId = null }) {
  const root = el("details", null, "panel execution-history");
  const heading = el("summary", "Saved work");
  const body = el("div", null, "wo-stack");
  root.append(heading, body);
  let scope = capsuleId;
  let controller = null;
  let suspended = false;
  let disposed = false;
  let busy = false;
  let page = null;
  let selected = null;
  let recalled = null;
  let error = null;
  let selector = "";
  let operation = "";
  let query = "";
  let searchFilters = null;
  const cancel = () => { controller?.abort(); controller = null; busy = false; };

  const run = async (read, accept) => {
    if (disposed || suspended) return;
    cancel();
    const current = new AbortController();
    controller = current;
    busy = true; error = null; draw();
    try {
      const value = await read(current.signal);
      if (!disposed && !suspended && controller === current && !current.signal.aborted) accept(value);
    } catch (failure) {
      if (!disposed && !suspended && controller === current && failure?.name !== "AbortError") {
        error = "Saved work could not be verified or read. Refresh and try again.";
        recalled = null;
      }
    } finally {
      if (controller === current) { controller = null; busy = false; draw(); }
    }
  };

  const search = (cursor = null, refresh = false) => {
    if (!cursor) searchFilters = { selector, operation: operation.trim(), query: query.trim() };
    const filters = searchFilters;
    selected = null; recalled = null; page = null;
    const currentScope = scope;
    const params = new URLSearchParams({ action: "search_execution", limit: "16" });
    if (currentScope) params.set("capsule_id", currentScope);
    if (filters.selector) params.set("selector", filters.selector);
    if (filters.operation) params.set("operation_id", filters.operation);
    if (filters.query) params.set("query", filters.query);
    if (cursor) params.set("cursor", cursor);
    const searchPath = `/history?${params}`;
    if (searchPath.length > 4096) {
      cancel();
      error = "Search query is too long for a saved-work request. Shorten the query and try again.";
      draw();
      return;
    }
    return run(async (signal) => {
      if (refresh) {
        const refreshParams = new URLSearchParams({ action: "refresh_execution" });
        if (filters.operation) refreshParams.set("operation_id", filters.operation);
        await applicationClient.invoke(`/history?${refreshParams}`, { signal });
      }
      return validateExecutionPage(await applicationClient.invoke(searchPath, { signal }), currentScope);
    }, (value) => { page = value; });
  };

  const recall = (hit, offset = 0) => {
    selected = hit; recalled = null;
    const params = new URLSearchParams({ action: "recall_execution", record_id: hit.record_id, offset: String(offset), limit: "4096" });
    return run(async (signal) => validateExecutionRecall(await applicationClient.invoke(`/history?${params}`, { signal }), hit, offset),
      (value) => { recalled = value; });
  };

  function button(label, action) {
    const node = el("button", label, "button secondary");
    node.type = "button"; node.disabled = busy;
    node.addEventListener("click", action);
    return node;
  }

  function draw() {
    if (disposed) return;
    const explanation = el("p", "Search saved tool inputs, results and agent outputs. Open a result to inspect its verified content.", "execution-history-note");
    const form = el("form", null, "execution-history-form");
    const choice = el("select", null, "creator-input");
    choice.setAttribute("aria-label", "Saved work type");
    for (const [value, label] of [["", "All saved work"], ...Object.entries(LABELS)]) {
      const option = el("option", label); option.value = value; choice.append(option);
    }
    choice.value = selector;
    choice.addEventListener("change", () => { selector = choice.value; });
    const input = el("input", null, "creator-input");
    input.value = operation; input.maxLength = 192;
    input.placeholder = "Operation ID (optional)";
    input.setAttribute("aria-label", "Saved work operation ID");
    input.addEventListener("input", () => { operation = input.value; });
    const contentQuery = el("input", null, "creator-input");
    contentQuery.type = "search"; contentQuery.value = query; contentQuery.maxLength = 4096;
    contentQuery.placeholder = "Find in saved content";
    contentQuery.setAttribute("aria-label", "Search saved content");
    contentQuery.addEventListener("input", () => { query = contentQuery.value; });
    form.append(contentQuery, choice, input, button("Browse", () => search()), button("Refresh", () => search(null, true)));
    form.addEventListener("submit", (event) => { event.preventDefault(); search(); });
    const progress = el("p", busy ? "Reading and verifying saved work…" :
      "Coverage is partial. Refresh checks more saved work; enter an operation ID to focus the update.", "execution-history-note");
    progress.setAttribute("role", "status");
    body.replaceChildren(explanation, form, progress);
    body.setAttribute("aria-busy", String(busy));
    if (error) body.append(el("p", error, "inline-error"));
    for (const hit of page?.hits ?? []) {
      const card = el("article", null, "history-result panel");
      card.append(el("strong", `${LABELS[hit.selector]} · ${hit.tool_id || hit.role_id}`),
        el("p", `${hit.status === "prepared" ? "Inputs saved; outcome listed separately" : hit.status === "recorded" ? "Saved" : hit.status} · ${hit.workload_id}`, "execution-history-note"),
        button("Open", () => recall(hit)));
      const details = el("details");
      details.append(el("summary", "Source details"), el("p", `Owner: ${hit.capsule_id} · Operation: ${hit.operation_id} · Attempt: ${hit.attempt}`));
      card.append(details); body.append(card);
    }
    if (page && !page.hits.length) body.append(el("p", page.next_cursor
      ? "No matches in this batch. Continue to check more saved work."
      : "No matches in the indexed records checked. Refresh can discover more saved work.", "execution-history-note"));
    if (page?.next_cursor) body.append(button("Next results", () => search(page.next_cursor)));
    if (recalled) {
      const detail = el("section", null, "panel");
      detail.append(el("h4", LABELS[recalled.selector]), el("pre", recalled.content, "media-json history-message"));
      const actions = el("div", null, "creator-actions");
      if (recalled.offset > 0) actions.append(button("First page", () => recall(selected)));
      if (recalled.next_offset !== null) actions.append(button("Next page", () => recall(selected, recalled.next_offset)));
      actions.append(button("Close evidence", () => { recalled = null; selected = null; draw(); }));
      const proof = el("details");
      proof.append(el("summary", "Verification"), el("p", `${recalled.representation === "canonical_json" ? "Canonical JSON" : "Saved UTF-8 artifact"} · Bytes ${recalled.offset}–${recalled.next_offset ?? recalled.size_bytes} of ${recalled.size_bytes}`),
        el("code", recalled.receipt_sha256));
      detail.append(actions, proof); body.append(detail);
    }
  }
  draw();
  return {
    element: root,
    setCapsule(value) {
      if (scope === value) return;
      cancel(); scope = value; page = null; selected = null; recalled = null; error = null;
      selector = ""; operation = ""; query = ""; searchFilters = null; draw();
    },
    suspend() { suspended = true; cancel(); recalled = null; page = null; draw(); },
    resume() { suspended = false; },
    dispose() { disposed = true; cancel(); },
  };
}
