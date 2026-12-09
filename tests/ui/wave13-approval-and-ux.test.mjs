import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { waitingApprovalLine } from "../../src/agent_rocko/ui/conversation-client.js";
import { createConversationRoutingPreflight } from "../../src/agent_rocko/ui/conversation-routing-preflight.js";
import { STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords } from "../../src/agent_rocko/ui/storage-panel.js";
import { accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest } from "../../src/agent_rocko/ui/connector-accounts.js";
import { chatStartersFromSettings, createChatStarterRow } from "../../src/agent_rocko/ui/chat-starters.js";
import { activityHistory, conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts } from "../../src/agent_rocko/ui/saved-chat-activity.js";

// Wave 13: the held approval card is hard to miss and quick to answer; Stop refills the composer;
// a reader scrolled up gets "Jump to latest".
const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
const css = readFileSync(new URL("../../src/agent_rocko/ui/app.css", import.meta.url), "utf8");
const flush = () => new Promise((resolve) => setImmediate(resolve));
const SHA = "b".repeat(64);

function declaration(name) {
  const match = new RegExp(`^function ${name}\\(`, "m").exec(source);
  assert.ok(match, `missing shell function ${name}`);
  const end = source.indexOf("\n}", match.index);
  return source.slice(match.index, end + 2);
}

// A fake DOM that keeps every listener (the real DOM does) and tracks focus.
function fakeDom() {
  const doc = {
    hidden: false, activeElement: null,
    addEventListener() {}, removeEventListener() {}
  };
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
    get listeners() { return Object.fromEntries(Object.entries(this.handlers).map(([k, v]) => [k, (...a) => v.forEach((fn) => fn(...a))])); }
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

function baseState(overrides = {}) {
  return {
    capsule: { capsuleId: "owner", sessionId: "session-owner", name: "Rocko" },
    phase: "working", heldCard: "r-1", retained: true, sendAllowed: false, stopAllowed: true,
    composerDraft: "", isolatedBuildDraft: null, reviewCandidateDraft: "", qualifySavedCandidateDraft: false,
    error: null, activeTurn: null,
    turns: [{ requestId: "r-1", status: "accepted", submittedAtNs: 1, lastSequence: 1, user: { content: "Run check" },
      assistant: null, result: null, pause: null, failure: null }],
    remoteRequests: [{ request_id: "r-1", status: "working", card: "held" }],
    messageCount: 1, hasOlder: false, canLoadOlder: false,
    ...overrides
  };
}

// Mounts the real conversation handlers (same seams as held-approval-card.test.mjs).
function mountConversation(t, initial = baseState()) {
  const { doc, Element } = fakeDom();
  const target = new Element("div");
  const calls = [];
  const seen = {};
  let subscriber;
  let state = initial;
  const client = {
    state: () => state,
    refresh: async () => state,
    heldApproval: async () => {
      calls.push("heldApproval");
      return { requestId: state.heldCard, held: true, invocationSha256: SHA,
        definitionSha256: "d".repeat(64), catalogSha256: "e".repeat(64),
        invocation: { invocationId: "inv-1", operationId: "op-1", roleId: "primary",
          toolId: "application.models.fleet.effects", toolVersion: "1.0.0", selectedSkillIds: [], arguments: { action: "check" } } };
    },
    setDraft: (_h, text) => calls.push(["setDraft", text]),
    cancel: async () => { calls.push("cancel"); return state; },
    subscribe: (_h, listener) => { subscriber = listener; listener(state); return () => {}; },
    watchActivity: () => () => {}
  };
  const mount = vm.runInNewContext(
    ["sameConversationTurns", "conversationInspector", "conversationMessage", "conversationTurn",
      "conversationPhaseLabel", "conversationPhaseTone", "mountConversationHandle"].map(declaration).join("\n")
      + "\nmountConversationHandle",
    {
      conversationClient: client,
      element: (tag, cls, text) => new Element(tag, cls, text),
      createConversationRoutingPreflight, URLSearchParams, AbortController,
      restartCutTurn: () => false, waitingApprovalLine,
      STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords,
      accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest,
      applicationClient: { isUiOutdated: () => false, onUiOutdated: () => () => {},
        invoke: async (path) => path.includes("model_selection") ? null
          : ({ session_id: "session-owner", status: "current", rebind_required: false, snapshot_only: true }) },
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
      conversationActivity: (_isMounted, onApprovalNeeded) => {
        seen.onApprovalNeeded = onApprovalNeeded;
        return { panel: new Element("section"), render() {}, dispose() {} };
      },
      conversationTeamLabel: () => "",
      humanizeToken: (value) => value,
      conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts,
      decorateAvatar() {}, renderChatMarkdown() {}, renderChatArtifactActions() {},
      formatNanosecondTime: () => "",
      elements: { connectionNotice: { hidden: true } },
      requestAnimationFrame: (callback) => callback(),
      TextEncoder, Error, Date,
      setInterval: () => 1, clearInterval() {},
      reportBrowserError: () => {}
    }
  );
  const cleanup = mount(Object.freeze({ capsuleId: "owner" }), target, () => true, null);
  t.after(cleanup);
  const find = (predicate) => {
    const visit = (node) => predicate(node) ? node : node.children.map(visit).find(Boolean);
    return visit(target);
  };
  const byKey = (key) => find((n) => n.dataset.focusKey === key);
  const publish = (next) => { state = next; subscriber(state); };
  return { doc, find, byKey, calls, seen, publish };
}

test("P1a: the activity bar above the composer opens the approval review for a held card", () => {
  const renderer = source.slice(source.indexOf("function conversationActivity("), source.indexOf("function mountConversationHandle("));
  const nodes = [];
  const opened = [];
  const element = (tag, className = "", text = "") => {
    const node = { tag, className, textContent: text, children: [], listeners: {}, dataset: {}, hidden: false,
      classList: { add() {} }, append(...c) { this.children.push(...c); }, replaceChildren(...c) { this.children = c; },
      setAttribute() {}, addEventListener(name, fn) { this.listeners[name] = fn; }, removeEventListener() {} };
    nodes.push(node);
    return node;
  };
  const build = (onApprovalNeeded) => vm.runInNewContext(renderer + "\nconversationActivity(() => true, onApprovalNeeded)", {
    element, activityHistory, applicationClient: {}, humanizeToken: (v) => v, onApprovalNeeded,
    debugReportButton: () => element("button"),
    document: { hidden: false, addEventListener() {}, removeEventListener() {} },
    window: { setInterval: () => 1, clearInterval() {} },
    createSavedActivityPanel: () => ({ element: element("details"), select() {}, setVisible() {}, setIssuesOnly() {}, dispose() {} }),
    conversationInspector: () => ({ dialog: element("dialog"), body: element("div"),
      open() { opened.push("activity"); }, close() {} }),
    createSavedToolCounter: () => ({ count: () => null, dispose() {} })
  });
  const turn = { requestId: "r-1", submittedAtNs: 1e6, lastSequence: 1, status: "accepted" };
  const snapshot = (heldCard) => ({ capsule: {}, turns: [turn], activityTurns: [], activeTurn: null, phase: "working",
    remoteRequests: [{ request_id: "r-1", status: "working", ...(heldCard ? { card: "held" } : {}) }], heldCard });
  const hintOf = () => nodes.filter((n) => n.className === "activity-expand-hint").at(-1);
  const summaryOf = () => nodes.filter((n) => n.className === "activity-summary").at(-1);

  let asked = 0;
  const held = build(() => { asked += 1; return true; });
  held.render(snapshot("r-1"));
  assert.equal(hintOf().textContent, "Review request");
  summaryOf().listeners.click();
  assert.equal(asked, 1);
  assert.deepEqual(opened, [], "a held card must not open the Turn activity dialog");

  held.render(snapshot(null));
  assert.equal(hintOf().textContent, "Details");
  summaryOf().listeners.click();
  assert.equal(asked, 1);
  assert.deepEqual(opened, ["activity"]);

  // No open card behind the status (the review declines): fall back to Turn activity, never a dead click.
  opened.length = 0;
  const stale = build(() => false);
  stale.render(snapshot("r-1"));
  summaryOf().listeners.click();
  assert.deepEqual(opened, ["activity"]);
});

test("P1a/P1b/P1c: a new card focuses the primary Review button and the review focuses the tick box", async (t) => {
  const h = mountConversation(t);
  const review = h.byKey("conversation.approval.review");
  assert.match(review.className, /\bbutton primary\b/);
  assert.equal(h.doc.activeElement, review, "a newly arrived card moves focus to Review request");

  // The activity bar's callback opens the same review.
  assert.equal(h.seen.onApprovalNeeded(), true);
  await flush();
  const dialog = h.find((n) => n.tagName === "dialog" && n.className.includes("approval-inspector"));
  assert.equal(dialog.open, true);
  assert.deepEqual(h.calls, ["heldApproval"]);
  assert.equal(h.doc.activeElement, h.byKey("conversation.approval.confirm"), "the tick box gets focus once the request is shown");

  // Nothing open: the callback says so, so the bar falls back to Turn activity.
  h.publish(baseState({ heldCard: null, remoteRequests: [{ request_id: "r-1", status: "working" }] }));
  assert.equal(h.seen.onApprovalNeeded(), false);
});

test("P1c: a card arriving while the person types never steals focus, and one card is announced once", (t) => {
  const h = mountConversation(t, baseState({ heldCard: null, remoteRequests: [{ request_id: "r-1", status: "working" }] }));
  const review = h.byKey("conversation.approval.review");
  const input = h.find((n) => n.id === "conversation-prompt");
  assert.notEqual(h.doc.activeElement, review);
  input.focus();
  h.publish(baseState());
  assert.equal(h.doc.activeElement, input);
  h.doc.activeElement = null;
  h.publish(baseState());
  assert.equal(h.doc.activeElement, null, "the same card is not announced twice");
  h.publish(baseState({ heldCard: "r-2", remoteRequests: [{ request_id: "r-2", status: "working", card: "held" }] }));
  assert.equal(h.doc.activeElement, review);
});

test("P1d: the held turn in the transcript carries its own Review request button", async (t) => {
  const h = mountConversation(t);
  const turnState = h.find((n) => n.className === "conversation-turn-state warning");
  assert.equal(turnState.children[1].textContent, "Review the request to continue, or Stop to cancel this turn.");
  const inline = h.byKey("conversation.approval.review-inline");
  assert.ok(turnState.children.includes(inline));
  assert.equal(inline.className, "button primary");
  assert.equal(inline.textContent, "Review request");
  inline.click();
  await flush();
  assert.deepEqual(h.calls, ["heldApproval"]);
  assert.equal(h.find((n) => n.tagName === "dialog" && n.className.includes("approval-inspector")).open, true);

  // The bar button is still the first match for its key; the inline one has its own.
  const keys = [];
  const walk = (n) => { if (n.dataset.focusKey?.startsWith("conversation.approval.review")) keys.push(n.dataset.focusKey); n.children.forEach(walk); };
  walk(h.find((n) => n.className === "conversation-shell") ?? h.find(() => true));
  assert.deepEqual(keys, ["conversation.approval.review", "conversation.approval.review-inline"]);
});

test("P1d: turns without a held card get no inline review button", () => {
  const start = source.indexOf("function conversationTurn("), end = source.indexOf("\n}", start);
  const node = (tag, className, textContent = "") => ({ tag, className, textContent, children: [], dataset: {}, listeners: {},
    setAttribute() {}, append(...c) { this.children.push(...c); }, addEventListener(type, fn) { this.listeners[type] = fn; } });
  const context = vm.createContext({ element: node, humanizeToken: (x) => x, conversationMessage: (_r, text) => node("p", "", text),
    formatNanosecondTime: () => "", renderChatArtifactActions: () => null, navigate() {} });
  vm.runInContext(source.slice(start, end + 2), context);
  const all = (root) => [root, ...root.children.flatMap(all)];
  const turn = { requestId: "r-1", status: "accepted", user: { content: "Run" }, assistant: null, submittedAtNs: 1, notification: null };
  const inline = (root) => all(root).find((n) => n.dataset.focusKey === "conversation.approval.review-inline");
  let asked = 0;
  const onReview = () => { asked += 1; };
  assert.equal(inline(context.conversationTurn(turn, { request_id: "r-1", status: "working" }, null, null, null, null, onReview)), undefined);
  assert.equal(inline(context.conversationTurn(turn, { request_id: "r-1", status: "working", card: "held" })), undefined,
    "no button without a review callback");
  assert.equal(inline(context.conversationTurn(turn, { request_id: "other", status: "working", card: "held" }, null, null, null, null, onReview)), undefined);
  const button = inline(context.conversationTurn(turn, { request_id: "r-1", status: "working", card: "held" }, null, null, null, null, onReview));
  button.listeners.click();
  assert.equal(asked, 1);
});

test("P1e: the live reply's meta line is marked while its card is held", (t) => {
  const live = { requestId: "r-2", prompt: "Save the settings", draft: "I'll save the settings…" };
  const h = mountConversation(t, baseState({ turns: [], heldCard: "r-2", activeTurn: live,
    remoteRequests: [{ request_id: "r-2", status: "working", card: "held" }] }));
  const meta = h.find((n) => n.className.split(" ").includes("conversation-message-meta") && n.textContent.includes("Approval needed"));
  assert.ok(meta, "the live reply shows Approval needed");
  assert.ok(meta.classList.contains("conversation-meta-approval"));
  h.publish(baseState({ turns: [], heldCard: null, activeTurn: live, remoteRequests: [{ request_id: "r-2", status: "working" }] }));
  const metaNow = h.find((n) => n.className.split(" ").includes("conversation-message-meta") && n.textContent.startsWith("Agent Rocko"));
  assert.ok(metaNow);
  assert.doesNotMatch(metaNow.textContent, /Approval needed/);
  assert.equal(metaNow.classList.contains("conversation-meta-approval"), false);
  assert.match(css, /\.conversation-meta-approval \{ color: var\(--warning\); font-weight: 600; \}/);
});

test("P1g: the tick box and Approve/Decline sit in a footer outside the scrolling body", (t) => {
  const h = mountConversation(t);
  const dialog = h.find((n) => n.tagName === "dialog" && n.className.includes("approval-inspector"));
  const body = dialog.children.find((n) => n.className === "inspector-body");
  const footer = dialog.children.at(-1);
  assert.equal(footer.className, "conversation-approval-footer");
  const contains = (root, node) => root === node || root.children.some((child) => contains(child, node));
  for (const key of ["conversation.approval.confirm", "conversation.approval.approve", "conversation.approval.decline"]) {
    assert.ok(contains(footer, h.byKey(key)), `${key} is in the footer`);
    assert.equal(contains(body, h.byKey(key)), false, `${key} is not in the scrolling body`);
  }
  assert.ok(body.children.some((n) => n.className === "conversation-approval-copy"));
  assert.ok(body.children.some((n) => n.className === "conversation-approval-details"));
  assert.match(css, /\.conversation-approval-footer \{ flex-shrink: 0;[^}]*border-top: 1px solid var\(--border\);[^}]*\}/);
});

test("P1f: the chat panel clips instead of hiding so the approval bar stays sticky", () => {
  assert.match(css, /\.conversation-panel \{\r?\n  overflow: hidden;\r?\n  overflow: clip;/);
  assert.match(css, /\.conversation-approval-panel \{ position: sticky; top: 0; z-index: 2;/);
});

test("P2: Stop puts the sent message back into an empty composer and still cancels", async (t) => {
  const live = { requestId: "r-2", prompt: "Fix teh typo", draft: "" };
  const h = mountConversation(t, baseState({ turns: [], heldCard: null, remoteRequests: [], activeTurn: live }));
  const input = h.find((n) => n.id === "conversation-prompt");
  const stop = h.byKey("conversation.stop");
  assert.equal(stop.handlers.click.length, 2, "the refill listener sits beside the unchanged Stop handler");
  input.value = "";
  stop.click();
  await flush();
  assert.equal(input.value, "Fix teh typo");
  assert.equal(h.doc.activeElement, input);
  assert.deepEqual(h.calls.filter((c) => c !== "heldApproval"), [["setDraft", "Fix teh typo"], "cancel"]);

  // A draft the person already typed is never replaced.
  h.calls.length = 0;
  input.value = "my new draft";
  stop.click();
  await flush();
  assert.equal(input.value, "my new draft");
  assert.deepEqual(h.calls, ["cancel"]);
});

test("P3: Jump to latest appears only when the reader is scrolled up and returns to the bottom", (t) => {
  const h = mountConversation(t);
  const transcript = h.find((n) => n.className === "conversation-transcript");
  const jump = h.byKey("conversation.jump-latest");
  assert.equal(jump.className, "button secondary conversation-jump-latest");
  assert.equal(jump.textContent, "Jump to latest");
  assert.equal(jump.hidden, true);
  Object.assign(transcript, { scrollHeight: 1000, clientHeight: 200, scrollTop: 100 });
  transcript.fire("scroll");
  assert.equal(jump.hidden, false);
  jump.click();
  assert.equal(transcript.scrollTop, 1000);
  assert.equal(jump.hidden, true);
  Object.assign(transcript, { scrollTop: 760 });
  transcript.fire("scroll");
  assert.equal(jump.hidden, true, "within 56 px of the bottom counts as at the latest message");
  // A new render re-checks after layout settles.
  Object.assign(transcript, { scrollTop: 0 });
  h.publish(baseState());
  assert.equal(jump.hidden, false);
  assert.match(css, /\.conversation-jump-latest\[hidden\] \{ display: none; \}/);
});
