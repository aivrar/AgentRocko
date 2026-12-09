import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { ConversationClient, waitingApprovalLine } from "../../src/agent_rocko/ui/conversation-client.js";
import { createConversationRoutingPreflight } from "../../src/agent_rocko/ui/conversation-routing-preflight.js";
import { STORAGE_APPLY_TOOL, storageApprovalTitle, storageApprovalWords } from "../../src/agent_rocko/ui/storage-panel.js";
import { accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest } from "../../src/agent_rocko/ui/connector-accounts.js";
import { chatStartersFromSettings, createChatStarterRow } from "../../src/agent_rocko/ui/chat-starters.js";
import { conversationModelMetadata, conversationSelectedModel, conversationWaitState, replyModelParts } from "../../src/agent_rocko/ui/saved-chat-activity.js";

const flush = () => new Promise((resolve) => setImmediate(resolve));
const HEAD = "a".repeat(64);
const SHA = "b".repeat(64);
const PLAN_HASH = "f".repeat(64);
const INVOCATION = Object.freeze({
  schema_version: "1.0.0",
  invocation_id: "inv-held-1",
  operation_id: "op-held-1",
  workload_id: "w-held-1",
  workload_attempt: 1,
  tool_id: "application.connectors.invoke.effects",
  tool_version: "1.0.0",
  role_id: "primary",
  selected_skill_ids: [],
  arguments: { payload: { action: "github.contribute_upstream_fix",
    arguments: { title: "Fix foo", files: [{ path: "src/agent_rocko/foo.py", content: "VALUE = 2\n" }] } } },
  created_at_ns: 1,
  lease_id: "lease-1",
  fencing_token: 1,
  routing_receipt_sha256: "c".repeat(64)
});

function timers() {
  let next = 0;
  const pending = new Map();
  return {
    pending,
    set(fn, delay) { const id = ++next; pending.set(id, { fn, delay }); return id; },
    clear(id) { pending.delete(id); },
    async fire() {
      assert.equal(pending.size, 1, "expected one scheduled timer");
      const [id, item] = pending.entries().next().value;
      pending.delete(id);
      item.fn();
      await flush();
      return item.delay;
    }
  };
}

function remoteClientFixture() {
  const clock = timers();
  const posts = [];
  const snapshots = [];
  const state = {
    activity: {
      schema_version: 2,
      capsule_id: "rocko",
      session_id: "session-rocko",
      stream_sequence: 3,
      active_requests: [{ request_id: "remote-1", status: "working" }],
      delegated_work: { state: "available", workflows: [] }
    },
    transcript: {
      schema_version: 1,
      capsule_id: "rocko",
      session_id: "session-rocko",
      stream_sequence: 3,
      stream_head_sha256: HEAD,
      turns: [{
        request_id: "remote-1",
        first_sequence: 1,
        last_sequence: 3,
        submitted_at_ns: 1,
        status: "accepted",
        user: { sequence: 1, occurred_at_ns: 1, content: "Check models" },
        assistant: null,
        result: null,
        pause: null,
        failure: null
      }],
      has_older: false,
      older_before_sequence: null,
      has_newer: false,
      newer_after_sequence: null
    },
    postHandler: null
  };
  const client = new ConversationClient({
    applicationClient: {
      async invoke(path, options) {
        if (options?.method === "POST") {
          posts.push({ path, body: options.body });
          return state.postHandler(options.body);
        }
        const url = new URL(path, "http://fixture.invalid");
        const action = url.searchParams.get("action");
        if (action === "chat_work_activity") return structuredClone(state.activity);
        if (action === "transcript") return structuredClone(state.transcript);
        throw new Error(`unexpected GET ${path}`);
      },
      stream() { throw new Error("remote tab must not open a stream"); }
    },
    orchestratorClient: {
      resolveCapsule: async (id) => ({
        capsuleId: id,
        sessionId: `session-${id}`,
        capsuleKind: "master_orchestrator",
        status: "active",
        revision: 1,
        name: "Rocko",
        projectIds: []
      })
    },
    setTimeoutImpl: clock.set,
    clearTimeoutImpl: clock.clear
  });
  return { client, clock, posts, snapshots, state };
}

test("refreshed or second tab detects held card via _pollActivity, answers it, and clears heldCard", async () => {
  const f = remoteClientFixture();
  let unwatch = () => {};
  let unsub = () => {};
  try {
    const handle = await f.client.open("rocko");
    unsub = f.client.subscribe(handle, (snap) => { f.snapshots.push(snap); });
    unwatch = f.client.watchActivity(handle);

    // 1. Initial poll: working request, no held card yet.
    await f.clock.fire();
    assert.equal(handle.activeTurn, null);
    assert.equal(handle.heldCard, null);
    assert.equal(f.client.state(handle).heldCard, null);
    assert.equal(f.client.state(handle).phase, "working");

    // 2. Poll transitions to card: "held" with unchanged stream_sequence -> immediate publish sets heldCard.
    const countBeforeTransition = f.snapshots.length;
    f.state.activity.active_requests = [{ request_id: "remote-1", status: "working", card: "held" }];
    await f.clock.fire();
    assert.ok(f.snapshots.length > countBeforeTransition, "transition to held must publish immediately");
    assert.equal(handle.heldCard, "remote-1");
    assert.equal(f.client.state(handle).heldCard, "remote-1");
    assert.equal(f.snapshots.at(-1).heldCard, "remote-1");

    // 3. Review and approve from the refreshed/second tab clears heldCard immediately without resuming.
    f.state.postHandler = async (body) => {
      if (body.action === "pending") {
        return {
          operation_id: "op-held-1",
          pending: [{
            schema_version: "1.0.0",
            invocation: INVOCATION,
            invocation_sha256: SHA,
            definition_sha256: "d".repeat(64),
            catalog_sha256: "e".repeat(64),
            requested_at_ns: 1,
            request_event_hash: "f".repeat(64)
          }]
        };
      }
      if (body.action === "approve") {
        return {
          approval: {
            schema_version: "1.0.0",
            approval_id: "app-1",
            invocation_sha256: SHA,
            approved_by: "user",
            granted_at_ns: 2,
            expires_at_ns: 3,
            expected_plan_hash: PLAN_HASH
          },
          invocation: INVOCATION,
          invocation_sha256: SHA,
          resume_required: false
        };
      }
      if (body.action === "decline") {
        return {
          receipt: { status: "failed", error_code: "approval_declined" },
          invocation: INVOCATION,
          invocation_sha256: SHA,
          resume_required: false
        };
      }
      throw new Error(`unexpected POST action ${body.action}`);
    };

    const review = await f.client.heldApproval(handle);
    assert.equal(review.held, true);
    assert.equal(review.requestId, "remote-1");
    assert.equal(review.invocation.invocationId, "inv-held-1");

    const afterApprove = await f.client.approveHeld(handle, {
      invocationId: "inv-held-1",
      expectedInvocationSha256: SHA,
      expectedPlanHash: PLAN_HASH
    });
    assert.equal(handle.heldCard, null);
    assert.equal(afterApprove.heldCard, null);
    assert.equal(f.snapshots.at(-1).heldCard, null);
    assert.deepEqual(f.posts.map((p) => p.body.action), ["pending", "pending", "approve"]);
    assert.equal(f.posts[2].body.request_id, "remote-1");
    assert.equal(f.posts[2].body.expected_plan_hash, PLAN_HASH);
    await assert.rejects(f.client.heldApproval(handle), /no held approval/);

    // 4. Subsequent held card can be declined cleanly and clears heldCard.
    // Wave 14 (P2-2): the server clears the answered card first; only a card reported after that is a new one.
    f.posts.length = 0;
    f.state.activity.active_requests = [{ request_id: "remote-1", status: "working" }];
    await f.clock.fire();
    assert.equal(f.client.state(handle).heldCard, null);
    f.state.activity.active_requests = [{ request_id: "remote-1", status: "working", card: "held" }];
    await f.clock.fire();
    assert.equal(f.client.state(handle).heldCard, "remote-1");
    const afterDecline = await f.client.declineHeld(handle, {
      invocationId: "inv-held-1",
      expectedInvocationSha256: SHA
    });
    assert.equal(handle.heldCard, null);
    assert.equal(afterDecline.heldCard, null);
    assert.deepEqual(f.posts.map((p) => p.body.action), ["pending", "decline"]);

    // 5. Card cleared remotely (e.g. answered in another tab) resets heldCard on next poll.
    f.state.activity.active_requests = [{ request_id: "remote-1", status: "working" }];
    await f.clock.fire();
    f.state.activity.active_requests = [{ request_id: "remote-1", status: "working", card: "held" }];
    await f.clock.fire();
    assert.equal(f.client.state(handle).heldCard, "remote-1");
    f.state.activity.active_requests = [{ request_id: "remote-1", status: "working" }];
    await f.clock.fire();
    assert.equal(handle.heldCard, null);
    assert.equal(f.client.state(handle).heldCard, null);
  } finally {
    unwatch();
    unsub();
    f.client.disposeAll();
  }
});

const appSource = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function declaration(name) {
  const match = new RegExp(`^function ${name}\\(`, "m").exec(appSource);
  assert.ok(match, `missing shell function ${name}`);
  const end = appSource.indexOf("\n}", match.index);
  assert.ok(end > match.index);
  return appSource.slice(match.index, end + 2);
}

class Element {
  constructor(tagName, className = "", textContent = "") {
    Object.assign(this, {
      tagName, className, textContent, children: [], dataset: {},
      attributes: {}, listeners: {}, hidden: false, disabled: false, checked: false,
      open: false, value: "", scrollHeight: 0, scrollTop: 0, clientHeight: 0
    });
    this.classList = {
      toggle: (name, force) => {
        const parts = new Set(this.className.split(/\s+/).filter(Boolean));
        if (force === undefined ? !parts.has(name) : force) parts.add(name);
        else parts.delete(name);
        this.className = Array.from(parts).join(" ");
      }
    };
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
  click() {
    assert.equal(this.disabled, false, "a disabled control cannot be clicked");
    this.listeners.click();
  }
}

const HELD_FLEET_INVOCATION = Object.freeze({
  invocationId: "inv-held-1",
  operationId: "op-held-1",
  roleId: "primary",
  toolId: "application.models.fleet.effects",
  toolVersion: "1.0.0",
  selectedSkillIds: [],
  arguments: { action: "check" }
});
const heldRoutingInvoke = async (path) => path.includes("model_selection")
  ? null
  : ({ session_id: "session-owner", status: "current", rebind_required: false, snapshot_only: true });

// Mounts the real conversation handlers with one held card awaiting the person's answer.
function mountHeldConversation(t, { invocation = HELD_FLEET_INVOCATION, invoke = heldRoutingInvoke } = {}) {
  const target = new Element("div");
  const handle = Object.freeze({ capsuleId: "owner" });
  const calls = [];
  let subscriber;
  let state = {
    capsule: { capsuleId: "owner", sessionId: "session-owner", name: "Rocko" },
    phase: "working",
    heldCard: "r-1",
    retained: true,
    sendAllowed: false,
    stopAllowed: true,
    composerDraft: "",
    isolatedBuildDraft: null,
    reviewCandidateDraft: "",
    qualifySavedCandidateDraft: false,
    error: null,
    activeTurn: null,
    turns: [{
      requestId: "r-1",
      status: "accepted",
      submittedAtNs: 1,
      lastSequence: 1,
      user: { content: "Run check" },
      assistant: null,
      result: null,
      pause: null,
      failure: null
    }],
    remoteRequests: [{ request_id: "r-1", status: "working", card: "held" }],
    messageCount: 1,
    hasOlder: false,
    canLoadOlder: false
  };
  const client = {
    state: () => state,
    refresh: async () => state,
    heldApproval: async () => {
      calls.push("heldApproval");
      return {
        requestId: "r-1",
        held: true,
        invocation,
        invocationSha256: SHA,
        definitionSha256: "d".repeat(64),
        catalogSha256: "e".repeat(64)
      };
    },
    approveHeld: async (_h, selection) => {
      calls.push(["approveHeld", selection]);
      state = { ...state, heldCard: null, remoteRequests: [{ request_id: "r-1", status: "working" }] };
      subscriber(state);
      return state;
    },
    subscribe: (_h, listener) => { subscriber = listener; listener(state); return () => {}; },
    watchActivity: () => () => {}
  };
  const phaseLabel = vm.runInNewContext(
    `${declaration("conversationPhaseLabel")}\nconversationPhaseLabel`,
    { humanizeToken: (v) => v }
  );
  const phaseTone = vm.runInNewContext(
    `${declaration("conversationPhaseTone")}\nconversationPhaseTone`,
    {}
  );
  const mount = vm.runInNewContext(
    ["sameConversationTurns", "conversationInspector", "conversationMessage", "conversationTurn",
      "conversationPhaseLabel", "conversationPhaseTone", "mountConversationHandle"].map(declaration).join("\n")
      + "\nmountConversationHandle",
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
      accountAccessApproval, githubRepositoryApproval, upstreamContributionApproval, upstreamPreviewRequest,
      applicationClient: {
        isUiOutdated: () => false,
        onUiOutdated: () => () => {},
        invoke
      },
      createModelSwitchDialog: ({ onSelected }) => ({ open: onSelected, dispose() {} }),
      browserCommandId: () => "model-selection",
      navigate: () => {},
      document: {
        hidden: false,
        createTextNode: (text) => new Element("#text", "", text),
        addEventListener() {},
        removeEventListener() {}
      },
      CONVERSATION_CLIENT_LIMITS: { maxPromptBytes: 32768, maxMessages: 200 },
      chatStartersFromSettings,
      createChatStarterRow,
      uiState: {},
      setupChatBridge: { take: () => null, peek: () => null },
      createWorkspaceTaskPermissions: () => ({ element: new Element("section"), update() {} }),
      createExecutionGrantPanel: () => ({ element: new Element("section"), banner: new Element("p"), checkUnlocked() {} }),
      createChatTokenVault: () => ({ element: new Element("section"), intercept: () => false, isOpen: () => false,
        openManual() {}, close() {}, dispose() {}, render() {}, draftChanged() {} }),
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
  t.after(cleanup);
  const find = (predicate) => {
    const visit = (node) => predicate(node) ? node : node.children.map(visit).find(Boolean);
    return visit(target);
  };
  return { find, calls, phaseLabel, phaseTone };
}

test("mounted conversation UI shows Approval needed across chip, banner, turn status, and composer for heldCard", async (t) => {
  const { find, calls, phaseLabel, phaseTone } = mountHeldConversation(t);

  const approvalPanel = find((n) => n.className === "conversation-approval-panel");
  const chip = find((n) => n.className.startsWith("status-chip"));
  const truth = find((n) => n.className.startsWith("conversation-current-truth"));
  const help = find((n) => n.id === "conversation-composer-help");
  const turnState = find((n) => n.className.startsWith("conversation-turn-state"));

  assert.equal(approvalPanel.hidden, false);
  assert.equal(chip.className, "status-chip warning");
  assert.equal(chip.textContent, "Approval needed");
  assert.equal(chip.hidden, false);
  assert.equal(truth.hidden, false);
  assert.equal(truth.className, "conversation-current-truth waiting_approval");
  assert.match(truth.children[0].textContent, /Review the tool request to continue/);
  // Wave 14 (P2-1): Send waits for the held card's answer, and the line by Send says so.
  assert.equal(help.textContent, "Answer the waiting approval request before sending.");
  assert.equal(turnState.className, "conversation-turn-state warning");
  assert.equal(turnState.children[0].textContent, "Approval needed");

  // Approving held card via the panel clears the held-approval state back to Working.
  find((n) => n.dataset.focusKey === "conversation.approval.review").click();
  await flush();
  const confirm = find((n) => n.dataset.focusKey === "conversation.approval.confirm");
  confirm.checked = true;
  confirm.listeners.change();
  find((n) => n.dataset.focusKey === "conversation.approval.approve").click();
  await flush();

  assert.equal(calls[0], "heldApproval");
  assert.equal(calls[1][0], "approveHeld");
  assert.equal(approvalPanel.hidden, true);
  assert.equal(chip.textContent, phaseLabel("working"));
  assert.equal(chip.className, `status-chip ${phaseTone("working")}`);
  assert.equal(find((n) => n.className.startsWith("conversation-turn-state")).children[0].textContent, "Working");
});

test("a held upstream bug-fix PR card shows the checked target, PR type, files and verification", async (t) => {
  const requests = [];
  const verificationSummary = "pytest tests/foundation/test_foo.py: 1 passed";
  const content = "VALUE = 2\n";
  const contribution = { title: "Fix crash when foo is empty", summary: "Foo crashed.", root_cause: "Unchecked index.",
    verification_passed: true, verification_summary: verificationSummary,
    files: [{ path: "src/agent_rocko/foo.py", action: "upsert", content },
      { path: "src/agent_rocko/old.py", action: "delete" }] };
  const { find, calls } = mountHeldConversation(t, {
    invocation: { ...HELD_FLEET_INVOCATION, toolId: "application.connectors.invoke.effects",
      arguments: { payload: { action: "github.contribute_upstream_fix", arguments: contribution } } },
    invoke: async (path, options) => {
      if (path !== "/connectors/actions") return heldRoutingInvoke(path);
      requests.push([options.body.action, options.readOnly, options.body.arguments]);
      return { upstream_repository: "aivrar/AgentRocko", upstream_base_branch: "main", draft: true,
        title: "[ar-fix] Fix crash when foo is empty", files: ["src/agent_rocko/foo.py", "src/agent_rocko/old.py"],
        file_actions: { "src/agent_rocko/foo.py": "upsert", "src/agent_rocko/old.py": "delete" },
        verification_passed: true, verification_summary: verificationSummary, plan_hash: PLAN_HASH, disabled: false };
    }
  });
  find((n) => n.dataset.focusKey === "conversation.approval.review").click();
  for (let i = 0; i < 5; i += 1) await flush();
  assert.equal(find((n) => n.className === "approval-tool-name").textContent, "Open an upstream bug-fix pull request");
  assert.deepEqual(requests, [["upstream_contribution_preview", true, contribution]]);
  const card = find((n) => n.className === "conversation-approval-changes" &&
    n.children[0]?.textContent === "Offer this verified fix to the Agent Rocko project from your GitHub fork");
  const words = (node) => [node.textContent, ...node.children.map(words)].join("|");
  for (const line of ["Target repository: aivrar/AgentRocko", "Base branch: main", "Pull request type: Draft PR",
    "Pull request title: [ar-fix] Fix crash when foo is empty", "Changed files: 2",
    `Verification: Passed (${verificationSummary})`, "src/agent_rocko/old.py (delete)"]) {
    assert.ok(words(card).includes(line), line);
  }
  assert.ok(!words(card).includes(content.trim()));
  const args = find((n) => n.className === "conversation-approval-arguments");
  assert.match(words(args), /File contents are omitted from this card/);
  assert.ok(!words(args).includes(content.trim()));

  const confirm = find((n) => n.dataset.focusKey === "conversation.approval.confirm");
  const approve = find((n) => n.dataset.focusKey === "conversation.approval.approve");
  assert.equal(confirm.disabled, false);
  assert.equal(approve.disabled, true);
  confirm.checked = true;
  confirm.listeners.change();
  approve.click();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), ["heldApproval", ["approveHeld", {
    invocationId: HELD_FLEET_INVOCATION.invocationId, expectedInvocationSha256: SHA, expectedPlanHash: PLAN_HASH
  }]]);
  await flush();
});

// Mounts a held connectors.invoke card for one GitHub action and returns its title and plain card words.
async function heldGithubCard(t, action, args, { serialized = false } = {}) {
  const payload = { action, connection_id: "conn-1", arguments: args };
  const { find } = mountHeldConversation(t, {
    invocation: { ...HELD_FLEET_INVOCATION, toolId: "application.connectors.invoke.effects",
      arguments: serialized ? { payload_json: JSON.stringify(payload) } : { payload } }
  });
  find((n) => n.dataset.focusKey === "conversation.approval.review").click();
  await flush();
  const words = (node) => [node.textContent, ...node.children.map(words)];
  const card = find((n) => n.className === "conversation-approval-changes" && n.children.length === 2
    && n.children[1].tagName === "ul");
  return {
    title: find((n) => n.className === "approval-tool-name").textContent,
    summary: card.children[0].textContent,
    lines: card.children[1].children.map((item) => item.textContent),
    cardWords: words(card).join("|"),
    argumentsPanel: find((n) => n.className === "conversation-approval-arguments")
  };
}

test("a held GitHub repository card shows its visibility once", async (t) => {
  const shown = await heldGithubCard(t, "github.create_repository", { owner: "aivrar", repo: "agent-rocko", private: true });
  assert.equal(shown.title, "Create a GitHub repository");
  assert.equal(shown.summary, "Visibility: private");
  assert.deepEqual(shown.lines, ["Repository: aivrar/agent-rocko", "License: none"]);
  assert.equal(shown.cardWords.split("Visibility: ").length, 2);
});

test("held GitHub file, branch, fork and sync cards are human-readable and never show file content", async (t) => {
  const readme = "# Agent Rocko\n\n<img src=x onerror=alert(1)>\n" + "Long body. ".repeat(400);
  const cases = [
    ["github.create_or_update_file", { owner: "aivrar", repo: "agent-rocko", path: "README.md", message: "Add README",
      content: readme, branch: "main" }, "Create or update a GitHub file", "Repository: aivrar/agent-rocko",
    ["Branch: main", "Path: README.md", "Commit message: Add README", `Content: ${readme.length} characters`]],
    ["github.delete_file", { owner: "o", repo: "r", path: "old.md", message: "Remove" }, "Delete a GitHub file",
      "Repository: o/r", ["Branch: default branch", "Path: old.md", "Commit message: Remove"]],
    ["github.create_branch", { owner: "o", repo: "r", branch: "feature", from_branch: "main" }, "Create a GitHub branch",
      "Repository: o/r", ["New branch: feature", "From: main"]],
    ["github.delete_branch", { owner: "o", repo: "r", branch: "feature" }, "Delete a GitHub branch",
      "Repository: o/r", ["Branch: feature"]],
    ["github.fork_repository", { owner: "aivrar", repo: "AgentRocko" }, "Fork a GitHub repository",
      "Source repository: aivrar/AgentRocko", ["Destination: Your GitHub account", "Default branch only: yes"]],
    ["github.sync_fork", { owner: "me", repo: "AgentRocko", branch: "main" }, "Sync a GitHub fork",
      "Repository: me/AgentRocko", ["Branch: main"]]
  ];
  for (const [action, args, title, summary, lines] of cases) {
    const shown = await heldGithubCard(t, action, args);
    assert.equal(shown.title, title, action);
    assert.notEqual(shown.title, "application.connectors.invoke.effects");
    assert.equal(shown.summary, summary, action);
    assert.deepEqual(shown.lines, lines, action);
    assert.ok(!shown.lines.includes(shown.summary), action);
    assert.ok(!shown.cardWords.includes("onerror") && !shown.cardWords.includes("Long body."), action);
  }
});

test("a held GitHub file write redacts its body in Request details and keeps it in Exact arguments", async (t) => {
  const content = "# Private file body\n".repeat(200);
  for (const serialized of [false, true]) {
    const { argumentsPanel } = await heldGithubCard(t, "github.create_or_update_file",
      { owner: "o", repo: "r", path: "README.md", content }, { serialized });
    assert.equal(argumentsPanel.children[0].textContent, "Request details");
    const preview = argumentsPanel.children.find((n) => n.tagName === "pre").textContent;
    assert.doesNotMatch(preview, /Private file body/);
    assert.deepEqual(JSON.parse(preview).arguments,
      { owner: "o", repo: "r", path: "README.md", content: `[content omitted: ${content.length} characters]` });
    const disclosure = argumentsPanel.children.find((n) => n.tagName === "details");
    assert.equal(disclosure.open, false);
    assert.equal(disclosure.children[0].textContent, "Exact arguments");
    const exact = JSON.parse(disclosure.children[1].textContent);
    assert.equal((serialized ? JSON.parse(exact.payload_json) : exact.payload).arguments.content, content);
  }
});

test("approval panel CSS pins sticky opaque header at top of conversation panel", () => {
  const css = readFileSync(new URL("../../src/agent_rocko/ui/app.css", import.meta.url), "utf8");
  assert.match(css, /\.conversation-approval-panel\s*\{[^}]*position:\s*sticky;\s*top:\s*0;\s*z-index:\s*2;[^}]*background:\s*var\(--surface\)/);
});
