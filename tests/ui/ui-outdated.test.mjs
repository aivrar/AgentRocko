import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import { FirstPartyApplicationClient, UI_OUTDATED_SEND_ERROR } from "../../src/agent_rocko/ui/application-client.js";
import { ConversationClient } from "../../src/agent_rocko/ui/conversation-client.js";

const encoder = new TextEncoder();
const REV_A = "a".repeat(64);
const REV_B = "b".repeat(64);

function json(value, revision) {
  const body = JSON.stringify(value);
  const headers = { "Content-Type": "application/json", "Content-Length": String(encoder.encode(body).byteLength) };
  if (revision !== undefined) headers["X-Agent-Rocko-UI-Revision"] = revision;
  return new Response(body, { status: 200, headers });
}

function session(revision) {
  return json({
    schema_version: 1, session_id: `ui-${"a".repeat(32)}`, csrf_token: "b".repeat(43), api_prefix: "/api/ui/v1",
    expires_at_ms: 9_000_000_000_000, idle_timeout_seconds: 900
  }, revision);
}

test("a different UI revision from the server marks the page outdated once and notifies listeners", async () => {
  let revision = REV_A;
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path) =>
    path === "/api/ui/session" ? session(revision) : json({ ok: true, result: { value: 1 } }, revision) });
  const seen = [];
  const early = client.onUiOutdated(() => seen.push("early"));
  const removed = client.onUiOutdated(() => seen.push("removed"));
  const late = client.onUiOutdated(() => seen.push("late"));
  removed();
  try {
    await client.invoke("/state");
    assert.equal(client.uiOutdated, false);
    revision = "not-a-revision";
    await client.invoke("/state");
    revision = undefined;
    await client.invoke("/state");
    assert.equal(client.isUiOutdated(), false, "missing or malformed revisions are ignored");
    revision = REV_B;
    await client.invoke("/state");
    assert.equal(client.uiOutdated, true);
    assert.equal(client.isUiOutdated(), true);
    assert.deepEqual(seen, ["early", "late"]);
    revision = REV_A;
    await client.invoke("/state");
    assert.equal(client.uiOutdated, true, "an outdated page stays outdated until it reloads");
    assert.deepEqual(seen, ["early", "late"]);
    const after = [];
    const unsubscribe = client.onUiOutdated(() => after.push("now"));
    assert.deepEqual(after, ["now"], "a listener added after the change is called at once");
    assert.equal(typeof unsubscribe, "function");
  } finally {
    early(); late();
    client.dispose();
  }
});

test("a renewed session from a restarted server reveals the new revision", async () => {
  let revision = REV_A;
  let expired = false;
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path) => {
    if (path === "/api/ui/session") return session(revision);
    if (expired) {
      expired = false;
      const body = JSON.stringify({ ok: false, error: { code: "ui.session_expired", message: "expired" } });
      return new Response(body, { status: 401, headers: { "Content-Type": "application/json",
        "Content-Length": String(encoder.encode(body).byteLength), "X-Agent-Rocko-UI-Revision": revision } });
    }
    return json({ ok: true, result: { value: 1 } }, revision);
  } });
  try {
    await client.invoke("/state");
    revision = REV_B;
    expired = true;
    await client.invoke("/state").catch(() => {});
    assert.equal(client.uiOutdated, true);
  } finally { client.dispose(); }
});

test("the HTML revision blocks chat transport when the very first session comes from a newer server", async t => {
  const oldDocument = Object.getOwnPropertyDescriptor(globalThis, "document");
  Object.defineProperty(globalThis, "document", { configurable: true, value: {
    querySelector(selector) {
      assert.equal(selector, 'meta[name="agent-rocko-ui-revision"]');
      return {content: REV_A};
    }
  }});
  t.after(() => {
    if (oldDocument) Object.defineProperty(globalThis, "document", oldDocument);
    else delete globalThis.document;
  });
  const requests = [];
  const client = new FirstPartyApplicationClient({fetchImpl: async path => {
    requests.push(path);
    assert.equal(path, "/api/ui/session");
    return session(REV_B);
  }});
  t.after(() => client.dispose());
  assert.equal(client.isUiOutdated(), false);
  await assert.rejects(client.stream("/orchestrators/chat", {method: "POST", body: {action: "send"}}),
    {code: "ui.outdated"});
  await assert.rejects(client.invoke("/orchestrators/chat", {method: "POST", body: {action: "resume_notification"}}),
    {code: "ui.outdated"});
  assert.equal(client.isUiOutdated(), true);
  assert.deepEqual(requests, ["/api/ui/session"]);
});

const CR = String.fromCharCode(13);
const appSource = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8").replaceAll(CR, "");
const constant = (name) => {
  const match = appSource.match(new RegExp(`const ${name} = ("[^"]+");`));
  assert.ok(match, `${name} must be defined`);
  return JSON.parse(match[1]);
};
const slice = (startText, endText) => {
  const start = appSource.indexOf(startText);
  const end = appSource.indexOf(endText, start);
  assert.ok(start >= 0 && end > start, `missing ${startText}`);
  return appSource.slice(start, end + endText.length);
};

class FakeNode {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.listeners = {}; this.textContent = ""; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  addEventListener(name, handler) { this.listeners[name] = handler; }
}

test("the outdated notice is an alert with the update message and a Reload now button", () => {
  assert.match(appSource, /applicationClient\.onUiOutdated\(showUiOutdatedNotice\)/);
  const body = new FakeNode("body");
  let reloads = 0;
  const document = {
    body,
    createElement: (tag) => new FakeNode(tag)
  };
  const context = vm.createContext({ document, window: { location: { reload: () => { reloads += 1; } } },
    UI_OUTDATED_NOTICE: constant("UI_OUTDATED_NOTICE") });
  vm.runInContext("let uiOutdatedNotice = null;\n" + slice("function showUiOutdatedNotice() {", "\n}\n") +
    "\nthis.show = showUiOutdatedNotice;", context);
  context.show();
  context.show();
  assert.equal(body.children.length, 1, "shown once");
  const [notice] = body.children;
  assert.equal(notice.attributes.role, "alert");
  assert.equal(notice.children[0].textContent,
    "Agent Rocko was updated. Reload this page to use the latest interface and protections.");
  const reload = notice.children[1];
  assert.equal(reload.tagName, "BUTTON");
  assert.equal(reload.textContent, "Reload now");
  reload.listeners.click();
  assert.equal(reloads, 1);
});

function sendHarness({ outdated = false } = {}) {
  const sends = [], errors = [];
  const context = vm.createContext({
    TextEncoder, UI_OUTDATED_SEND_ERROR,
    CONVERSATION_CLIENT_LIMITS: { maxPromptBytes: 49_152 },
    applicationClient: { isUiOutdated: () => outdated },
    tokenVault: { isOpen: () => false, intercept: () => false },
    latest: { sendAllowed: true, firstChatAvailable: true },
    disposed: false, suspended: false, starterPending: false,
    elements: { connectionNotice: { hidden: true } },
    previewOrigins: { reportValidity: () => true },
    error: { dataset: {} }, clearError() {}, showError: (message) => errors.push(message),
    allowBuild: { checked: false }, buildLimit: { value: "1" }, saveBuildOptions() {}, updateComposer() {},
    input: { value: "draft", focus() {} }, handle: {}, isMounted: () => true, reportBrowserError() {},
    sendStarterPrompt() {},
    conversationClient: {
      send: (...args) => { sends.push(args); return Promise.resolve(); },
      setDraft() {}
    }
  });
  vm.runInContext(slice("  function sendPrompt(prompt, fromStarter = false", "\n  }\n") + "\nthis.sendPrompt = sendPrompt;", context);
  return { context, sends, errors };
}

test("an outdated page refuses to send and asks for a reload first", () => {
  const { context, sends, errors } = sendHarness({ outdated: true });
  context.sendPrompt("Please push my branch");
  assert.deepEqual(sends, []);
  assert.deepEqual(errors, ["Agent Rocko was updated in the background. Reload this page first, then send your message."]);
  assert.equal(context.error.dataset.local, "true");
  assert.equal(context.input.value, "draft", "the draft is kept for after the reload");
});

test("Chat forwards reviewed digests to the conversation client only after Send anyway", () => {
  const { context, sends } = sendHarness();
  context.sendPrompt("Ordinary message");
  context.sendPrompt("Vaulted message", false, false, { recoveryDraft: "x", afterIntake: [], reviewedSecretSha256: [] });
  context.sendPrompt("Confirmed message", false, false, { recoveryDraft: "x", afterIntake: [], reviewedSecretSha256: [REV_A] });
  assert.equal(sends.length, 3);
  assert.equal(sends[0].length, 3);
  assert.equal(sends[1].length, 3);
  assert.deepEqual(sends[2].slice(2).map((value) => JSON.stringify(value)),
    [JSON.stringify([]), JSON.stringify({ reviewedSecretSha256: [REV_A] })]);
  assert.match(appSource, /onSendSanitized: \(prompt, recoveryDraft, afterIntake, \{reviewedSecretSha256\} = \{\}\) =>/);
});

test("the mounted composer immediately disables the draft and Send when the revision changes", t => {
  const client = new FirstPartyApplicationClient({fetchImpl: async () => { throw new Error("unexpected network"); }});
  t.after(() => client.dispose());
  const input = { value: "Keep this draft" };
  const send = {};
  const context = vm.createContext({
    applicationClient: client, disposed: false, suspended: false, starterPending: false, permissionSavePending: false,
    promptBytes: () => 15, input, send, previewOrigins: {checkValidity: () => true},
    latest: {retained: true, sendAllowed: true}, capsule: {capsuleId: "rocko"},
    elements: {connectionNotice: {hidden: true}}, CONVERSATION_CLIENT_LIMITS: {maxPromptBytes: 49152},
    executionMode: {}, automaticLimit: {}, allowResearch: {}, researchLabel: {}, previewLabel: {},
    setupChatBridge: {peek: () => null}, addSetup: {}, byteCount: {classList: {toggle() {}}},
    document: {}, help: {}, allowBuild: {}, buildLimit: {}, reviewIds: {},
    tokenVault: {isOpen: () => false, render() {}}, starterRow: {update() {}},
    chatStartersFromSettings: () => [], uiState: {}
  });
  const composer = slice("  const composerCanSend =", "\n  };");
  const subscribe = slice("  const unsubscribeUiOutdated =", ";");
  vm.runInContext(`${composer}\nupdateComposer();\n${subscribe}`, context);
  assert.equal(input.disabled, false);
  assert.equal(send.disabled, false);
  client._observeUiRevision(REV_A);
  client._observeUiRevision(REV_B);
  assert.equal(input.disabled, true);
  assert.equal(send.disabled, true);
  assert.equal(input.value, "Keep this draft");
});

const REQUEST = "saved-request";
const INVOCATION = "saved-approval";
const SUGGESTION = "a".repeat(40);
const pause = {pause_id: INVOCATION, reason: "exact_tool_approval_required"};
const savedTurn = {
  request_id: REQUEST, first_sequence: 1, last_sequence: 3, submitted_at_ns: 1,
  user: {sequence: 1, occurred_at_ns: 1, content: "Continue the saved request"},
  assistant: null, result: null, failure: null
};

async function openConversation(t, {outdated = false, turn = null, respond = null} = {}) {
  const actions = [];
  const client = new ConversationClient({
    applicationClient: {
      isUiOutdated: () => outdated,
      async invoke(_path, {body} = {}) {
        if (body?.action) {
          actions.push(body.action);
          return respond(body.action, () => { outdated = true; });
        }
        return {schema_version: 1, capsule_id: "rocko", session_id: "session-rocko",
          stream_sequence: turn?.last_sequence ?? 0, stream_head_sha256: turn ? REV_A : null,
          turns: turn ? [turn] : [], has_older: false, older_before_sequence: null,
          has_newer: false, newer_after_sequence: null};
      },
      async stream(_path, {body}) {
        actions.push(body.action);
        throw new Error("unexpected chat dispatch");
      }
    },
    orchestratorClient: {resolveCapsule: async () => ({capsuleId: "rocko", sessionId: "session-rocko",
      capsuleKind: "master_orchestrator", status: "active", revision: 1, name: "Rocko", projectIds: []})},
    requestIdFactory: () => "new-request"
  });
  t.after(() => client.disposeAll());
  return {client, actions, handle: await client.open("rocko")};
}

test("an outdated conversation blocks follow-up and approval entry points", async t => {
  const followUp = await openConversation(t, {outdated: true, turn: {
    ...savedTurn, status: "completed", pause: null,
    assistant: {sequence: 3, occurred_at_ns: 3, content: "Saved"},
    result: {observed_model: "fixture", finish_reason: "stop", usage: {prompt_tokens: 2, completion_tokens: 3,
      total_tokens: 5}, latency_ms: 1, time_to_first_token_ms: 1, response_sha256: REV_A},
    follow_ups: [{suggestion_id: `fu-${SUGGESTION}`, reason: "Next step", summary: "Start follow-up", state: "open",
      mode: null, press_request_id: `follow-up-${SUGGESTION}-1`, press_prompt: "Start it"}]
  }});
  await assert.rejects(followUp.client.startFollowUp(followUp.handle, `fu-${SUGGESTION}`), {code: "ui.outdated"});
  assert.deepEqual(followUp.actions, []);

  const approved = await openConversation(t, {outdated: true, turn: {...savedTurn, status: "waiting_approval", pause}});
  await assert.rejects(approved.client.resumeApproved(approved.handle, {requestId: REQUEST, invocationId: INVOCATION}),
    {code: "ui.outdated"});
  assert.deepEqual(approved.actions, []);
});

test("a revision change during the approval status read blocks continuation", async t => {
  const {client, handle, actions} = await openConversation(t, {
    turn: {...savedTurn, status: "waiting_approval", pause},
    respond(action, markOutdated) {
      assert.equal(action, "status");
      markOutdated();
      return {state: "approved", receipt: null, pending: null};
    }
  });
  await assert.rejects(client.resumeApproved(handle, {requestId: REQUEST, invocationId: INVOCATION}), {code: "ui.outdated"});
  assert.equal(client.state(handle).phase, "waiting_approval");
  assert.deepEqual(actions, ["status"]);
});

test("a revision change during endpoint key intake blocks the pending chat dispatch", async t => {
  const {client, handle, actions} = await openConversation(t, {
    respond(action, markOutdated) {
      assert.equal(action, "endpoints.chat_keys");
      markOutdated();
      return {schema_version: 1, secret_included: false, prompt: "Saved key",
        credentials: [{credential_ref: "groq:chat"}]};
    }
  });
  await assert.rejects(client.send(handle, "GROQ_API_KEY=Zq9Wx8Ec7Rv6Tb5Yn4Um"), {code: "ui.outdated"});
  assert.deepEqual(actions, ["endpoints.chat_keys"]);
});
