import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import {createConversationRoutingPreflight} from "../../src/agent_rocko/ui/conversation-routing-preflight.js";
import {STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords} from "../../src/agent_rocko/ui/storage-panel.js";
import { accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest } from "../../src/agent_rocko/ui/connector-accounts.js";
import {waitingApprovalLine} from "../../src/agent_rocko/ui/conversation-client.js";
import {chatStartersFromSettings, createChatStarterRow} from "../../src/agent_rocko/ui/chat-starters.js";
import {createChatTokenVault} from "../../src/agent_rocko/ui/chat-token-vault.js";
import {conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts} from "../../src/agent_rocko/ui/saved-chat-activity.js";

// Use the existing shell-test pattern to mount the real conversation handlers.
const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function declaration(name) {
  const match = new RegExp(`^function ${name}\\(`, "m").exec(source);
  assert.ok(match, `missing shell function ${name}`);
  const end = source.indexOf("\n}", match.index);
  assert.ok(end > match.index);
  return source.slice(match.index, end + 2);
}

class Element {
  constructor(tagName, className = "", textContent = "") {
    Object.assign(this, { tagName, className, textContent, children: [], dataset: {},
      attributes: {}, listeners: {}, hidden: false, disabled: false, checked: false,
      open: false, value: "", scrollHeight: 0, scrollTop: 0, clientHeight: 0 });
    this.classList = { toggle() {} };
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  querySelector(selector) {
    const match = child => child.className.split(" ").includes(selector.slice(1));
    return this.children.find(match) || this.children.map(child => child.querySelector(selector)).find(Boolean);
  }
  showModal() { this.open = true; }
  close() { this.open = false; }
  // Constraint validation, as on real inputs (the preview-origins field uses it).
  checkValidity() { return true; }
  reportValidity() { return true; }
  setCustomValidity() {}
  focus() {}
  click() {
    assert.equal(this.disabled, false, "a disabled control cannot be clicked");
    this.listeners.click();
  }
}

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}
const settle = () => new Promise(resolve => setImmediate(resolve));
const handle = Object.freeze({ capsuleId: "owner" });
const savedReview = Object.freeze({ requestId: "saved-request", invocationId: "saved-pause", alreadyApproved: true });
const requiredReview = Object.freeze({
  invocation: {
    invocationId: "saved-pause", operationId: "operation-one", roleId: "primary",
    toolId: "application.orchestrators.manage", toolVersion: "1.5.0",
    selectedSkillIds: [], arguments: { payload_json: '{"action":"run_workflow","workflow_id":"workflow-one","run_id":"run-one"}' }
  },
  invocationSha256: "a".repeat(64), definitionSha256: "b".repeat(64), catalogSha256: "c".repeat(64)
});

function harness({ pendingApproval, approve, resumeApproved, clock = null,
  modelSelection = null,
  vaultConnect = null, starters = [],
  connectorStatus = async () => ({providers: [{provider: "github", title: "GitHub"}]}),
  routingStatus = async () => ({session_id:"session-owner",status:"current",rebind_required:false,snapshot_only:true}) } = {}) {
  const target = new Element("div");
  const calls = [], routingCalls = [];
  const visibilityListeners = new Set();
  let state = {
    capsule: { capsuleId: "owner", sessionId: "session-owner", name: "Owner" }, phase: "waiting_approval",
    retained: true, sendAllowed: false, stopAllowed: true,
    composerDraft: "unsent draft", isolatedBuildDraft: null, reviewCandidateDraft: "",
    qualifySavedCandidateDraft: false, error: null, activeTurn: null,
    turns: [], remoteRequests: [], messageCount: 0, hasOlder: false, canLoadOlder: false
  };
  let subscriber;
  const client = {
    state: exactHandle => { assert.equal(exactHandle, handle); return state; },
    refresh: async () => state,
    setDraft: (_handle, draft) => { state = {...state, composerDraft: draft}; },
    send: async (_handle, prompt) => { calls.push({method: "send", prompt}); },
    pendingApproval: exactHandle => {
      assert.equal(exactHandle, handle); calls.push({ method: "pendingApproval" });
      return pendingApproval();
    },
    approve: (exactHandle, selection) => {
      assert.equal(exactHandle, handle); calls.push({ method: "approve", selection });
      return approve(selection);
    },
    resumeApproved: (exactHandle, selection) => {
      assert.equal(exactHandle, handle); calls.push({ method: "resumeApproved", selection });
      return resumeApproved(selection);
    },
    subscribe: (_handle, listener) => { subscriber = listener; listener(state); return () => {}; },
    watchActivity: () => () => {}
  };
  const mount = vm.runInNewContext(
    ["sameConversationTurns", "conversationInspector", "conversationMessage", "conversationTurn",
      "conversationPhaseLabel", "mountConversationHandle"].map(declaration).join("\n")
      + "\nmountConversationHandle",
    {
      conversationClient: client, element: (tag, css, text) => new Element(tag, css, text),
      createConversationRoutingPreflight, URLSearchParams, AbortController,
      // storage-engine rework: app.js imports these; the mounted card reads them from its module scope.
      restartCutTurn: () => false, waitingApprovalLine, STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords,
      accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest,
      applicationClient: {isUiOutdated: () => false, onUiOutdated: () => () => {}, invoke: (...args) => {
        if (args[0].includes("action=model_selection")) return Promise.resolve(modelSelection);
        if (args[0] === "/connectors/actions") {
          if (args[1].body.action === "connect_token") return vaultConnect();
          return connectorStatus(...args);
        }
        routingCalls.push(args); return routingStatus(...args);
      }},
      createModelSwitchDialog: ({onSelected}) => ({open: onSelected, dispose() {}}),
      browserCommandId: () => "model-selection",
      navigate: (...args) => calls.push({method:"navigate",args}),
      document: { hidden: false, createElement: tag => new Element(tag), createTextNode: text => new Element("#text", "", text),
        addEventListener(type, listener) { if (type === "visibilitychange") visibilityListeners.add(listener); },
        removeEventListener(type, listener) { visibilityListeners.delete(listener); } },
      CONVERSATION_CLIENT_LIMITS: { maxPromptBytes: 32768, maxMessages: 200 },
      chatStartersFromSettings, createChatStarterRow,
      uiState: {settingsSnapshot: {items: [{definition: {key: "general.first_chat_starters"}, effective_value: starters}]}},
      setupChatBridge: { take: () => null, peek: () => null },
      createWorkspaceTaskPermissions: () => ({ element: new Element("section"), update() {} }),
      createExecutionGrantPanel: () => ({ element: new Element("section"), banner: new Element("p"), checkUnlocked() {} }),
      createChatTokenVault,
      conversationActivity: () => ({ panel: new Element("section"), render() {}, dispose() {} }),
      conversationTeamLabel: () => "", humanizeToken: value => value,
      conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts,
      decorateAvatar() {}, renderChatMarkdown() {}, renderChatArtifactActions() {}, formatNanosecondTime: () => "",
      conversationPhaseTone: () => "info", elements: { connectionNotice: { hidden: true } },
      requestAnimationFrame: callback => callback(), TextEncoder, Error,
      Date: class extends Date { static now() { return clock?.now ?? Date.now(); } },
      setInterval: callback => { clock?.timers.add(callback); return callback; },
      clearInterval: callback => clock?.timers.delete(callback),
      reportBrowserError: (context, cause) => calls.push({ method: "reportedError", context, code: cause.code })
    }
  );
  const cleanup = mount(handle, target, () => true, null);
  function find(predicate) {
    const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean);
    const found = visit(target);
    assert.ok(found, "mounted control not found");
    return found;
  }
  return {
    calls, routingCalls, cleanup, find,
    reappear: () => visibilityListeners.forEach(listener => listener()),
    control: suffix => find(node => node.dataset.focusKey === `conversation.approval.${suffix}`),
    publish: changes => { state = { ...state, ...changes }; subscriber(state); }
  };
}

test("mounted chat blocks a stale starter click during vault save and offers Vault only during a turn", async t => {
  const slow = deferred();
  const h = harness({starters: ["Explore"], vaultConnect: () => slow.promise});
  t.after(h.cleanup);
  h.publish({phase: "ready", firstChatAvailable: true, sendAllowed: true});
  const staleStarter = h.find(node => node.textContent === "Explore");
  h.find(node => node.textContent === "Paste token").click();
  const target = h.find(node => node.dataset.vaultField === "target");
  target.value = "connector:github";
  target.listeners.change();
  h.find(node => node.dataset.vaultField === "token").value = "exampleSecret1234";
  h.publish({phase: "streaming", sendAllowed: false});
  assert.equal(h.find(node => node.textContent === "Vault & send").disabled, true);
  h.find(node => node.textContent === "Vault only").click();
  h.publish({phase: "ready", sendAllowed: true, firstChatAvailable: true});
  staleStarter.click();
  await settle();
  assert.deepEqual(h.calls.filter(call => call.method === "send"), []);
  slow.resolve({id: "connection", policy: {allow_read: false}});
  await settle();
  assert.equal(h.find(node => node.className === "chat-token-vault").hidden, true);
  assert.deepEqual(h.calls.filter(call => call.method === "send"), []);
});

test("the chat header follows selection and refresh while each reply keeps its starting route until dispatch", async t => {
  const providerId = "anthropic.claude-sdk";
  const modelSelection = {schema_version: 1, capsule_id: "owner", default_model: "opus",
    default_display_model: "claude-opus-5-5", default_provider_id: providerId, default_reasoning_effort: "high",
    routes: [{route_ref: "model-route:cli/claude", model: "claude-sonnet-5-5", provider_id: providerId, reasoning_effort: "medium"}]};
  const h = harness({modelSelection});
  t.after(h.cleanup);
  await settle();
  const header = h.find(node => node.className === "conversation-loaded-model");
  assert.equal(header.hidden, false);
  assert.equal(header.textContent, "Claude · Opus 5.5 · High");
  assert.equal(header.title, "claude-opus-5-5");
  modelSelection.selected_route_ref = "model-route:cli/claude";
  h.find(node => node.textContent === "Change model").click(); await settle();
  assert.equal(header.textContent, "Claude · Sonnet 5.5 · Medium");

  const activeTurn = {requestId: "one", prompt: "Hello", draft: "", observedModel: null};
  h.publish({phase: "streaming", activeTurn});
  const replyLine = () => h.find(node => node.className === "conversation-message assistant")
    .querySelector(".conversation-message-meta");
  assert.equal(replyLine().textContent, "Agent Rocko · Claude · Sonnet 5.5 · Reasoning: Medium · Responding");
  assert.equal(replyLine().title, "claude-sonnet-5-5");
  modelSelection.selected_route_ref = null;
  h.reappear(); await settle();
  assert.equal(header.textContent, "Claude · Opus 5.5 · High");
  h.publish({activeTurn: {...activeTurn, draft: "Hi"}});
  assert.equal(replyLine().textContent, "Agent Rocko · Claude · Sonnet 5.5 · Reasoning: Medium · Responding");

  const current = {kind: "model", status: "running", detail: JSON.stringify({requested_model: "sonnet",
    provider_id: providerId, reasoning_effort: "medium", reasoning_source: "configured"})};
  h.publish({activityTurns: [{requestId: "one", current}]});
  assert.equal(replyLine().textContent, "Agent Rocko · Claude · Sonnet · Reasoning: Medium · Responding");
  h.publish({activeTurn: {...activeTurn, draft: "Hi", observedModel: "claude-sonnet-5-5"}});
  assert.equal(replyLine().textContent, "Agent Rocko · Claude · Sonnet 5.5 · Reasoning: Medium · Responding");
  assert.equal(replyLine().title, "claude-sonnet-5-5");

  h.publish({phase: "ready", activeTurn: null, turns: [{requestId: "one", status: "completed",
    user: {content: "Hello"}, assistant: {content: "Hi"},
    result: {providerId, observedModel: "claude-sonnet-5-5", reasoningEffort: "medium", reasoningSource: "configured"}}]});
  assert.equal(replyLine().textContent, "Agent Rocko · Claude · Sonnet 5.5 · Reasoning: Medium");
  assert.equal(replyLine().title, "claude-sonnet-5-5");
  assert.equal(header.textContent, "Claude · Opus 5.5 · High");
});

test("mounted stale routing preserves draft/options, allows server checking and clears after refresh", async t => {
  let stale=true;
  const h=harness({routingStatus:async()=>({session_id:"session-owner",snapshot_only:true,
    status:stale?"rebind_ready":"current",rebind_required:stale})});
  t.after(h.cleanup);
  h.publish({phase:"ready",sendAllowed:true,executionPolicyDraft:{mode:"full_auto",max_effects:8}});
  await settle();
  const draft=h.find(node=>node.tagName==="textarea");
  assert.equal(draft.value,"unsent draft");
  assert.equal(h.find(node=>node.tagName==="select"&&node.value==="full_auto").value,"full_auto");
  assert.equal(h.find(node=>node.textContent==="Send").disabled,false);
  assert.equal(h.find(node=>node.textContent==="Review routing").hidden,false);
  assert.ok(h.find(node=>node.tagName==="span"&&node.textContent.includes("routing updated")));
  assert.equal(h.routingCalls.length,1); assert.equal(h.routingCalls[0][1].method,"GET");
  h.find(node=>node.textContent==="Review routing").click();
  assert.equal(h.calls.at(-1).method,"navigate");
  assert.deepEqual(Array.from(h.calls.at(-1).args),["chat","manage"]);
  stale=false; h.find(node=>node.textContent==="Refresh").click(); await settle();
  assert.equal(h.routingCalls.length,2);
  assert.equal(h.find(node=>node.textContent==="Review routing").hidden,true);
  assert.equal(h.find(node=>node.className==="inline-notice creator-actions").hidden,true);
  assert.equal(draft.value,"unsent draft");
  assert.equal(h.find(node=>node.tagName==="select"&&node.value==="full_auto").value,"full_auto");
  assert.equal(h.find(node=>node.textContent==="Send").disabled,false);
});

test("mounted saved-approval continuation uses the exact paused request without granting again", async t => {
  const resumed = deferred();
  const h = harness({ pendingApproval: async () => savedReview,
    approve: () => { throw new Error("saved approval must not be granted again"); },
    resumeApproved: () => resumed.promise });
  t.after(h.cleanup);
  h.control("review").click();
  await settle();
  const dialog = h.find(node => node.tagName === "dialog");
  const confirm = h.control("confirm");
  const button = h.control("approve");
  assert.equal(dialog.open, true);
  assert.equal(h.find(node => node.className === "conversation-approval-confirm").hidden, true);
  assert.equal(confirm.checked, false, "saved authorization requires no new confirmation");
  assert.equal(button.hidden, false);
  assert.equal(button.disabled, false);
  assert.equal(button.textContent, "Continue approved request");
  button.click();
  assert.equal(button.disabled, true, "continuation is claimed synchronously");
  assert.equal(button.textContent, "Continuing saved request...");
  // A second event must not submit again, even before the promise settles.
  button.listeners.click();
  assert.deepEqual(JSON.parse(JSON.stringify(h.calls.filter(call => call.method === "resumeApproved"))), [
    { method: "resumeApproved", selection: { requestId: "saved-request", invocationId: "saved-pause" } }
  ]);
  assert.equal(h.calls.some(call => call.method === "approve"), false);
  h.publish({ phase: "ready", sendAllowed: true, stopAllowed: false });
  resumed.resolve();
  await settle();
  assert.equal(dialog.open, false);
  assert.equal(button.hidden, true);
  assert.equal(h.control("review").textContent, "Review request");
  assert.equal(h.find(node => node.dataset.focusKey === "conversation.prompt").value, "unsent draft");
});

test("mounted stale approval resets its review and clears the error before exact saved continuation", async t => {
  let reviews = 0;
  const h = harness({ pendingApproval: async () => ++reviews === 1 ? requiredReview : savedReview,
    approve: async () => { const error = new Error("Authorization was already saved; review again");
      error.code = "conversation.approval_already_saved"; throw error; },
    resumeApproved: async () => {} });
  t.after(h.cleanup);
  h.control("review").click();
  await settle();
  const button = h.control("approve");
  const confirm = h.control("confirm");
  confirm.checked = true;
  confirm.listeners.change();
  button.click();
  await settle();
  const dialog = h.find(node => node.tagName === "dialog");
  const error = h.find(node => node.id === "conversation-error");
  assert.equal(dialog.open, false);
  assert.equal(button.hidden, true);
  assert.equal(button.disabled, true);
  assert.equal(confirm.checked, false);
  assert.equal(h.control("review").textContent, "Review request");
  assert.equal(error.hidden, false);
  assert.match(error.textContent, /already saved/);
  assert.equal(h.calls.filter(call => call.method === "resumeApproved").length, 0,
    "the stale grant submission must not implicitly resume");
  h.control("review").click();
  await settle();
  assert.equal(dialog.open, true);
  assert.equal(error.hidden, true);
  assert.equal(error.textContent, "");
  assert.equal(error.dataset.local, undefined);
  assert.equal(h.find(node => node.className === "conversation-approval-confirm").hidden, true);
  assert.equal(button.textContent, "Continue approved request");
  button.click();
  await settle();
  assert.deepEqual(JSON.parse(JSON.stringify(h.calls.filter(call => call.method === "approve"))), [
    { method: "approve", selection: { invocationId: "saved-pause", expectedInvocationSha256: "a".repeat(64) } }
  ]);
  assert.deepEqual(JSON.parse(JSON.stringify(h.calls.filter(call => call.method === "resumeApproved"))), [
    { method: "resumeApproved", selection: { requestId: "saved-request", invocationId: "saved-pause" } }
  ]);
});

test("approval countdown expires locally without granting and releases its timer", async t => {
  const clock = { now: 1000, timers: new Set() };
  const h = harness({ clock, pendingApproval: async () => ({ ...requiredReview, deadlineAtMs: 2000 }),
    approve: () => { throw new Error("expired approval must not be granted"); },
    resumeApproved: () => { throw new Error("expired approval must not continue"); } });
  t.after(h.cleanup);
  h.control("review").click();
  await settle();
  const confirm = h.control("confirm");
  confirm.checked = true;
  confirm.listeners.change();
  assert.equal(h.control("approve").disabled, false);
  assert.equal(clock.timers.size, 1);
  clock.now = 2000;
  for (const tick of [...clock.timers]) tick();
  assert.equal(h.control("approve").disabled, true);
  confirm.listeners.change();
  assert.equal(h.control("approve").disabled, true);
  assert.equal(clock.timers.size, 0);
  assert.ok(h.find(node => node.textContent.includes("Stop this response, then send a new request")));
  assert.equal(h.calls.filter(c => ["approve", "resumeApproved"].includes(c.method)).length, 0);
  const second = harness({ clock, pendingApproval: async () => ({ ...savedReview, deadlineAtMs: 5000 }),
    approve: () => {}, resumeApproved: () => {} });
  second.control("review").click();
  await settle();
  assert.equal(clock.timers.size, 1);
  second.cleanup();
  assert.equal(clock.timers.size, 0);
});

test("a failed review does not leave a retry label on the next turn", async t => {
  let count = 0;
  const h = harness({ pendingApproval: async () => {
    if (++count === 1) throw new Error("This turn expired");
    return requiredReview;
  }, approve: async () => {}, resumeApproved: async () => {} });
  t.after(h.cleanup);
  h.control("review").click();
  await settle();
  assert.equal(h.control("review").textContent, "Retry exact review");
  h.publish({ phase: "ready", sendAllowed: true, stopAllowed: false });
  h.publish({ phase: "waiting_approval", sendAllowed: false, stopAllowed: true });
  assert.equal(h.control("review").textContent, "Review request");
  h.control("review").click();
  await settle();
  assert.equal(h.control("approve").hidden, false);
  assert.equal(h.control("confirm").checked, false);
  assert.equal(h.control("approve").disabled, true, "the new request still needs fresh confirmation");
});

// storage-engine rework (finding 1): a cleanup's card shows the server's numbers whether the request came as
// payload_json or as the current schema's payload object, and says plainly when they cannot be shown.
const PLAN_ID = "storage-plan-" + "a".repeat(32), HASH = "b".repeat(64);
function cleanupReview(args) {
  return { ...requiredReview, invocation: { ...requiredReview.invocation, toolId: STORAGE_APPLY_TOOL, arguments: args } };
}
async function cleanupCard(args, answer) {
  const h = harness({ pendingApproval: async () => cleanupReview(args), approve: async () => {}, resumeApproved: async () => {},
    routingStatus: async (path, options) => path === "/storage/actions" ? answer(options.body)
      : ({session_id:"session-owner",status:"current",rebind_required:false,snapshot_only:true}) });
  h.control("review").click();
  for (let i = 0; i < 5; i += 1) await settle();
  const card = h.find(node => node.className === "conversation-approval-changes");
  h.cleanup();
  return { text: card.children.map(child => child.textContent).join(""), title: h.find(node => node.className === "approval-tool-name").textContent, h };
}
const kept = body => ({ plan: { plan_id: body.plan_id, review_sha256: HASH,
  card_words: "Remove 3 items (3.0 MB): Generated images: 2 items, 2.0 MB; Your uploads and imports (removed only when you ask): 1 items, 1.0 MB. This includes your own uploaded files." } });

test("a cleanup card shows the plan's numbers from payload_json and from a payload object", async () => {
  for (const args of [{ payload_json: JSON.stringify({ action: "apply", plan_id: PLAN_ID, review_sha256: HASH }) },
    { payload: { action: "apply", plan_id: PLAN_ID, review_sha256: HASH } }]) {
    const { text, title, h } = await cleanupCard(args, kept);
    assert.equal(title, "Clean up storage");
    assert.match(text, /Remove 3 items \(3\.0 MB\): Generated images: 2 items.*This includes your own uploaded files\./);
    assert.deepEqual(h.routingCalls.filter(([path]) => path === "/storage/actions").map(([, o]) => o.body),
      [{ action: "status", plan_id: PLAN_ID }]);
  }
});

test("a cleanup card says plainly when the plan cannot be shown", async () => {
  const cases = [
    [{ payload: { action: "apply" } }, kept, /names no valid plan and hash/],
    [{ payload: { action: "apply", plan_id: PLAN_ID, review_sha256: HASH } }, () => ({ plan: null }), /no longer kept.*would be refused/],
    [{ payload: { action: "apply", plan_id: PLAN_ID, review_sha256: "c".repeat(64) } }, kept, /hash does not match its plan/],
    [{ payload_json: JSON.stringify({ action: "apply", plan_id: PLAN_ID, review_sha256: HASH }) },
      () => { throw new Error("offline"); }, /could not be read from Agent Rocko/]];
  for (const [args, answer, words] of cases) {
    const { text } = await cleanupCard(args, answer);
    assert.match(text, words);
    assert.doesNotMatch(text, /Reading what this cleanup removes/);
  }
});

// Giving disk space back to Windows: the same effect tool; its card says what is asked, the time and the warnings.
test("a shrink card names the disks, the minutes and the warnings", async () => {
  const rows = () => ({ disks: [{ disk: "models", name: "Model disk", can_come_back_bytes: 22 * 1024 ** 3, minutes: 60 }] });
  const { text, title, h } = await cleanupCard({ payload: { action: "shrink", disks: ["models"], restart: false } }, rows);
  assert.equal(title, "Give disk space back to Windows");
  assert.match(text, /Model disk: about 24 GB comes back, about 60 minutes and it can take longer\. In all, about 60 minutes and it can take longer/);
  assert.match(text, /cannot be started until it ends.*cannot be stopped halfway.*Do not unplug the drive.*safety copy/);
  assert.deepEqual(h.routingCalls.filter(([path]) => path === "/storage/actions").map(([, o]) => o.body), [{ action: "shrink_status" }]);
  const cancel = await cleanupCard({ payload_json: JSON.stringify({ action: "shrink", cancel: true }) }, rows);
  assert.match(cancel.text, /Withdraw the request/);
  const unknown = await cleanupCard({ payload: { action: "shrink", disks: ["c:"] } }, rows);
  assert.match(unknown.text, /names no disk Agent Rocko knows/);
  const offline = await cleanupCard({ payload: { action: "shrink", disks: ["models"] } }, () => { throw new Error("offline"); });
  assert.match(offline.text, /Model disk: how much comes back is not known yet, time not known yet\..*not known yet/);
});

test("model removal approval waits for every file, total and reference from the matching review", async t => {
  const payload = {action: "remove", binding: {kind: "product_artifact", artifact_id: "sha256:" + HASH},
    receipt_id: HASH, review_sha256: HASH, also_remove_references: true};
  for (const stale of [false, true]) {
    const read = deferred();
    const invocation = {...requiredReview.invocation, toolId: "application.models.hub.remove",
      arguments: stale ? {payload_json: JSON.stringify(payload)} : {payload}};
    const h = harness({pendingApproval: async () => ({...requiredReview, invocation}), approve: async () => {},
      routingStatus: async (path, options) => {
        if (path !== "/models/hub") return {status:"current",session_id:"session-owner"};
        assert.deepEqual(JSON.parse(JSON.stringify(options.body)), {action: "remove_review", binding: payload.binding, receipt_id: HASH});
        return read.promise;
      }});
    t.after(h.cleanup);
    h.control("review").click();
    await settle();
    const confirm = h.control("confirm"), approve = h.control("approve");
    assert.ok(confirm.disabled && approve.disabled);
    confirm.checked = true;
    approve.listeners.click();
    assert.equal(h.calls.some(c => c.method === "approve"), false);
    confirm.checked = false;
    read.resolve({review_sha256: stale ? "c".repeat(64) : HASH, model: {size_bytes: 30},
      files: [{filename:"first.gguf",size_bytes:10},{filename:"second.gguf",size_bytes:20}],
      references:[{kind:"local setup",name:"My setup"},{kind:"Comfy binding",name:"My link"}], blockers:[]});
    await settle();
    if (stale) {
      assert.ok(confirm.disabled && approve.disabled);
      assert.ok(h.find(n => n.textContent.includes("could not be verified")));
    } else {
      for (const text of ["first.gguf (10 bytes)", "second.gguf (20 bytes)", "Total size: 30 bytes.",
        "local setup My setup", "Comfy binding My link"]) assert.ok(h.find(n => n.textContent === text));
      assert.equal(confirm.disabled, false);
      confirm.checked = true;
      confirm.listeners.change();
      approve.click();
      assert.equal(h.calls.filter(c => c.method === "approve").length, 1);
    }
  }
});

test("the account approval card fetches live policy without blocking and renders account text literally", async () => {
  const args = { payload: { action: "account_access", connection_id: "conn-1", expected_policy_sha256: HASH,
    enable_for_self: true, github_repositories: ["aivrar/my-repo"] } };
  let resolveStatus;
  const status = new Promise(resolve => { resolveStatus = resolve; });
  const requests = [];
  const h = harness({ pendingApproval: async () => ({ ...requiredReview, invocation: { ...requiredReview.invocation,
    toolId: "application.connectors.invoke.effects", arguments: args } }), approve: async () => {}, resumeApproved: async () => {},
    connectorStatus: (path, options) => { requests.push([path, options.method, options.body.action, options.readOnly]); return status; } });
  h.control("review").click();
  for (let i = 0; i < 5; i += 1) await settle();
  const card = h.find(node => node.className === "conversation-approval-changes");
  assert.equal(h.find(node => node.className === "approval-tool-name").textContent, "Change connected account access");
  const words = node => [node.textContent, ...node.children.map(words)].join("|");
  assert.ok(words(card).includes("Loading current account permissions"));
  assert.deepEqual(requests, [["/connectors/actions", "POST", "status", true]]);
  resolveStatus({providers: [{provider: "github", title: "GitHub"}], connections: [{id: "conn-1", provider: "github",
    account_label: "<img src=x onerror=alert(1)>", policy_sha256: HASH,
    policy: {allow_read: true, allow_write: true, allow_destructive: true, agent_access: {allow_public_posts: false}}}]});
  await settle();
  for (const line of ["Enable this agent", "Account: GitHub (<img src=x onerror=alert(1)>)", "Agent: Owner (capsule/owner)",
    "Write: allowed", "Destructive (merge, delete): allowed", "Allowed GitHub repositories: aivrar/my-repo"]) {
    assert.ok(words(card).includes(line), line);
  }
  h.cleanup();
});

test("an unavailable account status leaves a truthful approval preview", async () => {
  const h = harness({pendingApproval: async () => ({...requiredReview, invocation: {...requiredReview.invocation,
    toolId: "application.connectors.invoke.effects", arguments: {payload: {action: "account_access", connection_id: "conn-2"}}}}),
    connectorStatus: async () => { throw new Error("status unavailable"); }});
  h.control("review").click();
  for (let i = 0; i < 5; i += 1) await settle();
  for (const line of ["Account: conn-2", "Could not load current account permissions", "Write: unknown"]) {
    assert.ok(h.find(node => node.textContent === line), line);
  }
  h.cleanup();
});

test("an upstream preference change card says the requested mode, repository, branch and checks", async () => {
  const requests = [];
  const h = harness({ pendingApproval: async () => ({ ...requiredReview, invocation: { ...requiredReview.invocation,
    toolId: "application.connectors.invoke.effects", arguments: { payload_json: JSON.stringify({
      action: "set_upstream_contribution_preferences", mode: "auto_ready", upstream_repository: "<b>me</b>/AgentRocko",
      upstream_base_branch: "develop", dedupe_open_prs: false, include_verification_evidence: true }) } } }),
    connectorStatus: async (path, options) => { requests.push(options.body.action); return {}; } });
  h.control("review").click();
  for (let i = 0; i < 5; i += 1) await settle();
  assert.equal(h.find(node => node.className === "approval-tool-name").textContent, "Change upstream bug-fix PR preferences");
  for (const line of ["Mode: Auto-open Ready PR", "Upstream repository: <b>me</b>/AgentRocko", "Base branch: develop",
    "Skip duplicate open PRs: no", "Include verification evidence: yes",
    "Verified fixes can open pull requests without a separate card when GitHub permissions and task authorization allow it."]) {
    assert.ok(h.find(node => node.textContent === line), line);
  }
  assert.deepEqual(requests, [], "a preference change needs no preview read");
  h.cleanup();
});

const PLAN_HASH = "f".repeat(64);
for (const [outcome, response, message] of [
  ["off", { disabled: true, mode: "off" }, "Upstream contributions are turned off in Settings."],
  ["error", new Error("offline"), "The preview could not be produced (offline)."],
  ["checked", { mode: "ask", plan_hash: PLAN_HASH, upstream_repository: "aivrar/AgentRocko",
    upstream_base_branch: "main", draft: true, title: "[ar-fix] Fix foo",
    files: ["src/agent_rocko/foo.py"], verification_summary: "3 passed" }, "Target repository: aivrar/AgentRocko"]
]) {
  test(`an upstream contribution card gates approval on the ${outcome} preview`, async (t) => {
    const read = deferred();
    const content = "private source body";
    const payload = { action: "github.contribute_upstream_fix",
      arguments: { title: "Fix foo", files: [{ path: "src/agent_rocko/foo.py", content }] } };
    const h = harness({ pendingApproval: async () => ({ ...requiredReview, invocation: { ...requiredReview.invocation,
      toolId: "application.connectors.invoke.effects", arguments: { payload_json: JSON.stringify(payload) } } }),
      approve: async () => {},
      connectorStatus: async () => {
        const preview = await read.promise;
        if (preview instanceof Error) throw preview;
        return preview;
      } });
    t.after(h.cleanup);
    h.control("review").click();
    await settle();
    const confirm = h.control("confirm"), approve = h.control("approve");
    const assertBlocked = () => {
      assert.equal(confirm.disabled, true);
      confirm.checked = true;
      confirm.listeners.change();
      assert.equal(approve.disabled, true);
      approve.listeners.click();
      assert.equal(h.calls.some(call => call.method === "approve"), false);
    };
    assertBlocked();
    assert.ok(h.find(node => node.textContent === "Checking the file allowlist and scanning for secrets…"));
    const args = h.find(node => node.className === "conversation-approval-arguments");
    assert.equal(args.children[0].textContent, "File contents are omitted from this card.");
    assert.ok(!JSON.stringify(args).includes(content));

    read.resolve(response);
    await settle();
    assert.ok(h.find(node => node.textContent === message));
    if (outcome !== "checked") {
      assertBlocked();
      return;
    }
    assert.equal(confirm.disabled, false);
    assert.equal(confirm.checked, false);
    assert.equal(approve.disabled, true);
    confirm.checked = true;
    confirm.listeners.change();
    approve.click();
    assert.deepEqual(JSON.parse(JSON.stringify(h.calls.filter(call => call.method === "approve"))), [
      { method: "approve", selection: { invocationId: "saved-pause",
        expectedInvocationSha256: requiredReview.invocationSha256, expectedPlanHash: PLAN_HASH } }
    ]);
    await settle();
  });
}
