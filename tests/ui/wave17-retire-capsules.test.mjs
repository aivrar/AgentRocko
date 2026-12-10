import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { GovernanceClient } from "../../src/agent_rocko/ui/governance-client.js";
import { buildManageGovernanceControls } from "../../src/agent_rocko/ui/governance-workspaces.js";
import { waitingApprovalLine } from "../../src/agent_rocko/ui/conversation-client.js";
import { createConversationRoutingPreflight } from "../../src/agent_rocko/ui/conversation-routing-preflight.js";
import { STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords } from "../../src/agent_rocko/ui/storage-panel.js";
import { accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest } from "../../src/agent_rocko/ui/connector-accounts.js";
import { chatStartersFromSettings, createChatStarterRow } from "../../src/agent_rocko/ui/chat-starters.js";
import { conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts } from "../../src/agent_rocko/ui/saved-chat-activity.js";

const flush = () => new Promise((resolve) => setImmediate(resolve));

// 1. Client validation of the retire_capsules manage action.
test("manageOrchestrator accepts exact retire_capsules payloads and rejects malformed ones", async () => {
  const sent = [];
  const client = new GovernanceClient({ invoke: async (path, options) => { sent.push([path, options.body]); return { schema_version: 1 }; } });
  const valid = { action: "retire_capsules", capsule_ids: ["research", "worker-one"], include_descendants: true, command_id: "retire-1" };
  await client.manageOrchestrator(valid);
  await client.manageOrchestrator({ action: "retire_capsules", capsule_ids: ["research"], command_id: "retire-2" });
  await client.manageOrchestrator({ action: "retire_capsules", capsule_ids: ["research"], include_descendants: false, command_id: "retire-3" });
  const many = Array.from({ length: 128 }, (_, index) => `agent-${index}`);
  await client.manageOrchestrator({ action: "retire_capsules", capsule_ids: many, command_id: "retire-4" });
  assert.equal(sent.length, 4);
  assert.deepEqual(sent[0], ["/orchestrators/actions", valid]);

  const rejected = [
    { action: "retire_capsules", capsule_ids: [], command_id: "c" },
    { action: "retire_capsules", capsule_ids: ["a", "a"], command_id: "c" },
    { action: "retire_capsules", capsule_ids: ["a"], command_id: "c", extra: 1 },
    { action: "retire_capsules", capsule_ids: ["a"], command_id: "c", include_descendants: "yes" },
    { action: "retire_capsules", capsule_ids: ["a"] },
    { action: "retire_capsules", capsule_ids: ["bad id"], command_id: "c" },
    { action: "retire_capsules", capsule_ids: "a", command_id: "c" },
    { action: "retire_capsules", capsule_ids: [...many, "agent-128"], command_id: "c" },
    // eslint-disable-next-line no-sparse-arrays
    { action: "retire_capsules", capsule_ids: ["a", , "b"], command_id: "c" }
  ];
  for (const payload of rejected) {
    await assert.rejects(client.manageOrchestrator(payload), TypeError, JSON.stringify(payload));
  }
  assert.equal(sent.length, 4, "rejected payloads are never sent");
});

// 2. Approval card wording, through the real mounted conversation handlers.
const appSource = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function declaration(name) {
  const match = new RegExp(`^function ${name}\\(`, "m").exec(appSource);
  assert.ok(match, `missing shell function ${name}`);
  const end = appSource.indexOf("\n}", match.index);
  return appSource.slice(match.index, end + 2);
}

class Element {
  constructor(tagName, className = "", textContent = "") {
    Object.assign(this, { tagName, className, textContent, children: [], dataset: {}, attributes: {}, listeners: {},
      hidden: false, disabled: false, checked: false, open: false, value: "", scrollHeight: 0, scrollTop: 0, clientHeight: 0 });
    this.classList = { toggle() {} };
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  querySelector(selector) {
    const match = (child) => child.className.split(" ").includes(selector.slice(1));
    return this.children.find(match) || this.children.map((child) => child.querySelector(selector)).find(Boolean);
  }
  showModal() { this.open = true; }
  close() { this.open = false; }
  checkValidity() { return true; }
  reportValidity() { return true; }
  setCustomValidity() {}
  click() { assert.equal(this.disabled, false, "a disabled control cannot be clicked"); this.listeners.click(); }
}

async function retireCard(t, payload, { serialized = true } = {}) {
  const target = new Element("div");
  const handle = Object.freeze({ capsuleId: "owner" });
  const invocation = { invocationId: "inv-1", operationId: "op-1", roleId: "primary", toolId: "application.orchestrators.manage",
    toolVersion: "1.5.0", selectedSkillIds: [], arguments: serialized ? { payload_json: JSON.stringify(payload) } : { payload } };
  const state = {
    capsule: { capsuleId: "owner", sessionId: "session-owner", name: "Rocko" }, phase: "waiting_approval", heldCard: null,
    retained: true, sendAllowed: false, stopAllowed: true, composerDraft: "", isolatedBuildDraft: null, reviewCandidateDraft: "",
    qualifySavedCandidateDraft: false, error: null, activeTurn: null, turns: [], remoteRequests: [], messageCount: 0,
    hasOlder: false, canLoadOlder: false
  };
  const client = {
    state: () => state, refresh: async () => state,
    pendingApproval: async () => ({ invocation, invocationSha256: "a".repeat(64), definitionSha256: "b".repeat(64), catalogSha256: "c".repeat(64) }),
    subscribe: (_h, listener) => { listener(state); return () => {}; }, watchActivity: () => () => {}
  };
  const mount = vm.runInNewContext(
    ["sameConversationTurns", "conversationInspector", "conversationMessage", "conversationTurn",
      "conversationPhaseLabel", "conversationPhaseTone", "mountConversationHandle"].map(declaration).join("\n") + "\nmountConversationHandle",
    {
      conversationClient: client, element: (tag, css, text) => new Element(tag, css, text),
      createConversationRoutingPreflight, URLSearchParams, AbortController, restartCutTurn: () => false, waitingApprovalLine,
      STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords,
      accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest,
      applicationClient: { isUiOutdated: () => false, onUiOutdated: () => () => {},
        invoke: async (path) => path.includes("model_selection") ? null
          : ({ session_id: "session-owner", status: "current", rebind_required: false, snapshot_only: true }) },
      createModelSwitchDialog: ({ onSelected }) => ({ open: onSelected, dispose() {} }), browserCommandId: () => "model-selection",
      navigate: () => {},
      document: { hidden: false, createTextNode: (text) => new Element("#text", "", text), addEventListener() {}, removeEventListener() {} },
      CONVERSATION_CLIENT_LIMITS: { maxPromptBytes: 32768, maxMessages: 200 }, chatStartersFromSettings, createChatStarterRow,
      uiState: {}, setupChatBridge: { take: () => null, peek: () => null },
      createWorkspaceTaskPermissions: () => ({ element: new Element("section"), update() {} }),
      createExecutionGrantPanel: () => ({ element: new Element("section"), banner: new Element("p"), checkUnlocked() {} }),
      createChatTokenVault: () => ({ element: new Element("section"), intercept: () => false, isOpen: () => false,
        openManual() {}, close() {}, dispose() {}, render() {}, draftChanged() {} }),
      conversationActivity: () => ({ panel: new Element("section"), render() {}, dispose() {} }),
      conversationTeamLabel: () => "", humanizeToken: (value) => value,
      conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts,
      decorateAvatar() {}, renderChatMarkdown() {}, renderChatArtifactActions() {}, formatNanosecondTime: () => "",
      elements: { connectionNotice: { hidden: true } }, requestAnimationFrame: (callback) => callback(),
      TextEncoder, Error, Date, setInterval: () => 1, clearInterval() {}, reportBrowserError: () => {}
    }
  );
  const cleanup = mount(handle, target, () => true, null);
  t.after(cleanup);
  const find = (predicate) => {
    const visit = (node) => predicate(node) ? node : node.children.map(visit).find(Boolean);
    const found = visit(target);
    assert.ok(found, "mounted control not found");
    return found;
  };
  find((n) => n.dataset.focusKey === "conversation.approval.review").click();
  await flush();
  const argumentsPanel = find((n) => n.className === "conversation-approval-arguments");
  const words = argumentsPanel.children.find((n) => n.className === "conversation-approval-changes");
  const exact = argumentsPanel.children.find((n) => n.tagName === "details");
  return {
    title: find((n) => n.className === "approval-tool-name").textContent,
    argumentsPanel, words,
    summary: words?.children[0].textContent,
    note: words?.children[1].textContent,
    ids: words?.children[2].children.map((n) => n.textContent),
    exact: JSON.parse(exact.children[1].textContent)
  };
}

test("retire_capsules approval card names one agent and its idle children in Request details", async (t) => {
  const payload = { action: "retire_capsules", capsule_ids: ["research"], include_descendants: true, command_id: "retire-1" };
  const shown = await retireCard(t, payload);
  assert.equal(shown.title, "Retire 1 agent and its idle children");
  assert.equal(shown.argumentsPanel.children[0].textContent, "Request details");
  assert.equal(shown.argumentsPanel.children[1], shown.words);
  assert.equal(shown.summary, "Retire 1 agent and its idle children");
  assert.match(shown.note, /permanent/);
  assert.match(shown.note, /history/);
  assert.deepEqual(shown.ids, ["research"]);
  assert.deepEqual(JSON.parse(shown.exact.payload_json), payload, "Exact arguments keep the full payload");
});

test("retire_capsules approval card covers several agents, default children and no children", async (t) => {
  const several = await retireCard(t, { action: "retire_capsules", capsule_ids: ["a", "b", "c"], command_id: "r" }, { serialized: false });
  assert.equal(several.summary, "Retire 3 agents and their idle children");
  assert.deepEqual(several.ids, ["a", "b", "c"]);
  assert.deepEqual(several.exact.payload.capsule_ids, ["a", "b", "c"]);
  const alone = await retireCard(t, { action: "retire_capsules", capsule_ids: ["a", "b"], include_descendants: false, command_id: "r" });
  assert.equal(alone.title, "Retire 2 agents");
  assert.equal(alone.summary, "Retire 2 agents");
});

test("retire_capsules approval card lists the first 8 agents as plain text and counts the rest", async (t) => {
  const ids = Array.from({ length: 11 }, (_, index) => `agent-${index}`);
  ids[0] = "<img src=x onerror=alert(1)>";
  const shown = await retireCard(t, { action: "retire_capsules", capsule_ids: ids, include_descendants: true, command_id: "r" });
  assert.equal(shown.summary, "Retire 11 agents and their idle children");
  assert.deepEqual(shown.ids, [...ids.slice(0, 8), "+3 more"]);
  const items = shown.words.children[2].children;
  assert.ok(items.every((item) => item.tagName === "li" && item.children.length === 0), "IDs are literal text nodes");
  assert.deepEqual(JSON.parse(shown.exact.payload_json).capsule_ids, ids);
});

test("other orchestrator actions keep their plain Request details", async (t) => {
  const shown = await retireCard(t, { action: "run_workflow", workflow_id: "workflow-one", run_id: "run-one" });
  assert.equal(shown.title, "application.orchestrators.manage");
  assert.equal(shown.words, undefined);
  assert.equal(shown.argumentsPanel.children[1].textContent, "Request preview. Open Exact arguments to inspect the original.");
});

// 3. Lifecycle control: "Retire agent & children".
class FakeNode {
  constructor(tagName) {
    this.tagName = tagName.toUpperCase(); this.className = ""; this.children = [];
    this.listeners = new Map(); this.attributes = new Map(); this._text = "";
    this._value = undefined; this.checked = false; this.disabled = false; this.dataset = {};
    this.classList = { add() {}, remove() {}, contains: () => false, toggle: () => false };
  }
  get value() {
    if (this.tagName === "SELECT") return this._value ?? this.children.find((c) => c.selected)?.value ?? this.children[0]?.value ?? "";
    return this._value ?? "";
  }
  set value(value) { this._value = String(value); }
  set textContent(value) { this._text = String(value ?? ""); this.children = []; }
  get textContent() { return this._text + this.children.map((item) => item?.textContent ?? "").join(""); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this._text = ""; this.children = [...items]; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  addEventListener(name, listener) { this.listeners.set(name, listener); }
  dispatchEvent(event) { this.listeners.get(event.type)?.(event); return true; }
}
function nodes(root, predicate, result = []) {
  if (predicate(root)) result.push(root);
  root.children.forEach((child) => { if (child instanceof FakeNode) nodes(child, predicate, result); });
  return result;
}
const projectionFor = (capsule) => ({
  capsule: { capsule_id: "research", name: "Research", status: "active", capsule_kind: "sub_orchestrator",
    project_ids: [], capability_ids: [], can_create_children: true, max_descendant_depth: 3, ...capsule },
  parent: { capsule_id: "rocko", name: "Rocko" }, children: [], goals: [], teams: [], grants: []
});
function withDocument(run) {
  const previous = globalThis.document;
  globalThis.document = { createElement: (tagName) => new FakeNode(tagName) };
  return Promise.resolve().then(run).finally(() => { globalThis.document = previous; });
}
const retireButton = (root) => nodes(root, (n) => n.tagName === "BUTTON" && n.textContent === "Retire agent & children")[0];

test("Retire agent & children appears for active sub-orchestrators only", () => withDocument(() => {
  const build = (capsule) => buildManageGovernanceControls({ governanceClient: {}, projection: projectionFor(capsule),
    makeIdentity: (prefix) => `${prefix}-one`, onCommitted() {}, notify() {}, reportError() {} });
  const active = build({});
  assert.ok(retireButton(active));
  assert.ok(nodes(active, (n) => n.tagName === "SUMMARY").some((n) => n.textContent === "Retire agent & children"));
  assert.ok(retireButton(build({ status: "completed" })), "a finished but unarchived agent can still be retired");
  assert.equal(retireButton(build({ capsule_kind: "master_orchestrator", capsule_id: "rocko" })), undefined);
  assert.equal(retireButton(build({ status: "archived" })), undefined);
  // The existing status form stays first and intact.
  const buttons = nodes(active, (n) => n.tagName === "BUTTON");
  assert.equal(buttons[0].textContent, "Review request");
  assert.equal(buttons[1].textContent, "Run reviewed request");
}));

test("Retire agent & children needs the exact agent ID, then submits once and refreshes", () => withDocument(async () => {
  const calls = []; const notices = []; let refreshed = 0;
  const root = buildManageGovernanceControls({
    governanceClient: new GovernanceClient({ invoke: async (path, options) => {
      calls.push([path, options.body]);
      return { schema_version: 1, retired: ["research", "child-a"], already_archived: ["child-b"], retired_count: 2,
        already_archived_count: 1, include_descendants: true, graph_revision: 7 };
    } }),
    projection: projectionFor({}), makeIdentity: (prefix) => `${prefix}-one`,
    onCommitted: async () => { refreshed += 1; }, notify: (text) => notices.push(text), reportError() {}
  });
  const retire = retireButton(root);
  const confirmation = nodes(root, (n) => n.attributes.get("aria-label") === "Retire confirmation")[0];
  const notice = nodes(root, (n) => n.tagName === "P" && n.attributes.get("role") === "status" && n.textContent.includes("retiring"))[0];
  assert.ok(confirmation && notice);
  assert.equal(retire.disabled, true);
  confirmation.value = "researc"; confirmation.dispatchEvent({ type: "input" });
  assert.equal(retire.disabled, true);
  await retire.listeners.get("click")();
  assert.equal(calls.length, 0, "a wrong confirmation sends nothing");
  confirmation.value = " research "; confirmation.dispatchEvent({ type: "input" });
  assert.equal(retire.disabled, false);
  await retire.listeners.get("click")();
  assert.deepEqual(calls, [["/orchestrators/actions",
    { action: "retire_capsules", capsule_ids: ["research"], include_descendants: true, command_id: "capsule-retire-one" }]]);
  assert.equal(notice.textContent, "Retired 2 agents (1 already archived).");
  assert.deepEqual(notices, ["Retired 2 agents (1 already archived)."]);
  assert.equal(refreshed, 1);
  assert.equal(retire.disabled, true);
  await retire.listeners.get("click")();
  assert.equal(calls.length, 1, "a finished retirement is not sent again");
}));

test("Retire agent & children reports a failure and lets the person try again", () => withDocument(async () => {
  let fail = true; const errors = []; const calls = [];
  const root = buildManageGovernanceControls({
    governanceClient: { manageOrchestrator: async (payload) => {
      calls.push(payload);
      if (fail) throw new Error("Agent has active work");
      return { retired_count: 1, already_archived_count: 0 };
    } },
    projection: projectionFor({}), makeIdentity: (prefix) => `${prefix}-one`,
    onCommitted() {}, notify() {}, reportError: (title, error) => errors.push([title, error.message])
  });
  const retire = retireButton(root);
  const confirmation = nodes(root, (n) => n.attributes.get("aria-label") === "Retire confirmation")[0];
  confirmation.value = "research"; confirmation.dispatchEvent({ type: "input" });
  await retire.listeners.get("click")();
  assert.deepEqual(errors, [["Retire this agent and its idle children", "Agent has active work"]]);
  assert.equal(retire.disabled, false);
  fail = false;
  await retire.listeners.get("click")();
  assert.equal(calls.length, 2);
  assert.ok(nodes(root, (n) => n.textContent === "Retired 1 agent.").length > 0);
}));
