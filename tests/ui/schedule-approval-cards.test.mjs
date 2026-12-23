import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { waitingApprovalLine } from "../../src/agent_rocko/ui/conversation-client.js";
import { createConversationRoutingPreflight } from "../../src/agent_rocko/ui/conversation-routing-preflight.js";
import { STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords } from "../../src/agent_rocko/ui/storage-panel.js";
import { accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest } from "../../src/agent_rocko/ui/connector-accounts.js";
import { chatStartersFromSettings, createChatStarterRow } from "../../src/agent_rocko/ui/chat-starters.js";
import { conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts } from "../../src/agent_rocko/ui/saved-chat-activity.js";

const flush = () => new Promise((resolve) => setImmediate(resolve));
const appSource = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");

function declaration(name) {
  const match = new RegExp(`^function ${name}\\(`, "m").exec(appSource);
  assert.ok(match, `missing shell function ${name}`);
  const end = appSource.indexOf("\n}", match.index);
  return appSource.slice(match.index, end + 2);
}

class Element {
  constructor(tagName, className = "", textContent = "") {
    Object.assign(this, {
      tagName, className, textContent, children: [], dataset: {}, attributes: {}, listeners: {},
      hidden: false, disabled: false, checked: false, open: false, value: "", scrollHeight: 0, scrollTop: 0, clientHeight: 0
    });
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

function allText(node) {
  if (!node) return "";
  return [node.textContent || "", ...(node.children || []).map(allText)].filter(Boolean).join("\n");
}

async function renderManageCard(payload) {
  const target = new Element("div");
  const handle = Object.freeze({ capsuleId: "rocko" });
  const invocation = {
    invocationId: "inv-sched-1",
    operationId: "op-1",
    roleId: "primary",
    toolId: "application.orchestrators.manage",
    toolVersion: "1.5.0",
    selectedSkillIds: [],
    arguments: { payload_json: JSON.stringify(payload) }
  };
  const state = {
    capsule: { capsuleId: "rocko", sessionId: "session-rocko", name: "Rocko" },
    phase: "waiting_approval",
    heldCard: null,
    retained: true,
    sendAllowed: false,
    stopAllowed: true,
    composerDraft: "",
    isolatedBuildDraft: null,
    reviewCandidateDraft: "",
    qualifySavedCandidateDraft: false,
    error: null,
    activeTurn: null,
    turns: [],
    remoteRequests: [],
    messageCount: 0,
    hasOlder: false,
    canLoadOlder: false
  };
  const client = {
    state: () => state,
    refresh: async () => state,
    pendingApproval: async () => ({
      invocation,
      invocationSha256: "a".repeat(64),
      definitionSha256: "b".repeat(64),
      catalogSha256: "c".repeat(64)
    }),
    subscribe: (_h, listener) => { listener(state); return () => {}; },
    watchActivity: () => () => {}
  };
  const mount = vm.runInNewContext(
    [
      "sameConversationTurns", "conversationInspector", "conversationMessage", "conversationTurn",
      "conversationPhaseLabel", "conversationPhaseTone", "mountConversationHandle"
    ].map(declaration).join("\n") + "\nmountConversationHandle",
    {
      conversationClient: client,
      element: (tag, css, text) => new Element(tag, css, text),
      createConversationRoutingPreflight,
      URLSearchParams,
      AbortController,
      restartCutTurn: () => false,
      waitingApprovalLine,
      STORAGE_APPLY_TOOL,
      storageApprovalTitle,
      storageApprovalWords,
      accountAccessApproval,
      githubRepositoryApproval,
      upstreamContributionApproval,
      upstreamPreviewRequest,
      applicationClient: {
        isUiOutdated: () => false,
        onUiOutdated: () => () => {},
        invoke: async (path) => path.includes("model_selection")
          ? null
          : ({ session_id: "session-rocko", status: "current", rebind_required: false, snapshot_only: true })
      },
      createModelSwitchDialog: ({ onSelected }) => ({ open: onSelected, dispose() {} }),
      browserCommandId: () => "cmd-1",
      navigate: () => {},
      document: { hidden: false, createTextNode: (text) => new Element("#text", "", text), addEventListener() {}, removeEventListener() {} },
      CONVERSATION_CLIENT_LIMITS: { maxPromptBytes: 32768, maxMessages: 200 },
      chatStartersFromSettings,
      createChatStarterRow,
      uiState: {},
      setupChatBridge: { take: () => null, peek: () => null },
      createWorkspaceTaskPermissions: () => ({ element: new Element("section"), update() {} }),
      createExecutionGrantPanel: () => ({ element: new Element("section"), banner: new Element("p"), checkUnlocked() {} }),
      createChatTokenVault: () => ({
        element: new Element("section"), intercept: () => false, isOpen: () => false,
        openManual() {}, close() {}, dispose() {}, render() {}, draftChanged() {}
      }),
      conversationActivity: () => ({ panel: new Element("section"), render() {}, dispose() {} }),
      conversationTeamLabel: () => "",
      humanizeToken: (value) => value,
      conversationModelMetadata,
      conversationSelectedModel,
      conversationWaitState,
      replyModelParts,
      decorateAvatar() {},
      renderChatMarkdown() {},
      renderChatArtifactActions() {},
      formatNanosecondTime: () => "",
      elements: { connectionNotice: { hidden: true } },
      requestAnimationFrame: (callback) => callback(),
      TextEncoder,
      Error,
      Date,
      setInterval: () => 1,
      clearInterval() {},
      reportBrowserError: () => {}
    }
  );
  const cleanup = mount(handle, target, () => true, null);
  try {
    const find = (predicate) => {
      const visit = (node) => predicate(node) ? node : node.children.map(visit).find(Boolean);
      const found = visit(target);
      assert.ok(found, "mounted control not found");
      return found;
    };
    find((n) => n.dataset.focusKey === "conversation.approval.review").click();
    await flush();
    return allText(target);
  } finally {
    cleanup();
  }
}

test("update_schedule approval card clearly states it modifies an existing schedule", async () => {
  const text = await renderManageCard({
    action: "update_schedule",
    schedule_id: "sched-autonomous-self-improvement-3h",
    enabled: true,
    interval_ns: 3 * 3600 * 1e9,
    body: "Use the new clean roster."
  });
  assert.match(text, /Update existing schedule sched-autonomous-self-improvement-3h/);
  assert.match(text, /Modifies an existing schedule — does not create a new one\./);
  assert.match(text, /Cadence: Every 3 hours/);
  assert.match(text, /Status: Enabled/);
});

test("create_schedule approval card clearly states it adds a new schedule", async () => {
  const text = await renderManageCard({
    action: "create_schedule",
    schedule_id: "sched-daily-check",
    owner_capsule_id: "rocko",
    enabled: true,
    interval_ns: 60 * 1e9
  });
  assert.match(text, /Create new schedule sched-daily-check/);
  assert.match(text, /Adds a new recurring schedule for rocko\./);
  assert.match(text, /Cadence: Every 1 minute/);
});

test("retire_capsules approval card shows request tag from command_id", async () => {
  const text = await renderManageCard({
    action: "retire_capsules",
    capsule_ids: ["sub-orq-website-github"],
    include_descendants: true,
    command_id: "retire-webgh-depth1-v1"
  });
  assert.match(text, /Retire 1 agent and its idle children/);
  assert.match(text, /Request tag: retire-webgh-depth1-v1/);
});
