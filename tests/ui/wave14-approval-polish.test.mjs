import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { ConversationClient, approvalSubject, waitingApprovalLine } from "../../src/agent_rocko/ui/conversation-client.js";
import { GovernanceClient } from "../../src/agent_rocko/ui/governance-client.js";
import { createConversationRoutingPreflight } from "../../src/agent_rocko/ui/conversation-routing-preflight.js";
import { STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords } from "../../src/agent_rocko/ui/storage-panel.js";
import { accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest } from "../../src/agent_rocko/ui/connector-accounts.js";
import { chatStartersFromSettings, createChatStarterRow } from "../../src/agent_rocko/ui/chat-starters.js";
import { conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts } from "../../src/agent_rocko/ui/saved-chat-activity.js";

// Wave 14: approval cards say what Send does, count down to their own answer window, never flicker back after an
// answer, offer Review from every waiting turn, announce each card once without stealing focus, and a card waiting in
// another chat is shown in the topbar.
const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
const css = readFileSync(new URL("../../src/agent_rocko/ui/app.css", import.meta.url), "utf8");
const flush = () => new Promise((resolve) => setImmediate(resolve));
const settle = async () => { for (let i = 0; i < 6; i += 1) await flush(); };
const SHA = "b".repeat(64);
const MINUTE = 60_000;

function declaration(name) {
  const match = new RegExp(`^function ${name}\\(`, "m").exec(source);
  assert.ok(match, `missing shell function ${name}`);
  const end = source.indexOf("\n}", match.index);
  return source.slice(match.index, end + 2);
}

// A fake DOM that keeps every listener and tracks focus (as in wave13-approval-and-ux.test.mjs).
function fakeDom() {
  const doc = { hidden: false, activeElement: null, addEventListener() {}, removeEventListener() {} };
  class Element {
    constructor(tagName, className = "", textContent = "") {
      Object.assign(this, {
        tagName, className, textContent, children: [], dataset: {}, attributes: {}, handlers: {},
        hidden: false, disabled: false, checked: false, open: false, value: "",
        scrollHeight: 0, scrollTop: 0, clientHeight: 0
      });
      this.classList = {
        add: (name) => this.classList.toggle(name, true),
        contains: (name) => this.className.split(/\s+/).includes(name),
        toggle: (name, force) => {
          const parts = new Set(this.className.split(/\s+/).filter(Boolean));
          if (force === undefined ? !parts.has(name) : force) parts.add(name); else parts.delete(name);
          this.className = Array.from(parts).join(" ");
        }
      };
    }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    setAttribute(key, value) { this.attributes[key] = value; }
    addEventListener(name, listener) { (this.handlers[name] ??= []).push(listener); }
    removeEventListener() {}
    querySelector(selector) {
      const match = (child) => child.className.split(" ").includes(selector.slice(1));
      return this.children.find(match) || this.children.map((child) => child.querySelector(selector)).find(Boolean);
    }
    focus() { doc.activeElement = this; }
    showModal() { this.open = true; }
    close() { this.open = false; }
    checkValidity() { return true; }
    reportValidity() { return true; }
    setCustomValidity() {}
    fire(name, event = {}) { for (const fn of this.handlers[name] ?? []) fn(event); }
    click() {
      assert.equal(this.disabled, false, "a disabled control cannot be clicked");
      this.fire("click");
    }
  }
  doc.createTextNode = (text) => new Element("#text", "", text);
  return { doc, Element };
}

const INVOCATION = Object.freeze({ invocationId: "inv-1", operationId: "op-1", roleId: "primary",
  toolId: "application.models.fleet.effects", toolVersion: "1.0.0", selectedSkillIds: [], arguments: { action: "check" } });

function pausedTurn(requestId, pauseId) {
  return { requestId, status: "waiting_approval", submittedAtNs: 1, lastSequence: 2, user: { content: "Run check" },
    assistant: null, result: null, failure: null,
    pause: { pauseId, reason: "approval_required", toolId: "application.models.fleet.effects" } };
}

function pausedState(overrides = {}) {
  return {
    capsule: { capsuleId: "owner", sessionId: "session-owner", name: "Rocko" },
    phase: "waiting_approval", heldCard: null, retained: true, sendAllowed: true, stopAllowed: true,
    composerDraft: "", isolatedBuildDraft: null, reviewCandidateDraft: "", qualifySavedCandidateDraft: false,
    error: null, activeTurn: null, turns: [pausedTurn("r-1", "pause-1")], remoteRequests: [],
    messageCount: 2, hasOlder: false, canLoadOlder: false, chatSetupMessage: null,
    ...overrides
  };
}

function heldState(overrides = {}) {
  return pausedState({
    phase: "working", heldCard: "r-1", sendAllowed: false,
    turns: [{ requestId: "r-1", status: "accepted", submittedAtNs: 1, lastSequence: 1, user: { content: "Run check" },
      assistant: null, result: null, pause: null, failure: null }],
    remoteRequests: [{ request_id: "r-1", status: "working", card: "held" }],
    ...overrides
  });
}

// Mounts the real conversation handlers with a controllable clock, settings read and review.
function mountConversation(t, initial, { review = null, answerMinutes = undefined, clock = { now: 1_000_000 } } = {}) {
  const { doc, Element } = fakeDom();
  const target = new Element("div");
  const calls = [];
  const timers = new Set();
  let subscriber;
  let state = initial;
  const reviewed = () => ({ requestId: "r-1", invocation: INVOCATION, invocationSha256: SHA,
    definitionSha256: "d".repeat(64), catalogSha256: "e".repeat(64), ...review });
  const client = {
    state: () => state,
    refresh: async () => state,
    pendingApproval: async () => { calls.push("pendingApproval"); return reviewed(); },
    heldApproval: async () => { calls.push("heldApproval"); return { ...reviewed(), held: true }; },
    setDraft: (_h, text) => calls.push(["setDraft", text]),
    subscribe: (_h, listener) => { subscriber = listener; listener(state); return () => {}; },
    watchActivity: () => () => {}
  };
  const invoke = async (path, options) => {
    if (path.includes("model_selection")) return null;
    if (path === "/models/fleet" && options?.body?.action === "endpoints.status") {
      calls.push("settings");
      return { harness: { saved: { revision: 1, settings: answerMinutes === undefined ? {}
        : { chat_approval_answer_minutes: answerMinutes } } } };
    }
    return { session_id: "session-owner", status: "current", rebind_required: false, snapshot_only: true };
  };
  const mount = vm.runInNewContext(
    ["sameConversationTurns", "conversationInspector", "conversationMessage", "conversationTurn",
      "conversationPhaseLabel", "conversationPhaseTone", "mountConversationHandle"].map(declaration).join("\n")
      + "\nmountConversationHandle",
    {
      conversationClient: client,
      element: (tag, cls, text) => new Element(tag, cls, text),
      createConversationRoutingPreflight, URLSearchParams, AbortController,
      restartCutTurn: () => false, waitingApprovalLine, approvalSubject,
      STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords,
      accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest,
      applicationClient: { isUiOutdated: () => false, onUiOutdated: () => () => {}, invoke },
      createModelSwitchDialog: ({ onSelected }) => ({ open: onSelected, dispose() {} }),
      browserCommandId: () => "model-selection",
      navigate: () => {},
      document: doc,
      CONVERSATION_CLIENT_LIMITS: { maxPromptBytes: 32768, maxMessages: 200 },
      chatStartersFromSettings, createChatStarterRow,
      uiState: {},
      setupChatBridge: { take: () => null, peek: () => null },
      createWorkspaceTaskPermissions: () => ({ element: new Element("section"), update() {} }),
      createExecutionGrantPanel: () => ({ element: new Element("section"), banner: new Element("p"), checkUnlocked() {} }),
      createChatTokenVault: () => ({ element: new Element("section"), intercept: () => false, isOpen: () => false,
        openManual() {}, close() {}, dispose() {}, render() {}, draftChanged() {} }),
      conversationActivity: () => ({ panel: new Element("section"), render() {}, dispose() {} }),
      conversationTeamLabel: () => "",
      humanizeToken: (value) => value,
      conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts,
      decorateAvatar() {}, renderChatMarkdown() {}, renderChatArtifactActions() {},
      formatNanosecondTime: () => "",
      elements: { connectionNotice: { hidden: true } },
      requestAnimationFrame: (callback) => callback(),
      TextEncoder, Error,
      Date: class extends Date { static now() { return clock.now; } },
      setInterval: (callback) => { timers.add(callback); return callback; },
      clearInterval: (callback) => { timers.delete(callback); },
      reportBrowserError: () => {}
    }
  );
  const cleanup = mount(Object.freeze({ capsuleId: "owner" }), target, () => true, null);
  t.after(cleanup);
  const all = () => {
    const out = [];
    const visit = (node) => { out.push(node); node.children.forEach(visit); };
    visit(target);
    return out;
  };
  const find = (predicate) => all().find(predicate);
  const byKey = (key) => find((n) => n.dataset.focusKey === key);
  const allByKey = (key) => all().filter((n) => n.dataset.focusKey === key);
  const publish = (next) => { state = next; subscriber(state); };
  const tick = () => { for (const fn of [...timers]) fn(); };
  return { client, doc, Element, find, byKey, allByKey, calls, publish, timers, tick, clock };
}

const copyOf = (h) => h.find((n) => n.className === "conversation-approval-copy").textContent;

test("a pending permission save blocks Send and Queue until the confirmed level is applied", async (t) => {
  const idle = pausedState({ phase: "ready", turns: [], composerDraft: "hello", executionPolicyDraft: { mode: "full_auto" } });
  const h = mountConversation(t, idle);
  const mode = h.byKey("conversation.execution-mode");
  const send = h.byKey("conversation.send");
  let confirm, applied;
  h.client.savePermissionLevel = () => new Promise(resolve => { confirm = resolve; });
  h.client.usePermissionLevel = (_handle, level) => { applied = level; assert.ok(send.disabled); };
  mode.value = "read_only";
  mode.fire("change");
  const submit = () => h.find(n => n.className === "conversation-composer").fire("submit", { preventDefault() {} });
  assert.ok(send.disabled);
  submit();
  h.publish({ ...idle, sendAllowed: false, queueAllowed: true });
  assert.ok(send.disabled);
  submit();
  confirm();
  await flush();
  assert.equal(applied, "read_only");
  assert.equal(send.disabled, false);
  assert.equal(send.textContent, "Queue");
});

test("held message controls protect another draft and allow recovery or discard", (t) => {
  for (const action of ["recover", "discard"]) {
    const idle = pausedState({ phase: "ready", turns: [], composerDraft: "C" });
    const h = mountConversation(t, { ...idle, sendAllowed: false, followUp: { state: "held", slotId: "b", prompt: "B" } });
    const input = h.byKey("conversation.prompt");
    const recover = h.find(n => n.textContent === "Recover held message");
    const discard = h.find(n => n.textContent === "Discard held message");
    assert.ok(!recover.hidden && !discard.hidden);
    recover.click();
    assert.equal(input.value, "C");
    h.client.followUpAction = (_handle, id, choice) => {
      assert.deepEqual([id, choice], ["b", action]);
      h.publish(idle);
      return "B";
    };
    if (action === "recover") { input.value = ""; input.fire("input"); recover.click(); }
    else discard.click();
    assert.equal(input.value, action === "recover" ? "B" : "C");
    assert.equal(h.byKey("conversation.send").disabled, false);
  }
});

// --- P1-1 / P2-1 --------------------------------------------------------------------------------------------------

test("P1-1/P2-1: the line by Send says what Send does while a card waits", () => {
  const start = source.indexOf("  const composerCanSend = () =>");
  const end = source.indexOf("\n  };", start);
  const line = (latest) => {
    const controls = Object.fromEntries(["input", "help", "allowBuild", "buildLimit", "reviewIds", "send", "addSetup",
      "executionMode", "automaticLimit", "allowResearch", "researchLabel", "previewLabel", "previewOrigins"].map((name) => [name, {}]));
    controls.previewOrigins.checkValidity = () => true;
    const context = vm.createContext({ ...controls, promptBytes: () => 0, document: { activeElement: null },
      starterRow: { update() {} }, chatStartersFromSettings: () => [], uiState: {},
      latest: { retained: true, executionPolicyDraft: null, ...latest },
      CONVERSATION_CLIENT_LIMITS: { maxPromptBytes: 49152 }, setupChatBridge: { peek: () => null },
      capsule: { capsuleId: "rocko", name: "Rocko" }, elements: { connectionNotice: { hidden: true } },
      byteCount: { classList: { toggle() {} } }, applicationClient: { isUiOutdated: () => false },
      disposed: false, suspended: false, starterPending: false, permissionSavePending: false, tokenVault: { isOpen: () => false, render() {} } });
    vm.runInContext(source.slice(start, end + 5) + "\nupdateComposer();", context);
    return controls.help.textContent;
  };
  const usual = "Enter to send · Shift+Enter for a new line";
  // P1-1: a paused card keeps Send, and Send declines it.
  assert.equal(line({ sendAllowed: true, stopAllowed: true, phase: "waiting_approval", heldCard: null }),
    "Sending a message declines the waiting approval request.");
  // P2-1: a held card blocks Send until it is answered.
  assert.equal(line({ sendAllowed: false, stopAllowed: true, phase: "working", heldCard: "r-1" }),
    "Answer the waiting approval request before sending.");
  // A setup message still wins, and the usual lines are unchanged.
  assert.equal(line({ sendAllowed: false, stopAllowed: true, phase: "waiting_approval", chatSetupMessage: "Set up a model first." }),
    "Set up a model first.");
  assert.equal(line({ sendAllowed: false, stopAllowed: true, phase: "working", heldCard: "r-1", chatSetupMessage: "Set up a model first." }),
    "Set up a model first.");
  assert.equal(line({ sendAllowed: false, stopAllowed: true, phase: "streaming", heldCard: null }),
    "Rocko is replying. You can send when it finishes, or press Stop.");
  assert.equal(line({ sendAllowed: true, stopAllowed: false, phase: "ready", heldCard: null }), usual);
});

test("P1-1/P2-1: the mounted composer line follows the card", (t) => {
  const h = mountConversation(t, pausedState());
  const help = h.find((n) => n.id === "conversation-composer-help");
  assert.equal(help.textContent, "Sending a message declines the waiting approval request.");
  h.publish(heldState());
  assert.equal(help.textContent, "Answer the waiting approval request before sending.");
  h.publish(pausedState({ phase: "ready", turns: [], heldCard: null, stopAllowed: false }));
  assert.equal(help.textContent, "Enter to send · Shift+Enter for a new line");
});

// --- P1-2 ---------------------------------------------------------------------------------------------------------

test("P1-2: a paused card counts down to its own answer window, not the turn's long budget", async (t) => {
  const clock = { now: 1_000_000 };
  const requestedAtNs = clock.now * 1_000_000;
  const h = mountConversation(t, pausedState(), {
    clock, review: { requestedAtNs, deadlineAtMs: clock.now + 120 * MINUTE }
  });
  assert.equal(copyOf(h), "Approval allows only this request. Unanswered, it is declined after 15 minutes.");
  h.byKey("conversation.approval.review").click();
  await settle();
  assert.deepEqual(h.calls.filter((c) => typeof c === "string").sort(), ["pendingApproval", "settings"]);
  assert.equal(copyOf(h), "This request has 900 seconds left for your answer. Approving allows only this exact request.");
  clock.now += 15 * MINUTE;
  h.tick();
  assert.equal(copyOf(h), "Nobody answered in time, so this request is declined. Nothing ran; the turn goes on without it.");
  assert.equal(h.byKey("conversation.approval.approve").disabled, true);
  assert.equal(h.timers.size, 0, "the countdown releases its timer");
});

test("P1-2: the configured answer minutes replace the hardcoded 15, and the turn's deadline still caps the window", async (t) => {
  const clock = { now: 5_000_000 };
  const requestedAtNs = clock.now * 1_000_000;
  const h = mountConversation(t, pausedState(), {
    clock, answerMinutes: 2, review: { requestedAtNs, deadlineAtMs: clock.now + 60 * MINUTE }
  });
  h.byKey("conversation.approval.review").click();
  await settle();
  assert.equal(copyOf(h), "This request has 120 seconds left for your answer. Approving allows only this exact request.");
  // The card closes; its next card shows the configured minutes, not "15".
  h.publish(pausedState({ phase: "ready", turns: [], stopAllowed: false }));
  assert.equal(copyOf(h), "Approval allows only this request. Unanswered, it is declined after 2 minutes.");
  assert.doesNotMatch(copyOf(h), /15 minutes/);

  // A turn ending before the answer window: the turn's deadline is the one shown.
  const short = mountConversation(t, pausedState(), {
    clock, answerMinutes: 30, review: { requestedAtNs, deadlineAtMs: clock.now + 90_000 }
  });
  short.byKey("conversation.approval.review").click();
  await settle();
  assert.equal(copyOf(short), "This turn has 90 seconds left. Approving allows only this exact request.");
});

test("P1-2: a held card's countdown keeps the turn's 60-second hold margin", async (t) => {
  const clock = { now: 9_000_000 };
  const requestedAtNs = clock.now * 1_000_000;
  const h = mountConversation(t, heldState(), {
    clock, answerMinutes: 5, review: { requestedAtNs, deadlineAtMs: clock.now + 60 * MINUTE }
  });
  h.byKey("conversation.approval.review").click();
  await settle();
  assert.deepEqual(h.calls.filter((c) => typeof c === "string").sort(), ["heldApproval", "settings"]);
  assert.equal(copyOf(h), "This request has 300 seconds left for your answer. Approving allows only this exact request.");

  // Issue #19: a 1-minute answer setting gives a full 60 seconds when the turn deadline is far away.
  const oneMin = mountConversation(t, heldState(), {
    clock, answerMinutes: 1, review: { requestedAtNs, deadlineAtMs: clock.now + 60 * MINUTE }
  });
  oneMin.byKey("conversation.approval.review").click();
  await settle();
  assert.equal(copyOf(oneMin), "This request has 60 seconds left for your answer. Approving allows only this exact request.");

  // A turn deadline shorter than the window: turn deadline keeps its 60 s margin.
  const capped = mountConversation(t, heldState(), {
    clock, answerMinutes: 15, review: { requestedAtNs, deadlineAtMs: clock.now + 3 * MINUTE }
  });
  capped.byKey("conversation.approval.review").click();
  await settle();
  assert.equal(copyOf(capped), "This turn has 120 seconds left. Approving allows only this exact request.");
});

test("P1-2: without a request time (a saved approval) the turn's deadline is unchanged", async (t) => {
  const clock = { now: 2_000 };
  const h = mountConversation(t, pausedState(), { clock, review: { deadlineAtMs: 7_000 } });
  h.byKey("conversation.approval.review").click();
  await settle();
  assert.equal(copyOf(h), "This turn has 5 seconds left. Approving allows only this exact request.");
});

// --- P2-2 ---------------------------------------------------------------------------------------------------------

function remoteFixture() {
  let next = 0;
  const pending = new Map();
  const clock = {
    now: 1_000_000,
    async fire() {
      assert.equal(pending.size, 1, "expected one scheduled timer");
      const [id, fn] = pending.entries().next().value;
      pending.delete(id);
      fn();
      for (let i = 0; i < 4; i += 1) await flush();
    }
  };
  const held = (on) => [{ request_id: "remote-1", status: "working", ...(on ? { card: "held" } : {}) }];
  const state = {
    activity: { schema_version: 2, capsule_id: "rocko", session_id: "session-rocko", stream_sequence: 3,
      active_requests: held(false), delegated_work: { state: "available", workflows: [] } },
    transcript: { schema_version: 1, capsule_id: "rocko", session_id: "session-rocko", stream_sequence: 3,
      stream_head_sha256: "a".repeat(64),
      turns: [{ request_id: "remote-1", first_sequence: 1, last_sequence: 3, submitted_at_ns: 1, status: "accepted",
        user: { sequence: 1, occurred_at_ns: 1, content: "Check models" }, assistant: null, result: null, pause: null, failure: null }],
      has_older: false, older_before_sequence: null, has_newer: false, newer_after_sequence: null }
  };
  const invocation = { schema_version: "1.0.0", invocation_id: "inv-held-1", operation_id: "op-held-1", workload_id: "w-1",
    workload_attempt: 1, tool_id: "application.models.fleet.effects", tool_version: "1.0.0", role_id: "primary",
    selected_skill_ids: [], arguments: { action: "check" }, created_at_ns: 1, lease_id: "lease-1", fencing_token: 1,
    routing_receipt_sha256: "c".repeat(64) };
  const client = new ConversationClient({
    applicationClient: {
      async invoke(path, options) {
        if (options?.method === "POST") {
          if (options.body.action === "pending") {
            return { operation_id: "op-held-1", pending: [{ schema_version: "1.0.0", invocation, invocation_sha256: SHA,
              definition_sha256: "d".repeat(64), catalog_sha256: "e".repeat(64), requested_at_ns: 1,
              request_event_hash: "f".repeat(64) }] };
          }
          if (options.body.action === "decline") {
            return { receipt: { status: "failed", error_code: "approval_declined" }, invocation,
              invocation_sha256: SHA, resume_required: false };
          }
          throw new Error(`unexpected POST ${options.body.action}`);
        }
        const action = new URL(path, "http://fixture.invalid").searchParams.get("action");
        if (action === "chat_work_activity") return structuredClone(state.activity);
        if (action === "transcript") return structuredClone(state.transcript);
        throw new Error(`unexpected GET ${path}`);
      },
      stream() { throw new Error("no stream"); }
    },
    orchestratorClient: { resolveCapsule: async (id) => ({ capsuleId: id, sessionId: `session-${id}`,
      capsuleKind: "master_orchestrator", status: "active", revision: 1, name: "Rocko", projectIds: [] }) },
    setTimeoutImpl: (fn) => { const id = ++next; pending.set(id, fn); return id; },
    clearTimeoutImpl: (id) => pending.delete(id),
    nowImpl: () => clock.now
  });
  return { client, clock, state, held };
}

test("P2-2: an answered held card never flickers back while the server's loop catches up", async (t) => {
  const f = remoteFixture();
  const handle = await f.client.open("rocko");
  const snapshots = [];
  const unsub = f.client.subscribe(handle, (snap) => snapshots.push(snap.heldCard));
  const unwatch = f.client.watchActivity(handle);
  t.after(() => { unwatch(); unsub(); f.client.disposeAll(); });

  await f.clock.fire();
  f.state.activity.active_requests = f.held(true);
  await f.clock.fire();
  assert.equal(f.client.state(handle).heldCard, "remote-1");

  await f.client.declineHeld(handle, { invocationId: "inv-held-1", expectedInvocationSha256: SHA });
  assert.equal(f.client.state(handle).heldCard, null);
  assert.equal(handle.recentlyAnsweredHeld.get("remote-1").invocationId, "inv-held-1");
  const afterAnswer = snapshots.length;

  // The server still reports the answered card for a moment: it stays answered.
  f.clock.now += 800;
  await f.clock.fire();
  assert.equal(f.client.state(handle).heldCard, null);
  assert.equal(f.client.state(handle).remoteRequests[0].card, undefined);
  assert.ok(snapshots.slice(afterAnswer).every((held) => held === null), "the answered card never reappears");

  // The first read without the card ends the suppression; a new card then shows at once.
  f.state.activity.active_requests = f.held(false);
  await f.clock.fire();
  assert.equal(handle.recentlyAnsweredHeld.size, 0);
  f.state.activity.active_requests = f.held(true);
  await f.clock.fire();
  assert.equal(f.client.state(handle).heldCard, "remote-1");
});

test("P2-2: the suppression lasts only its short TTL", async (t) => {
  const f = remoteFixture();
  const handle = await f.client.open("rocko");
  const unsub = f.client.subscribe(handle, () => {});
  const unwatch = f.client.watchActivity(handle);
  t.after(() => { unwatch(); unsub(); f.client.disposeAll(); });
  await f.clock.fire();
  f.state.activity.active_requests = f.held(true);
  await f.clock.fire();
  await f.client.declineHeld(handle, { invocationId: "inv-held-1", expectedInvocationSha256: SHA });
  f.clock.now += 1_000;
  await f.clock.fire();
  assert.equal(f.client.state(handle).heldCard, null);
  f.clock.now += 5_000;  // Past the 5 s TTL: a card still reported is shown again, never hidden for good.
  await f.clock.fire();
  assert.equal(f.client.state(handle).heldCard, "remote-1");
  assert.equal(handle.recentlyAnsweredHeld.size, 0);
});

test("Issue #14: a sequential held card with a new held_invocation_id surfaces immediately inside TTL", async (t) => {
  const f = remoteFixture();
  const handle = await f.client.open("rocko");
  const unsub = f.client.subscribe(handle, () => {});
  const unwatch = f.client.watchActivity(handle);
  t.after(() => { unwatch(); unsub(); f.client.disposeAll(); });
  await f.clock.fire();
  f.state.activity.active_requests = [{ request_id: "remote-1", status: "working", card: "held", held_invocation_id: "inv-held-1" }];
  await f.clock.fire();
  assert.equal(f.client.state(handle).heldCard, "remote-1");
  assert.equal(f.client.state(handle).heldInvocationId, "inv-held-1");
  await f.client.declineHeld(handle, { invocationId: "inv-held-1", expectedInvocationSha256: SHA });
  assert.equal(f.client.state(handle).heldCard, null);
  assert.equal(f.client.state(handle).heldInvocationId, null);
  // Stale echo of the same invocation inside the 5 s TTL stays suppressed.
  f.clock.now += 500;
  await f.clock.fire();
  assert.equal(f.client.state(handle).heldCard, null);
  assert.equal(handle.recentlyAnsweredHeld.size, 1);
  // A brand-new sequential held card on the SAME request_id surfaces immediately without waiting for TTL.
  f.state.activity.active_requests = [{ request_id: "remote-1", status: "working", card: "held", held_invocation_id: "inv-held-2" }];
  f.clock.now += 500;
  await f.clock.fire();
  assert.equal(f.client.state(handle).heldCard, "remote-1");
  assert.equal(f.client.state(handle).heldInvocationId, "inv-held-2");
  assert.equal(handle.recentlyAnsweredHeld.size, 0);
});

test("Issue #14 follow-up: _watchOpenStream polls at 1s after answering a held card on the active streaming tab", async () => {
  const timers = [];
  let now = 1_000_000;
  let activity = {
    schema_version: 2, capsule_id: "rocko", session_id: "session-rocko", stream_sequence: 3,
    active_requests: [{ request_id: "r-1", status: "working", card: "held", held_invocation_id: "inv-1" }],
    delegated_work: { state: "available", workflows: [] }
  };
  const invocation = {
    schema_version: "1.0.0", invocation_id: "inv-1", operation_id: "op-1", workload_id: "w-1",
    workload_attempt: 1, tool_id: "application.orchestrators.manage", tool_version: "1", role_id: "r",
    selected_skill_ids: [], arguments: {}, created_at_ns: 1, lease_id: "l", fencing_token: 1,
    routing_receipt_sha256: "c".repeat(64)
  };
  const applicationClient = {
    async invoke(path, options) {
      if (path.includes("chat_work_activity")) return activity;
      if (options?.body?.action === "pending") {
        return {
          operation_id: "op-1",
          pending: [{ schema_version: "1.0.0", invocation, invocation_sha256: SHA,
            definition_sha256: "d".repeat(64), catalog_sha256: "e".repeat(64), requested_at_ns: 1,
            request_event_hash: "f".repeat(64) }]
        };
      }
      if (options?.body?.action === "decline") {
        return { receipt: { status: "failed", error_code: "approval_declined" }, invocation,
          invocation_sha256: SHA, resume_required: false };
      }
      throw new Error("unexpected " + path);
    },
    stream() { throw new Error("unused"); }
  };
  const client = new ConversationClient({
    applicationClient,
    orchestratorClient: { resolveCapsule: async (id) => ({ capsuleId: id, sessionId: "session-" + id,
      status: "active", capsuleKind: "master_orchestrator" }) },
    nowImpl: () => now,
    setTimeoutImpl: (fn, ms) => { const entry = { fn, ms, cleared: false }; timers.push(entry); return entry; },
    clearTimeoutImpl: (entry) => { if (entry) entry.cleared = true; }
  });
  const controller = new AbortController();
  const handle = {
    key: "k", phase: "streaming", hydrated: true, epoch: 1, error: null, heldCard: null, heldInvocationId: null,
    disposed: false, recentlyAnsweredHeld: new Map(), controller,
    activeTurn: { requestId: "r-1", cancelRequested: false },
    capsule: { capsuleId: "rocko", sessionId: "session-rocko", status: "active" },
    turns: [], remoteRequests: [], activityTurns: [], delegatedWork: { state: "available", workflows: [] }
  };
  client._ensureLive = () => {};
  client._resolveHandle = (h) => h;
  client._publish = () => {};
  client._handles.set("k", handle);
  const watcher = client._watchOpenStream(handle, "r-1", controller);
  assert.equal(timers.at(-1).ms, 5000);
  await timers.at(-1).fn();
  assert.equal(handle.heldCard, "r-1");
  assert.equal(handle.heldInvocationId, "inv-1");
  await client.declineHeld(handle, { invocationId: "inv-1", expectedInvocationSha256: SHA });
  assert.equal(handle.heldCard, null);
  assert.equal(timers.at(-1).ms, 1000, "answering a held card wakes the open stream watcher on a 1s cadence");
  activity = {
    ...activity,
    active_requests: [{ request_id: "r-1", status: "working", card: "held", held_invocation_id: "inv-2" }]
  };
  now += 1000;
  await timers.at(-1).fn();
  assert.equal(handle.heldCard, "r-1");
  assert.equal(handle.heldInvocationId, "inv-2");
  assert.equal(timers.at(-1).ms, 5000, "once the next card arrives, cadence returns to 5s");
  watcher.stop();
});

test("Issue #18: claimed follow-up slot recovers cleanly when _commitSend fails pre-save", async () => {
  const client = new ConversationClient({
    applicationClient: {
      invoke: async () => { throw new Error("network down"); },
      stream: () => { throw new Error("network down"); }
    },
    orchestratorClient: { resolveCapsule: async (id) => ({ capsuleId: id, sessionId: "session-" + id,
      status: "active", capsuleKind: "master_orchestrator" }) }
  });
  const owner = () => {};
  const recovery = {
    prompt: "Follow-up steering text",
    isolatedBuildDraft: null,
    workspaceTaskDraft: null,
    reviewCandidateDraft: "",
    qualifySavedCandidateDraft: false,
    executionPolicyDraft: null,
    permissionLevel: null
  };
  const slot = {
    slotId: "req-follow-1",
    parentId: "req-parent-1",
    parentDone: true,
    state: "queued",
    owner,
    isOwnerActive: () => true,
    prep: { prompt: "Follow-up steering text", recovery },
    recovery
  };
  const handle = {
    key: "k", phase: "ready", hydrated: true, epoch: 1, error: null, heldCard: null, heldInvocationId: null,
    disposed: false, recentlyAnsweredHeld: new Map(), controller: null, activeTurn: null,
    capsule: { capsuleId: "rocko", sessionId: "session-rocko", status: "active" },
    turns: [{ requestId: "req-parent-1", status: "completed" }],
    remoteRequests: [], activityTurns: [], delegatedWork: { state: "available", workflows: [] },
    subscribers: new Set([owner]), followUp: slot, drainTimer: null, composerDraft: "",
    activityWatcher: null
  };
  client._handles.set("k", handle);
  client._publish = () => {};
  client._commitSend = async () => { throw new Error("network dropped before save"); };

  client._drainFollowUp(handle);
  await settle();

  assert.equal(handle.followUp, null, "claimed slot must not stay wedged after pre-save failure");
  assert.equal(handle.composerDraft, "Follow-up steering text", "steering prompt is restored to composer");
});

test("Issue #21: Queue is disabled while a held approval card waits and checking_activity shows honest copy", async (t) => {
  const client = new ConversationClient({
    applicationClient: { invoke: async () => ({}), stream: () => {} },
    orchestratorClient: { resolveCapsule: async (id) => ({ capsuleId: id, sessionId: "session-" + id,
      status: "active", capsuleKind: "master_orchestrator" }) }
  });
  const handle = {
    key: "k", phase: "streaming", hydrated: true, epoch: 1, error: null, heldCard: "r-1", heldInvocationId: "inv-1",
    disposed: false, recentlyAnsweredHeld: new Map(), controller: new AbortController(),
    activeTurn: { requestId: "r-1", cancelRequested: false },
    capsule: { capsuleId: "rocko", sessionId: "session-rocko", status: "active" },
    turns: [], remoteRequests: [], activityTurns: [], delegatedWork: { state: "available", workflows: [] },
    followUp: null, chatSetupMessage: null
  };
  assert.equal(client._queueBase(handle), false, "Queue must stay disabled while a held card waits");
  handle.heldCard = null;
  assert.equal(client._queueBase(handle), true, "Queue re-enables once the held card clears");

  const h = mountConversation(t, pausedState({
    phase: "checking_activity", sendAllowed: false, queueAllowed: false, stopAllowed: false, heldCard: null, turns: []
  }));
  const help = h.find((node) => node.id === "conversation-composer-help");
  assert.equal(help.textContent, "Checking latest conversation activity…");
});

// --- P2-3 ---------------------------------------------------------------------------------------------------------

test("P2-3: a paused turn in the transcript carries its own Review request button", async (t) => {
  const h = mountConversation(t, pausedState());
  const turnState = h.find((n) => n.className === "conversation-turn-state warning");
  assert.equal(turnState.children[0].textContent, "Waiting for exact approval");
  const inline = h.byKey("conversation.approval.review-inline");
  assert.ok(turnState.children.includes(inline));
  assert.equal(inline.className, "button primary");
  assert.equal(inline.textContent, "Review request");
  inline.click();
  await settle();
  assert.ok(h.calls.includes("pendingApproval"));
  assert.equal(h.find((n) => n.tagName === "dialog" && n.className.includes("approval-inspector")).open, true);
});

test("P2-3: conversationTurn offers Review on paused turns, and still not on plain ones", () => {
  const start = source.indexOf("function conversationTurn("), end = source.indexOf("\n}", start);
  const node = (tag, className, textContent = "") => ({ tag, className, textContent, children: [], dataset: {}, listeners: {},
    setAttribute() {}, append(...c) { this.children.push(...c); }, addEventListener(type, fn) { this.listeners[type] = fn; } });
  const context = vm.createContext({ element: node, humanizeToken: (x) => x, conversationMessage: (_r, text) => node("p", "", text),
    formatNanosecondTime: () => "", renderChatArtifactActions: () => null, navigate() {}, approvalSubject });
  vm.runInContext(source.slice(start, end + 2), context);
  const all = (root) => [root, ...root.children.flatMap(all)];
  const inline = (root) => all(root).find((n) => n.dataset.focusKey === "conversation.approval.review-inline");
  let asked = 0;
  const onReview = () => { asked += 1; };
  const paused = { ...pausedTurn("r-1", "pause-1"), notification: null };
  const button = inline(context.conversationTurn(paused, null, null, null, null, null, onReview));
  assert.ok(button);
  button.listeners.click();
  assert.equal(asked, 1);
  assert.equal(inline(context.conversationTurn(paused)), undefined, "no button without a review callback");
  const plain = { requestId: "r-2", status: "accepted", user: { content: "Run" }, assistant: null, submittedAtNs: 1, notification: null };
  assert.equal(inline(context.conversationTurn(plain, null, null, null, null, null, onReview)), undefined);
});

test("P2-3: this tab's own running turn shows Review request while its card is held", async (t) => {
  // This tab streams the turn itself: only heldCard changes (no remote rows), so nothing re-renders the transcript.
  const live = { requestId: "r-2", prompt: "Save the settings", draft: "Saving…" };
  const h = mountConversation(t, heldState({ turns: [], heldCard: "r-2", activeTurn: live, remoteRequests: [] }));
  const liveTurn = h.find((n) => n.className === "conversation-turn conversation-turn-live");
  const button = liveTurn.children.find((n) => n.dataset.focusKey === "conversation.approval.review-inline");
  assert.ok(button, "the live reply carries the inline Review request");
  assert.equal(button.className, "button primary conversation-live-review");
  assert.equal(button.hidden, false);
  button.click();
  await settle();
  assert.ok(h.calls.includes("heldApproval"));

  // The card answered: the button hides without a re-render; a later card shows it again.
  h.publish(heldState({ turns: [], heldCard: null, activeTurn: { ...live, draft: "Saved" }, remoteRequests: [] }));
  assert.equal(h.allByKey("conversation.approval.review-inline").at(-1), button, "the same live reply is kept");
  assert.equal(button.hidden, true);
  h.publish(heldState({ turns: [], heldCard: "r-2", activeTurn: { ...live, draft: "Saved" }, remoteRequests: [] }));
  assert.equal(button.hidden, false);
  // Another request's held card is not this reply's card.
  h.publish(heldState({ turns: [], heldCard: "r-9", activeTurn: { ...live, draft: "Saved" }, remoteRequests: [] }));
  assert.equal(button.hidden, true);
  assert.match(css, /\.conversation-live-review\[hidden\] \{ display: none; \}/);
});

// --- P2-6 ---------------------------------------------------------------------------------------------------------

test("P2-6: a new card never takes focus from any focused field", (t) => {
  const idle = pausedState({ phase: "ready", turns: [], stopAllowed: false });
  for (const [tagName, editable] of [["select", false], ["input", false], ["TEXTAREA", false], ["div", true]]) {
    const h = mountConversation(t, idle);
    const field = new h.Element(tagName);
    if (editable) field.isContentEditable = true;
    field.focus();
    h.publish(pausedState());
    assert.equal(h.doc.activeElement, field, `${tagName} keeps focus`);
  }
  // A focused button is not a field: the card's Review button takes focus.
  const h = mountConversation(t, idle);
  const other = new h.Element("button");
  other.focus();
  h.publish(pausedState());
  assert.equal(h.doc.activeElement, h.byKey("conversation.approval.review"));
});

test("P2-6: two paused cards in a row are each announced once", (t) => {
  const h = mountConversation(t, pausedState());
  const review = h.byKey("conversation.approval.review");
  assert.equal(h.doc.activeElement, review, "the first paused card is announced");
  h.doc.activeElement = null;
  h.publish(pausedState());
  assert.equal(h.doc.activeElement, null, "the same card is not announced twice");
  h.publish(pausedState({ turns: [pausedTurn("r-1", "pause-2")] }));
  assert.equal(h.doc.activeElement, review, "a second paused card is announced");
  h.doc.activeElement = null;
  h.publish(pausedState({ turns: [pausedTurn("r-1", "pause-2")] }));
  assert.equal(h.doc.activeElement, null);
});

// --- P1-3 ---------------------------------------------------------------------------------------------------------

function indicator({ client, chat = null, hidden = false } = {}) {
  const { Element } = fakeDom();
  const timers = new Map();
  let nextTimer = 0;
  const opened = [];
  const state = { chat, hidden };
  const create = vm.runInNewContext(`${declaration("createPendingApprovalIndicator")}\ncreatePendingApprovalIndicator`,
    { AbortController });
  const shown = create({
    client,
    makeElement: (tag, cls, text) => new Element(tag, cls, text),
    currentChat: () => state.chat,
    capsuleName: (id) => ({ rocko: "Rocko", writer: "Writer", coder: "Coder" })[id] ?? id,
    onOpen: (capsuleId, requestId) => { opened.push([capsuleId, requestId]); state.chat = capsuleId; },
    isHidden: () => state.hidden,
    setTimeoutImpl: (fn, ms) => { const id = ++nextTimer; timers.set(id, { fn, ms }); return id; },
    clearTimeoutImpl: (id) => timers.delete(id)
  });
  return { shown, button: shown.element, opened, state, timers };
}

const approvals = (...rows) => ({ approvals: rows.map(([capsule_id, request_id, kind = "paused"]) =>
  ({ capsule_id, request_id, kind, invocation_id: kind === "held" ? "inv-1" : null })) });

test("P1-3: the topbar shows an approval waiting in another chat and opens that chat", async () => {
  let value = approvals(["writer", "w-1", "held"]);
  const client = { pendingApprovals: async ({ signal }) => { assert.ok(signal); return value; } };
  const h = indicator({ client, chat: "rocko" });
  assert.equal(h.button.hidden, true);
  assert.equal(h.button.className, "pending-approval-pill");
  await h.shown.refresh();
  assert.equal(h.button.hidden, false);
  assert.equal(h.button.textContent, "Approval waiting · Writer");
  assert.equal(h.button.attributes["aria-label"], "An approval request is waiting in Writer. Open that chat.");
  h.button.click();
  assert.deepEqual(h.opened, [["writer", "w-1"]]);
  assert.equal(h.button.hidden, true, "the open chat's own card is shown by the chat itself");

  // The visible chat's own card is never repeated in the topbar.
  value = approvals(["rocko", "r-1"]);
  h.state.chat = "rocko";
  await h.shown.refresh();
  assert.equal(h.button.hidden, true);

  // Another page: any waiting card shows; several are counted.
  value = approvals(["rocko", "r-1"], ["writer", "w-1", "held"], ["writer", "w-2"]);
  h.state.chat = null;
  await h.shown.refresh();
  assert.equal(h.button.textContent, "3 approvals waiting");
  assert.equal(h.button.attributes["aria-label"], "3 approval requests are waiting in 2 chats. Open Rocko.");
  h.button.click();
  assert.deepEqual(h.opened.at(-1), ["rocko", "r-1"]);
});

test("P1-3: a client without the read, or a failing read, leaves the indicator hidden", async () => {
  const none = indicator({ client: {}, chat: null });
  await none.shown.refresh();
  assert.equal(none.button.hidden, true);
  none.shown.start();
  none.shown.stop();

  const failing = indicator({ client: { pendingApprovals: async () => { throw new Error("offline"); } } });
  await failing.shown.refresh();
  assert.equal(failing.button.hidden, true);
  const malformed = indicator({ client: { pendingApprovals: async () => ({ approvals: "nope" }) } });
  await malformed.shown.refresh();
  assert.equal(malformed.button.hidden, true);
});

test("P1-3: the indicator polls lightly, only while the page is visible, and stops cleanly", async () => {
  let reads = 0;
  const h = indicator({ client: { pendingApprovals: async () => { reads += 1; return approvals(["writer", "w-1"]); } } });
  h.shown.start();
  await flush();
  assert.equal(reads, 1);
  assert.equal(h.timers.size, 1);
  const [[id, timer]] = h.timers.entries();
  assert.equal(timer.ms, 15000);
  h.timers.delete(id);
  h.state.hidden = true;
  await timer.fn();
  assert.equal(reads, 1, "a hidden page is not polled");
  assert.equal(h.timers.size, 1, "the timer keeps its pace");
  h.shown.stop();
  assert.equal(h.timers.size, 0);
});

test("P1-3: governanceClient.pendingApprovals reads orchestrators pending_approvals and validates rows", async () => {
  const calls = [];
  let result = { approvals: [{ capsule_id: "writer", request_id: "w-1", kind: "held", invocation_id: "inv-1" },
    { capsule_id: "rocko", request_id: "r-1", kind: "paused", invocation_id: null }] };
  const client = new GovernanceClient({ async invoke(path, options) { calls.push({ path, options }); return result; } });
  const controller = new AbortController();
  const value = await client.pendingApprovals({ signal: controller.signal });
  assert.equal(calls[0].path, "/orchestrators?action=pending_approvals");
  assert.equal(calls[0].options.method, "GET");
  assert.equal(calls[0].options.signal, controller.signal);
  assert.deepEqual(JSON.parse(JSON.stringify(value)), result);
  result = { approvals: [{ capsule_id: "writer", request_id: "w-1", kind: "other", invocation_id: null }] };
  await assert.rejects(client.pendingApprovals(), /kind/);
  result = { approvals: null };
  await assert.rejects(client.pendingApprovals(), /Invalid pending approvals/);
});

test("P1-3: opening the waiting chat selects it and goes to Chat", () => {
  const navigations = [];
  let rerenders = 0;
  const uiState = { route: { workspaceId: "home", tabId: "overview" }, selectedCapsuleId: "rocko",
    capsules: [{ capsule_id: "writer", name: "Writer" }] };
  const open = vm.runInNewContext(`${declaration("openPendingApprovalChat")}\nopenPendingApprovalChat`, {
    runtime: { disposed: false }, uiState,
    navigate: (...args) => navigations.push(args),
    rerenderCurrentWorkspace: () => { rerenders += 1; }
  });
  open("writer");
  assert.equal(uiState.selectedCapsuleId, "writer");
  assert.equal(uiState.selectedCapsuleIdentity, uiState.capsules[0]);
  assert.deepEqual(navigations, [["chat", "conversation"]]);
  assert.equal(rerenders, 0, "a route change renders the chat by itself");
  // Already on Chat: the same route, another conversation, so it re-renders.
  uiState.route = { workspaceId: "chat", tabId: "conversation" };
  open("coder");
  assert.equal(uiState.selectedCapsuleId, "coder");
  assert.deepEqual(JSON.parse(JSON.stringify(uiState.selectedCapsuleIdentity)), { capsule_id: "coder", name: "coder" });
  assert.equal(rerenders, 1);
});

test("P1-3: the shell wires the indicator to the topbar, its timer and route changes; styled without inline style", () => {
  assert.match(source, /document\.querySelector\("\.topbar-actions"\)\?\.prepend\(runtime\.pendingApprovals\.element\)/);
  assert.match(source, /function suspendBrowserFoundation\(\) \{[\s\S]*?runtime\.pendingApprovals\?\.stop\(\);/);
  assert.match(source, /productStateClient\.start\(\);\r?\n  runtime\.pendingApprovals\?\.start\(\);/);
  assert.match(source, /elements\.topbarTab\.textContent = tab\.label;\r?\n  runtime\.pendingApprovals\?\.update\(\);/);
  assert.match(css, /\.pending-approval-pill \{[^}]*color: var\(--warning\);[^}]*\}/);
  assert.match(css, /\.pending-approval-pill\[hidden\] \{ display: none; \}/);
  const uiDir = new URL("../../src/agent_rocko/ui/", import.meta.url);
  for (const name of readdirSync(uiDir).filter((file) => file.endsWith(".js"))) {
    assert.doesNotMatch(readFileSync(new URL(name, uiDir), "utf8"), /setAttribute\(\s*["']style["']/, name);
  }
});
