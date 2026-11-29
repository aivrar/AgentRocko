import assert from "node:assert/strict";
import test from "node:test";
import { activityHistory, conversationWaitState, createSavedActivityPanel, validateSavedActivity, savedSummaryLines,
  requestFailureTitle, requestFailureExplanation } from "../../src/agent_rocko/ui/saved-chat-activity.js";
import { FirstPartyApplicationClient } from "../../src/agent_rocko/ui/application-client.js";

const capsule = { capsuleId: "rocko", sessionId: "rocko-session" };

test("a failed turn says why in plain words", () => {
  const cases = [
    ["unauthorized_tool_call", "Model asked for a missing tool", /tool it doesn't have.*Nothing from that reply ran/],
    ["timeout", "Model stopped responding", /stopped responding/],
    ["truncated_response", "Model reply cut off", /cut off/],
    ["provider_rate_limited", "Provider rate limit", /limiting requests/],
    ["provider_account_unavailable", "Model login unavailable", /run out or lost its sign-in/],
    ["provider_server_error", "Model connection failed", /connection to the model failed/],
    ["provider_unavailable", "Model connection failed", /connection to the model failed/],
    ["transport_error", "Model connection failed", /connection to the model failed/],
    ["name_resolution_failed", "Model connection failed", /connection to the model failed/],
  ];
  for (const [code, title, why] of cases) {
    assert.equal(requestFailureTitle(code), title);
    assert.match(requestFailureExplanation(code), why);
  }
  assert.equal(requestFailureTitle("something_new"), "Turn failed");
  assert.equal(requestFailureExplanation("something_new"), null);
});

test("a timed-out turn reads plainly", async () => {
  const { requestFailureExplanation, savedWorkLines } = await import("../../src/agent_rocko/ui/saved-chat-activity.js");
  assert.match(requestFailureExplanation("task_timeout"), /saved.*Carry on/);
  const raw = JSON.stringify({ completed_actions: [{ tool_id: "application.workspaces.create_file" },
    { tool_id: "application.workspaces.create_file" }, { tool_id: "application.orchestrators.run_workflow" }], omitted_actions: 3 });
  assert.deepEqual(savedWorkLines(raw), ["create file (2)", "run workflow", "and 3 earlier"]);
  assert.deepEqual(savedWorkLines("not json"), []);
  assert.deepEqual(savedWorkLines("{}"), []);
});

test("foreground wait feedback follows the current request without inventing progress", () => {
  const snapshot = { phase: "streaming", activeTurn: { requestId: "now" }, activityTurns: [
    { requestId: "old", current: { kind: "tool", status: "running", label: "Old synthesis" } },
    { requestId: "now", current: { kind: "model", status: "running", label: "Model · step 3" } }
  ] };
  assert.deepEqual(conversationWaitState(snapshot), { busy: true, label: "Waiting for model response · Model · step 3" });
  const cold = "Starting Claude's tools (first use after start)...";
  snapshot.activityTurns[1].current = { activity_id: "account-tool-startup", kind: "system", status: "running", label: cold };
  assert.deepEqual(conversationWaitState(snapshot), { busy: true, label: cold });
  snapshot.activityTurns[1].current = { kind: "tool", status: "running", label: "Speech status" };
  assert.equal(conversationWaitState(snapshot).label, "Running · Speech status");
  snapshot.activityTurns[1].current.status = "completed";
  assert.equal(conversationWaitState(snapshot).label, "Preparing the next step… Last activity: Speech status");
  snapshot.activeTurn.requestId = "new";
  assert.equal(conversationWaitState(snapshot).label, "Preparing your request…");
  assert.equal(conversationWaitState({ phase: "ready", activityTurns: snapshot.activityTurns }), null);
  assert.equal(conversationWaitState({ phase: "failed" }), null);
});

test("approval and cancellation waits identify what the user is waiting for", () => {
  assert.equal(conversationWaitState({ phase: "waiting_approval" }).busy, false);
  for (const phase of ["cancelling", "stopping"]) assert.match(conversationWaitState({ phase }).label, /Stopping/);
  for (const phase of ["reconciling", "checking_activity"]) assert.match(conversationWaitState({ phase }).label, /Checking saved/);
  assert.match(conversationWaitState({ phase: "loading" }).label, /Opening/);
  assert.match(conversationWaitState({ phase: "working" }).label, /waiting for recorded activity/);
});

test("provider refusal directs a first user to account and connection checks", () => {
  const raw = JSON.stringify({ status: "failed", metrics_scope: "final_model_response", result: null,
    failure: { error_code: "upstream_status", error_type: "ModelProviderError" } });
  assert.equal(requestFailureTitle("upstream_status"), "Connection rejected");
  assert.match(requestFailureExplanation("upstream_status"), /credits, sign-in and model access/);
  assert.match(savedSummaryLines(raw, "failed")[1], /Connections/);
  assert.ok(!savedSummaryLines(raw, "failed").join(" ").includes("ModelProviderError"));
});

test("saved step exhaustion explains unfinished work without claiming automatic recovery", () => {
  const raw = JSON.stringify({ status: "failed", metrics_scope: "final_model_response", result: null,
    failure: { error_code: "tool_turn_limit", error_type: "HarnessChatToolTurnLimit" } });
  const lines = savedSummaryLines(raw, "failed");
  assert.equal(lines[0], "Request failed");
  assert.match(lines[1], /limit before finishing/);
  assert.match(lines[1], /Saved results remain available/);
  assert.match(lines[1], /Review them before starting/);
  assert.ok(!lines.join(" ").includes("HarnessChatToolTurnLimit"));
});

test("provider failure uses clear copy while preserving saved diagnostics", () => {
  const raw = JSON.stringify({ status: "failed", metrics_scope: "final_model_response", result: null,
    failure: { error_code: "provider_failed", error_type: "NativeCliTerminalFailure" } });
  assert.equal(requestFailureTitle("provider_failed"), "Model run failed");
  assert.match(requestFailureExplanation("provider_failed"), /Review saved activity/);
  assert.ok(!savedSummaryLines(raw, "failed").join(" ").includes("NativeCliTerminalFailure"));
  assert.equal(requestFailureTitle("task_timeout"), "Task timed out");
  assert.equal(requestFailureTitle("runtime_error"), "Agent run failed");
});

test("saved metrics distinguish the final response and keep diagnostic JSON collapsed", async (t) => {
  documentFixture(t);
  const raw = JSON.stringify({ status: "completed", metrics_scope: "final_model_response", result: {
    observed_model: "fixture", latency_ms: 21490.8, first_output_ms: 12.5,
    usage: { prompt_tokens: 38518, completion_tokens: 54 } } });
  const lines = savedSummaryLines(raw, "completed");
  assert.match(lines.join("\n"), /Final model response · fixture · 21.5 s/);
  assert.match(lines.join("\n"), /Observed output 13 ms/);
  assert.match(lines.join("\n"), /Buffered CLIs report a completed response, not the first generated token/);
  assert.ok(lines.includes("Metrics cover the final model call."));
  assert.ok(!lines.join("\n").includes("total"));
  assert.deepEqual(savedSummaryLines(raw, "failed"), ["Request failed"]);
  assert.deepEqual(savedSummaryLines("invalid JSON", "completed"), ["Response complete"]);
  let calls = 0;
  const panel = createSavedActivityPanel({ invoke: async () => { calls++; return page({ summary: raw }); } });
  try {
    panel.select(capsule, "saved-1"); panel.setVisible(true, true); await flush();
    const summary = panel.element.children.find((child) => child.className === "saved-activity-summary");
    const details = summary.children.find((child) => child.tag === "details");
    assert.equal(details.open, false);
    assert.equal(details.children[0].textContent, "Summary details");
    assert.equal(details.children[1].textContent, raw);
    assert.deepEqual(summary.children.filter((child) => child.tag !== "details").map((child) => child.textContent), lines);
    assert.equal(calls, 1);
  } finally { panel.dispose(); }
});
const flush = () => new Promise((resolve) => setImmediate(resolve));
function page(overrides = {}) {
  return { schema_version: 1, capsule_id: "rocko", session_id: "rocko-session", request_id: "saved-1",
    status: "completed", summary: "Saved summary", entries: [], after_sequence: 0,
    next_sequence: 16, stream_sequence: 19, has_more: true, ...overrides };
}
function entry(overrides = {}) {
  return { sequence: 17, event_type: "mediated_tool.failed", occurred_at_ns: 1e9,
    event_hash: "a".repeat(64), kind: "tool", status: "failed", label: "Tool failed: fixture",
    detail: "failure detail", ...overrides };
}
test("saved activity rejects wrong owners, sessions, requests, cursors and false outcomes", () => {
  assert.equal(validateSavedActivity(page(), capsule, "saved-1", 0).next_sequence, 16);
  for (const changes of [{ capsule_id: "sibling" }, { session_id: "old" }, { request_id: "other" },
    { next_sequence: 0 }, { next_sequence: 17 }, { has_more: false }, { has_more: "true" },
    { summary: "😀".repeat(1537) }, { extra: "unknown" }, { after_sequence: -1 }]) {
    assert.throws(() => validateSavedActivity(page(changes), capsule, "saved-1", 0));
  }
  const last = page({ after_sequence: 16, next_sequence: 19, has_more: false, entries: [entry()] });
  assert.equal(validateSavedActivity(last, capsule, "saved-1", 16).entries[0].status, "failed");
  for (const changes of [{ status: "completed" }, { sequence: 16 }, { sequence: 20 },
    { detail: "😀".repeat(1537) }, { event_hash: "broken" }, { event_type: "unrecognized" }, { kind: "model" }]) {
    assert.throws(() => validateSavedActivity({ ...last, entries: [entry(changes)] }, capsule, "saved-1", 16));
  }
});

test("transcript metadata restores selectable history without inventing progress or losing live rows", () => {
  const live = { requestId: "live", entries: [{ activity_id: "actual" }] };
  const saved = { requestId: "saved-1", status: "failed", submittedAtNs: 1e9, lastSequence: 12 };
  const history = activityHistory({ turns: [saved, { ...saved, requestId: "live" }], activityTurns: [live] });
  assert.equal(history.length, 2);
  assert.equal(history[0].status, "failed");
  assert.equal(history[0].saved, true);
  assert.deepEqual(history[0].entries, []);
  assert.equal(history[1], live);
  assert.equal(activityHistory({ turns: [saved], activityTurns: [live] })[1], live);
});

class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.dataset = {}; this.attributes = {}; this._text = ""; this.open = false; }
  set textContent(value) { this._text = value; this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(key, callback) { this.listeners[key] = callback; }
}
function find(root, label) {
  if (root.tag === "button" && root.textContent === label) return root;
  for (const child of root.children) { const found = find(child, label); if (found) return found; }
}
function documentFixture(t) {
  const old = globalThis.document;
  globalThis.document = { createElement: (tag) => new Node(tag) };
  t.after(() => { globalThis.document = old; });
}
test("saved panel reads only on opening, pages explicitly and retains only the current page", async (t) => {
  documentFixture(t);
  const calls = [];
  const panel = createSavedActivityPanel({ invoke: async (path, options) => {
    calls.push({ path, options });
    return calls.length === 1 ? page() : page({ after_sequence: 16, next_sequence: 19, has_more: false, entries: [entry()] });
  } });
  panel.select(capsule, "saved-1");
  panel.setVisible(false);
  assert.equal(calls.length, 0);
  panel.setVisible(true, true); await flush();
  panel.element.listeners.toggle(); await flush();
  assert.equal(calls.length, 1, "toggle must not duplicate opening read");
  assert.equal(calls[0].options.method, "GET");
  assert.match(calls[0].path, /action=saved_chat_activity/);
  find(panel.element, "Next records").listeners.click(); await flush();
  assert.equal(calls.length, 2);
  assert.match(calls[1].path, /after_sequence=16/);
  assert.match(panel.element.textContent, /Tool failed: fixture/);
  assert.equal(find(panel.element, "Next records").hidden, true);
  panel.setVisible(false); panel.setVisible(true); await flush();
  assert.equal(calls.length, 2, "no polling or automatic history scan");
  panel.dispose();
});

for (const change of ["turn", "close", "dispose"]) {
  test(`saved panel cancels ${change} and ignores even a noncooperative late response`, async (t) => {
    documentFixture(t);
    let finish, signal;
    const panel = createSavedActivityPanel({ invoke: (_path, options) => {
      signal = options.signal; return new Promise((resolve) => { finish = resolve; });
    } });
    panel.select(capsule, "saved-1"); panel.setVisible(true, true);
    if (change === "turn") panel.select({ ...capsule, sessionId: "new-session" }, "saved-1");
    if (change === "close") panel.setVisible(false);
    if (change === "dispose") panel.dispose();
    assert.equal(signal.aborted, true);
    finish(page({ summary: "STALE SENTINEL" })); await flush();
    assert.ok(!panel.element.textContent.includes("STALE SENTINEL"));
    panel.dispose();
  });
}

test("invalid response clears prior page and permits explicit retry", async (t) => {
  documentFixture(t);
  let calls = 0;
  const panel = createSavedActivityPanel({ invoke: async () => ++calls === 1 ? page() : page({ capsule_id: "sibling" }) });
  panel.select(capsule, "saved-1"); panel.setVisible(true, true); await flush();
  assert.match(panel.element.textContent, /Saved summary/);
  find(panel.element, "Reload saved records").listeners.click(); await flush();
  assert.match(panel.element.textContent, /could not be verified/);
  assert.ok(!panel.element.textContent.includes("Saved summary"));
  assert.equal(find(panel.element, "Reload saved records").disabled, false);
  panel.setVisible(true); panel.setVisible(true); await flush();
  assert.equal(calls, 2, "a failed historical read must not become a background retry loop");
  panel.dispose();
});

test("issues filter also applies to saved rows without extra reads", async (t) => {
  documentFixture(t);
  let calls = 0;
  const panel = createSavedActivityPanel({ invoke: async () => {
    calls++;
    return page({ next_sequence: 2, stream_sequence: 2, has_more: false, entries: [
      entry({ sequence: 1, status: "completed", event_type: "mediated_tool.succeeded" }), entry({ sequence: 2 })] });
  } });
  panel.select(capsule, "saved-1"); panel.setVisible(true, true); await flush();
  const list = panel.element.children.find((item) => item.tag === "ol");
  panel.setIssuesOnly(true);
  assert.equal(list.children[0].hidden, true);
  assert.equal(list.children[1].hidden, false);
  panel.setIssuesOnly(false);
  assert.equal(list.children[0].hidden, false);
  assert.equal(calls, 1);
  panel.dispose();
});

test("inherited workflow deadlines do not claim user cancellation", () => {
  const lines = savedSummaryLines(JSON.stringify({ status: "failed", metrics_scope: "final_model_response",
    failure: { error_code: "workflow_timeout" } }), "failed");
  assert.match(lines.join(" "), /reached its time limit/);
  assert.doesNotMatch(lines.join(" "), /cancel|will retry/i);
});

test("saved panel uses the real first-party client route and bounded service envelope", async (t) => {
  documentFixture(t);
  const calls = [];
  const response = (value) => {
    const body = JSON.stringify(value);
    return new Response(body, { status: 200, headers: { "Content-Type": "application/json",
      "Content-Length": String(new TextEncoder().encode(body).length) } });
  };
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path) => {
    calls.push(path);
    if (path === "/api/ui/session") return response({ schema_version: 1,
      session_id: `ui-${"a".repeat(32)}`, csrf_token: "b".repeat(43), api_prefix: "/api/ui/v1",
      expires_at_ms: 9_000_000_000_000, idle_timeout_seconds: 900 });
    assert.equal(path, "/api/ui/v1/orchestrators?action=saved_chat_activity&capsule_id=rocko&request_id=saved-1&after_sequence=0");
    return response({ schema_version: 1, ok: true, status: 200, capability_id: "orchestrators.read", result: page() });
  } });
  const panel = createSavedActivityPanel(client);
  try {
    panel.select(capsule, "saved-1"); panel.setVisible(true, true); await flush();
    assert.equal(calls.length, 2);
    assert.match(panel.element.textContent, /Saved summary/);
    assert.ok(!panel.element.textContent.includes("could not be verified"));
  } finally { panel.dispose(); client.dispose(); }
});

test("resource refusal explains capacity without claiming a model ran or promising replay", () => {
  const raw = JSON.stringify({ status: "failed", metrics_scope: "final_model_response", result: null,
    failure: { error_code: "resource_not_admitted", error_type: "ModelProviderError" } });
  assert.equal(requestFailureTitle("resource_not_admitted"), "Model capacity unavailable");
  const lines = savedSummaryLines(raw, "failed").join(" ");
  assert.match(lines, /This model step did not start/);
  assert.match(lines, /review saved activity before retrying/);
  assert.ok(!lines.includes("ModelProviderError"));
});


test("saved provider HTTP size limit stays actionable without inventing account failure", () => {
  assert.equal(requestFailureTitle("upstream_status", 413), "Provider request limit");
  assert.match(requestFailureExplanation("upstream_status", 413), /HTTP 413/);
  assert.match(requestFailureExplanation("upstream_status", 413), /smaller than.*context/);
  assert.doesNotMatch(requestFailureExplanation("upstream_status", 413), /credits|sign-in/);
  const raw = JSON.stringify({status: "failed", metrics_scope: "final_model_response", result: null,
    failure: {error_code: "upstream_status", error_type: "ModelProviderError", status_code: 413}});
  assert.match(savedSummaryLines(raw, "failed")[1], /HTTP 413/);
  for (const bad of [true, "413", null, 99, 600]) {
    assert.equal(requestFailureTitle("upstream_status", bad), "Connection rejected");
    assert.doesNotMatch(requestFailureExplanation("upstream_status", bad), /HTTP/);
  }
});


test("saved HTTP 429 distinguishes account limits and busy provider capacity", () => {
  assert.equal(requestFailureTitle("upstream_status", 429), "Provider rate limit");
  assert.match(requestFailureExplanation("upstream_status", 429), /HTTP 429/);
  assert.match(requestFailureExplanation("upstream_status", 429), /busy provider capacity/);
  assert.doesNotMatch(requestFailureExplanation("upstream_status", 429), /credits|sign-in/);
});

test("held approval cards pause wait copy without claiming background work", () => {
  const expected = { busy: false, label: "Approval needed — review the request to continue." };
  assert.deepEqual(conversationWaitState({
    phase: "streaming",
    heldCard: "r-1",
    activeTurn: { requestId: "r-1" },
    activityTurns: [{ requestId: "r-1", current: { kind: "tool", status: "waiting", label: "application.models.fleet.effects" } }]
  }), expected);
  assert.deepEqual(conversationWaitState({ phase: "working", heldCard: "r-1" }), expected);
  assert.equal(conversationWaitState({ phase: "stopping", heldCard: "r-1" }).busy, true);

  const remoteTurn = { requestId: "r-1", status: "unresolved", submittedAtNs: 1e6, lastSequence: 2 };
  const history = activityHistory({
    phase: "working",
    turns: [remoteTurn],
    activityTurns: [],
    remoteRequests: [{ request_id: "r-1", status: "working", card: "held" }]
  });
  assert.equal(history[0].current.label, "Approval needed");
});
