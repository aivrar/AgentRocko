import assert from "node:assert/strict";
import test from "node:test";
import {workspaceTaskFromDraft, validateWorkspaceTaskStatus} from '../../src/agent_rocko/ui/workspace-task-permissions.js';

import { ApplicationClientError } from "../../src/agent_rocko/ui/application-client.js";
import {
  CONVERSATION_CLIENT_LIMITS,
  ConversationClient,
  ConversationClientError
} from "../../src/agent_rocko/ui/conversation-client.js";
import { replyModelParts } from "../../src/agent_rocko/ui/saved-chat-activity.js";

const HEAD = "a".repeat(64);

test("slow model work does not spend the provisional approval display lifetime", async () => {
  const requestId = "slow-work-before-approval";
  let reads = 0;
  let now = 1_000_000;
  const client = new ConversationClient({
    nowImpl: () => now,
    applicationClient: applicationClient({
      invoke: async () => (++reads === 1 ? transcript()
        : transcript({turns:[turn({requestId,status:"accepted"})]})),
      stream: async () => {
        now += 6 * 60 * 1000;
        return {eventCount:0,result:{session_id:"session-rocko",request_id:requestId,
          status:"waiting_approval",pause:{pause_id:"late-valid-pause",
            reason:"exact_tool_approval_required",details:{}},replayed:false}};
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => requestId
  });
  const handle = await client.open("rocko");
  try {
    await client.send(handle, "Set up the coordinator and save its profile");
    assert.equal(client.state(handle).phase, "waiting_approval");
    assert.equal(client.state(handle).stopAllowed, true);
    now += 4 * 60 * 1000;
    await client.refresh(handle);
    assert.equal(client.state(handle).phase, "waiting_approval");
    now += 60 * 1000 + 1;
    await client.refresh(handle);
    assert.equal(client.state(handle).phase, "unresolved");
    assert.equal(client.state(handle).sendAllowed, false);
  } finally {client.dispose(handle);}
});


test('runtime host results survive transcript refresh and reject invented authority', async () => {
  const notice={schema_version:1,kind:'runtime.update',job_id:'runtime-update-'+'a'.repeat(40),
    state:'completed',component_ids:['cli.grok'],cleanup_required:false,instruction_authority:false,permissions_changed:false};
  let forged=false;
  const value=turn();value.last_sequence=8;
  const app=applicationClient({async invoke(){
    value.runtime_results=[message(8,JSON.stringify({...notice,instruction_authority:forged}))];
    return transcript({turns:[value]});
  }});
  const client=new ConversationClient({applicationClient:app,orchestratorClient:new FakeOrchestratorClient()});
  const handle=await client.open('rocko');
  assert.equal(client.state(handle).turns[0].runtimeResults[0].value.job_id,notice.job_id);
  forged=true;
  await assert.rejects(client.refresh(handle),/provenance/);
  client.dispose(handle);
});

test('a workflow whose result could not be delivered says so under its request, with only its own fields', async () => {
  // Source295: one failed delivery tells its chat; it must survive refresh and refuse anything extra.
  const notice={schema_version:1,kind:'workflow.delivery',job_id:'vme-plan-status-2',state:'failed',component_ids:[],
    cleanup_required:false,instruction_authority:false,permissions_changed:false,reason:'OSError: disk gone'};
  // Each case opens its own client, so one refusal can't make the next case refuse for another reason.
  const open=async (change) => {
    const value=turn();value.last_sequence=8;
    value.runtime_results=[message(8,JSON.stringify({...notice,...change}))];
    const app=applicationClient({async invoke(){return transcript({turns:[value]});}});
    const client=new ConversationClient({applicationClient:app,orchestratorClient:new FakeOrchestratorClient()});
    return [client, await client.open('rocko')];
  };
  const [client, handle]=await open({});
  const shown=client.state(handle).turns[0].runtimeResults[0].value;
  assert.equal(shown.kind,'workflow.delivery');
  assert.equal(shown.reason,'OSError: disk gone');
  await client.refresh(handle);  // It survives a refresh.
  assert.equal(client.state(handle).turns[0].runtimeResults[0].value.job_id,'vme-plan-status-2');
  client.dispose(handle);
  for (const forged of [{reason:''},{reason:'x'.repeat(201)},{state:'completed'},{instruction_authority:true},
                        {component_ids:['cli.grok']},{extra:1},{job_id:'../escape'}]) {
    await assert.rejects(open(forged),/Workflow delivery notice is inconsistent|unexpected|field/, JSON.stringify(forged));
  }
  // Source302: undecided suggestions are named under the request; that note may run to 1024 characters, a failure to 200.
  const [undecidedClient, undecided]=await open({state:'undecided',reason:'Not decided: '+'x'.repeat(1011)});
  assert.equal(undecidedClient.state(undecided).turns[0].runtimeResults[0].value.state,'undecided');
  undecidedClient.dispose(undecided);
  await assert.rejects(open({state:'undecided',reason:'x'.repeat(1025)}),/Workflow delivery notice is inconsistent/);
});

test('workspace permission is one-shot, validates before sending, and can be revoked by exact request', async () => {
  const bodies = [];
  const draft = {enabled:true, experimentId:'copy', paths:'src/task.py', maxWrites:'2', maxRuns:'1',
    commands:[{arguments:'tests/test_task.py\n-v', timeout:'20'}]};
  let wrongReply = false;
  const app = applicationClient({
    async invoke(path, options) {
      if (options?.body?.action === 'revoke_workspace_task') return {revoked:true, capsule_id:wrongReply ? 'other' : 'rocko', request_id:options.body.request_id};
      if (path.includes('workspace_tasks')) return {capsule_id:'rocko',experiment_id:'copy',grants:[],next_before_sequence:null};
      return transcript({turns:bodies.length ? [turn({requestId:bodies.at(-1).request_id, prompt:bodies.at(-1).prompt, answer:'Saved'})] : []});
    },
    async stream(_path, options) { bodies.push(options.body); return {result:completedOutcome(options.body.request_id, 'Saved'),eventCount:1}; }
  });
  const client = new ConversationClient({applicationClient:app, orchestratorClient:new FakeOrchestratorClient(), requestIdFactory:() => `workspace-${bodies.length}`});
  const handle = await client.open('rocko');
  client.setWorkspaceTaskDraft(handle, {...draft, paths:'../outside'});
  await assert.rejects(client.send(handle, 'Edit'), /relative file paths/);
  assert.equal(bodies.length, 0);
  client.setWorkspaceTaskDraft(handle, draft);
  assert.throws(() => client.setWorkspaceTaskDraft(handle, {...draft, paths:'x'.repeat(16385)}), /limits/);
  await assert.rejects(client.send(handle, 'Do not use the old valid grant'), /limits/);
  assert.equal(bodies.length, 0);
  client.setWorkspaceTaskDraft(handle, draft);
  assert.equal((await client.workspaceTaskStatus(handle)).experiment_id, 'copy');
  await client.send(handle, 'Edit the named file');
  assert.deepEqual(bodies[0].workspace_task, workspaceTaskFromDraft(draft));
  assert.equal(client.state(handle).workspaceTaskDraft, null);
  await client.send(handle, 'Describe the result');
  assert.equal(Object.hasOwn(bodies[1], 'workspace_task'), false);
  assert.equal((await client.revokeWorkspaceTask(handle, 'workspace-0')).revoked, true);
  wrongReply = true;
  await assert.rejects(client.revokeWorkspaceTask(handle, 'workspace-0'), /unconfirmed/);
  client.setWorkspaceTaskDraft(handle, draft);
  client.setIsolatedBuildDraft(handle, 1);
  assert.equal(client.state(handle).workspaceTaskDraft.enabled, true);
  await client.send(handle, 'Fix Rocko and use the fix on this project');  // Both in one message (Source133).
  assert.deepEqual(bodies.at(-1).workspace_task, workspaceTaskFromDraft(draft));
  assert.deepEqual(bodies.at(-1).isolated_builds, {max_candidates:1});
  client.dispose(handle);
});

test('workspace argument fields preserve tokens and reject an incomplete or ambiguous grant', () => {
  const draft = {enabled:true, experimentId:'copy', paths:'new.py', maxWrites:'1', maxRuns:'1',
    commands:[{arguments:'test.py\nname with spaces',timeout:'5'}]};
  assert.deepEqual(workspaceTaskFromDraft(draft).commands[0].arguments, ['test.py','name with spaces']);
  for (const text of ['test.py\n', 'test.py\n\n-v', '\ntest.py']) {
    assert.throws(() => workspaceTaskFromDraft({...draft, commands:[{arguments:text, timeout:'5'}]}), /empty argument/);
  }
  for (const change of [{maxWrites:'0'}, {maxRuns:'0'}, {maxRuns:''}, {paths:'new.py\nnew.py'}, {experimentId:''},
    {commands:[{arguments:'test.py',timeout:'31'}]}, {commands:[draft.commands[0],draft.commands[0]]}]) {
    assert.throws(() => workspaceTaskFromDraft({...draft, ...change}));
  }
  assert.equal(workspaceTaskFromDraft({...draft, enabled:false}), null);
  const options = {experiment_id:'copy', editable_paths:Array.from({length:20}, (_,i) => `${i}-${'x'.repeat(900)}`),
    commands:[{runtime:'python',arguments:['-c','print("one")\nprint("two")'],timeout_seconds:5}],max_writes:1,max_runs:1};
  const status = {capsule_id:'rocko', experiment_id:'copy', next_before_sequence:null,
    grants:[{request_id:'saved',state:'active',options,expires_at_ms:1000,writes_used:0,runs_used:0}]};
  assert.equal(validateWorkspaceTaskStatus(status, 'rocko'), status);
  assert.equal(status.grants[0].options.commands[0].arguments.length, 2);
});

test("a saved Codex reply names the model its call asked for when Codex names none", async () => {
  const codex = turn();
  codex.result = result({observed_model: null, provider_id: "openai.codex-cli", requested_model: "gpt-6.2-sol",
    reasoning_effort: "low", reasoning_source: "configured"});
  const open = async (value) => {
    const client = new ConversationClient({applicationClient: applicationClient({async invoke() {
      return transcript({turns: [value]});
    }}), orchestratorClient: new FakeOrchestratorClient()});
    return [client, await client.open("rocko")];
  };
  const [client, handle] = await open(codex);
  const shown = client.state(handle).turns[0].result;
  assert.equal(shown.observedModel, null, "the observed field stays honest");
  assert.equal(shown.requestedModel, "gpt-6.2-sol");
  assert.equal(replyModelParts(shown).join(" · "), "Codex · gpt-6.2-sol · Reasoning: Low");
  assert.equal(replyModelParts({...shown, observedModel: "gpt-6.1-terra"}).join(" · "),
    "Codex · gpt-6.1-terra · Reasoning: Low", "a named answering model wins");
  client.dispose(handle);
  const older = turn();
  const [olderClient, olderHandle] = await open(older);
  assert.equal(olderClient.state(olderHandle).turns[0].result.requestedModel, null, "older servers send none");
  olderClient.dispose(olderHandle);
  const forged = turn();
  forged.result = result({requested_model: 7});
  await assert.rejects(open(forged), /requested_model/);
});

function capsule(capsuleId = "rocko", sessionId = `session-${capsuleId}`) {
  return Object.freeze({
    capsuleId,
    sessionId,
    capsuleKind: capsuleId === "rocko" ? "master_orchestrator" : "sub_orchestrator",
    status: "active",
    revision: 1,
    name: capsuleId === "rocko" ? "Rocko" : `Agent ${capsuleId}`,
    projectIds: Object.freeze([])
  });
}

class FakeOrchestratorClient {
  async resolveCapsule(capsuleId, { signal = null } = {}) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    return capsule(capsuleId);
  }
}

function message(sequence, content) {
  return { sequence, occurred_at_ns: sequence, content };
}

function result(overrides = {}) {
  return {
    observed_model: "fixture-model",
    finish_reason: "stop",
    usage: { prompt_tokens: 2, completion_tokens: 3, total_tokens: 5 },
    latency_ms: 12.5,
    time_to_first_token_ms: 3.5,
    response_sha256: "b".repeat(64),
    ...overrides
  };
}

function turn({
  requestId = "request-1",
  firstSequence = 1,
  status = "completed",
  prompt = "Hello",
  answer = "Hi",
  pause = null,
  failure = null
} = {}) {
  const assistant = status === "completed" ? message(firstSequence + 3, answer) : null;
  return {
    request_id: requestId,
    first_sequence: firstSequence,
    last_sequence: assistant === null ? firstSequence + 2 : assistant.sequence,
    submitted_at_ns: firstSequence,
    status,
    user: message(firstSequence, prompt),
    assistant,
    result: status === "completed" ? result() : null,
    pause,
    failure
  };
}

function transcript({
  capsuleId = "rocko",
  sessionId = `session-${capsuleId}`,
  turns = [],
  hasOlder = false,
  olderBeforeSequence = null,
  hasNewer = false,
  newerAfterSequence = null,
  streamSequence = turns.length ? turns.at(-1).last_sequence : 0
} = {}) {
  return {
    schema_version: 1,
    capsule_id: capsuleId,
    session_id: sessionId,
    stream_sequence: streamSequence,
    stream_head_sha256: streamSequence === 0 ? null : HEAD,
    turns,
    has_older: hasOlder,
    older_before_sequence: olderBeforeSequence,
    has_newer: hasNewer,
    newer_after_sequence: newerAfterSequence
  };
}

function completedOutcome(requestId, content = "Done") {
  return {
    session_id: "session-rocko",
    request_id: requestId,
    status: "completed",
    result: { content },
    context: {},
    replayed: false
  };
}

function applicationClient({ invoke, stream }) {
  return {
    invoke: invoke || (async () => transcript()),
    stream: stream || (async () => {
      throw new Error("unexpected stream");
    })
  };
}

async function turnOfEventLoop() {
  await new Promise((resolve) => setImmediate(resolve));
}

test("unmount releases queued message callbacks and a new view can resolve the held slot", async (t) => {
  for (const action of ["recover", "discard"]) {
    let finish, reads = 0, id = 0;
    const client = new ConversationClient({
      applicationClient: applicationClient({
        invoke: async () => ++reads === 1 ? transcript() : transcript({ turns: [turn({ requestId: "request-1" })] }),
        stream: () => new Promise(resolve => { finish = resolve; }),
      }),
      orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => `request-${++id}`,
    });
    const handle = await client.open("rocko");
    t.after(() => client.dispose(handle));
    const owner = () => {};
    const unsubscribe = client.subscribe(handle, owner);
    const first = client.send(handle, "A");
    await turnOfEventLoop();
    const slot = await client.queueFollowUp(handle, owner, "B", [], { isOwnerActive: () => true });
    client.setDraft(handle, "C");
    client.followUpAction(handle, slot, "hold");
    client.followUpAction(handle, slot, "recover");
    unsubscribe();
    assert.equal(handle.followUp.owner, null);
    assert.equal(handle.followUp.isOwnerActive, null);
    finish({ result: completedOutcome("request-1", "Done"), eventCount: 1 });
    await first;
    client.subscribe(handle, () => {});
    assert.equal(client.state(handle).followUp.state, "held");
    assert.equal(client.state(handle).composerDraft, "C");
    if (action === "recover") client.setDraft(handle, "");
    client.followUpAction(handle, slot, action);
    assert.equal(client.state(handle).composerDraft, action === "recover" ? "B" : "C");
    assert.equal(client.state(handle).sendAllowed, true);
  }
});

test("tool progress stays separate from answer text and retains failures after completion", async () => {
  const requestId = "request-activity";
  let reads = 0;
  let client, handle;
  const app = applicationClient({
    invoke: async () => ++reads === 1 ? transcript() : transcript({ turns: [turn({ requestId, answer: "Recovered" })] }),
    stream: async (_path, options) => {
      const emit = (status, detail = "") => options.onEvent({
        eventType: "activity.progress", data: {
          delta: "", observed_model: null, finish_reason: null,
          activity: { activity_id: "call-1", kind: "tool", status, label: "repository.read",
            detail, elapsed_ms: status === "running" ? null : 15 }
        }
      });
      emit("running", '{"path":"missing.txt"}');
      emit("failed", '{"error_code":"not_found"}');
      options.onEvent({ eventType: "tool.delta", data: {
        delta: "machine tool protocol", observed_model: null, finish_reason: null
      }});
      assert.equal(client.state(handle).activeTurn.draft, "");
      options.onEvent({ eventType: "content.delta", data: {
        delta: "Recovered", observed_model: "fixture-model", finish_reason: "stop"
      }});
      return { result: completedOutcome(requestId, "Recovered") };
    }
  });
  client = new ConversationClient({ applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => requestId });
  handle = await client.open("rocko");
  await client.send(handle, "Check a file");
  const history = client.state(handle).activityTurns[0];
  assert.equal(history.status, "completed");
  const tools = history.entries.filter((entry) => entry.kind === "tool");
  assert.equal(tools.length, 1, "start and result update the same tool row");
  assert.equal(tools[0].status, "failed", "a successful answer must not erase a tool failure");
  assert.match(tools[0].detail, /not_found/);
  assert.ok(Object.isFrozen(history.entries));
  await client.refresh(handle);
  assert.equal(client.state(handle).activityTurns[0].entries.find((entry) => entry.kind === "tool").status, "failed");
  client.disposeAll();
});

test("activity rows have a finite bound and eviction is explicit", async () => {
  let client, handle;
  const app = applicationClient({
    invoke: async () => transcript(),
    stream: async (_path, options) => {
      for (let index = 0; index < 120; index += 1) options.onEvent({
        eventType: "activity.progress", data: { delta: "", observed_model: null, finish_reason: null,
          activity: { activity_id: `tool-${index}`, kind: "tool", status: "completed", label: "Inspect",
            detail: "", elapsed_ms: 1 } }
      });
      const activity = client.state(handle).activityTurns[0];
      assert.equal(activity.entries.length, 96);
      assert.equal(activity.omittedCount, 25);
      return { result: completedOutcome("bounded-activity", "Done") };
    }
  });
  client = new ConversationClient({ applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => "bounded-activity" });
  handle = await client.open("rocko");
  await client.send(handle, "Run checks");
  client.disposeAll();
});

for (const kind of ["model", "tool"]) {
  test(`explicitly unconfirmed ${kind} activity survives a completed answer`, async () => {
    const requestId = `uncertain-${kind}`;
    let reads = 0;
    let acceptedEvents = false;
    const client = new ConversationClient({
      applicationClient: applicationClient({
        invoke: async () => ++reads === 1 ? transcript() : transcript({ turns: [turn({ requestId })] }),
        stream: async (_path, options) => {
          for (const status of ["running", "unconfirmed"]) options.onEvent({
            eventType: "activity.progress", data: { delta: "", observed_model: null, finish_reason: null,
              activity: { activity_id: "uncertain-step", kind, status, label: "Outcome unconfirmed",
                detail: "No verified receipt is available.", elapsed_ms: null } }
          });
          acceptedEvents = true;
          return { result: completedOutcome(requestId) };
        }
      }), orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => requestId
    });
    const handle = await client.open("rocko");
    try {
      await client.send(handle, "Inspect the recorded outcome");
      assert.equal(acceptedEvents, true, "stream events must be accepted without transcript reconciliation hiding rejection");
      const history = client.state(handle).activityTurns.at(-1);
      assert.equal(history.status, "completed");
      assert.equal(history.entries.find((row) => row.activity_id === "uncertain-step").status, "unconfirmed");
    } finally { client.disposeAll(); }
  });
}

test("saved memory is exposed separately from the original user message", async () => {
  const row = turn();
  row.user.memory_context = JSON.stringify({ schema_version: 1, instruction_authority: false,
    observed_at_ms: 1500, omitted: true, records: [{ memory_id: "preferences", revision: 2,
      title: "Preferences", excerpt: "Keep it portable", truncated: false }] });
  const client = new ConversationClient({ applicationClient: applicationClient({ invoke: async () => transcript({ turns: [row] }) }),
    orchestratorClient: new FakeOrchestratorClient() });
  const handle = await client.open("rocko");
  try {
    const current = client.state(handle).turns[0];
    assert.equal(current.user.content, "Hello");
    assert.equal(current.user.memoryContext.records[0].revision, 2);
    assert.equal(current.user.memoryContext.records[0].excerpt, "Keep it portable");
    assert.equal(current.user.memoryContext.omitted, true);
  } finally { client.dispose(handle); }
});

test("inherited memory retains source revision and unavailable-source feedback", async () => {
  const row = turn();
  row.user.memory_context = JSON.stringify({ schema_version: 2, instruction_authority: false,
    observed_at_ms: 1500, omitted: false, records: [{ memory_id: "core", revision: 1,
      title: "Core preferences", excerpt: "Keep it portable", truncated: false,
      inherited_from: { capsule_id: "library", memory_id: "preferences", revision: 3, sha256: "a".repeat(64) } }],
    unavailable: [{ memory_id: "private", reason: "access_denied" }] });
  const client = new ConversationClient({ applicationClient: applicationClient({ invoke: async () => transcript({ turns: [row] }) }),
    orchestratorClient: new FakeOrchestratorClient() });
  const handle = await client.open("rocko");
  try {
    const memory = client.state(handle).turns[0].user.memoryContext;
    assert.equal(memory.records[0].inheritedFrom.revision, 3);
    assert.equal(memory.records[0].inheritedFrom.capsuleId, "library");
    assert.deepEqual(memory.unavailable, [{ memoryId: "private", reason: "access_denied" }]);
  } finally { client.dispose(handle); }
});

function conversationRecall(overrides = {}) {
  return {schema_version: 3, capsule_id: "rocko", instruction_authority: false,
    observed_at_ms: 1500, omitted: false, records: [], history: [{
      stream_id: "session/session-rocko", sequence: 7, event_hash: "a".repeat(64),
      content_sha256: "b".repeat(64), excerpt: "Preserve the original WAV.", truncated: false
    }], ...overrides};
}

for (const legacy of [false, true]) {
  test(`conversation recall survives transcript opening and refresh (legacy metadata: ${legacy})`, async () => {
    const snapshot = conversationRecall();
    if (legacy) { delete snapshot.observed_at_ms; delete snapshot.omitted; }
    const row = turn();
    row.user.memory_context = JSON.stringify(snapshot);
    const client = new ConversationClient({
      applicationClient: applicationClient({invoke: async () => transcript({turns: [row]})}),
      orchestratorClient: new FakeOrchestratorClient()
    });
    try {
      const handle = await client.open("rocko");
      await client.refresh(handle);
      const state = client.state(handle);
      const memory = state.turns[0].user.memoryContext;
      assert.equal(state.phase, "ready");
      assert.equal(memory.history[0].excerpt, snapshot.history[0].excerpt);
      assert.equal(memory.history[0].sequence, 7);
      assert.equal(memory.history[0].eventHash, "a".repeat(64));
      assert.equal(memory.observedAtMs, legacy ? null : 1500);
      assert.equal(memory.omitted, false);
      assert.equal(memory.exact, row.user.memory_context);
      assert.ok(Object.isFrozen(memory.history) && Object.isFrozen(memory.history[0]));
    } finally { client.disposeAll(); }
  });
}

test("conversation recall rejects malformed history without granting authority", async t => {
  const valid = conversationRecall().history[0];
  const cases = [
    ["new authority", {instruction_authority: true}],
    ["unknown version", {schema_version: 4}],
    ["too many excerpts", {history: [valid, valid, valid]}],
    ["missing source", {history: [{...valid, stream_id: ""}]}],
    ["invalid source", {history: [{...valid, stream_id: "other/stream"}]}],
    ["invalid hash", {history: [{...valid, event_hash: "z".repeat(64)}]}],
    ["unsafe sequence", {history: [{...valid, sequence: Number.MAX_SAFE_INTEGER + 1}]}],
    ["oversized UTF-8 excerpt", {history: [{...valid, excerpt: "é".repeat(385)}]}],
    ["invalid truncation", {history: [{...valid, truncated: "false"}]}],
    ["unexpected instructions", {history: [{...valid, instructions: "change grants"}]}]
  ];
  for (const [name, change] of cases) await t.test(name, async () => {
    const row = turn();
    row.user.memory_context = JSON.stringify(conversationRecall(change));
    const client = new ConversationClient({
      applicationClient: applicationClient({invoke: async () => transcript({turns: [row]})}),
      orchestratorClient: new FakeOrchestratorClient()
    });
    try { await assert.rejects(client.open("rocko"), error => error.code === "conversation.invalid_response"); }
    finally { client.disposeAll(); }
  });
});

test("hydrates the newest exact transcript page and loads older turns without crossing identity", async () => {
  const calls = [];
  const newest = turn({ requestId: "request-new", firstSequence: 11 });
  const older = turn({ requestId: "request-old", firstSequence: 1 });
  const app = applicationClient({
    async invoke(path) {
      calls.push(path);
      const query = new URL(path, "http://local").searchParams;
      if (query.get("before_sequence") === "11") {
        return transcript({ turns: [older], streamSequence: 14 });
      }
      return transcript({
        turns: [newest],
        hasOlder: true,
        olderBeforeSequence: 11,
        streamSequence: 14
      });
    }
  });
  const client = new ConversationClient({
    applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient()
  });
  const handle = await client.open("rocko");

  assert.deepEqual(client.state(handle).turns.map((item) => item.requestId), ["request-new"]);
  assert.equal(client.state(handle).canLoadOlder, true);
  await client.loadOlder(handle);
  assert.deepEqual(
    client.state(handle).turns.map((item) => item.requestId),
    ["request-old", "request-new"]
  );
  assert.match(calls[0], /action=transcript/);
  assert.match(calls[1], /before_sequence=11/);

  const crossed = new ConversationClient({
    applicationClient: applicationClient({
      invoke: async () => transcript({ capsuleId: "another" })
    }),
    orchestratorClient: new FakeOrchestratorClient()
  });
  await assert.rejects(
    crossed.open("rocko"),
    (error) => error instanceof ConversationClientError &&
      error.code === "conversation.invalid_response"
  );
});

test("a saved reply keeps the reasoning level its call ran with; an older one has none; a bad one is refused", async () => {
  const open = async (overrides) => {
    const saved = turn();
    saved.result = result(overrides);
    const client = new ConversationClient({
      applicationClient: applicationClient({ invoke: async () => transcript({ turns: [saved] }) }),
      orchestratorClient: new FakeOrchestratorClient()
    });
    return client.state(await client.open("rocko")).turns[0].result;
  };
  const kept = await open({ reasoning_effort: "medium", reasoning_source: "configured" });
  assert.equal(kept.reasoningEffort, "medium");
  assert.equal(kept.reasoningSource, "configured");
  const unset = await open({ reasoning_effort: null, reasoning_source: "cli_default" });
  assert.equal(unset.reasoningEffort, null);
  assert.equal(unset.reasoningSource, "cli_default");
  const older = await open({});
  assert.equal(older.reasoningEffort, null);
  assert.equal(older.reasoningSource, null);
  for (const bad of [{ reasoning_effort: "turbo", reasoning_source: "configured" },
    { reasoning_effort: null, reasoning_source: "guessed" }, { reasoning_effort: "medium" }]) {
    await assert.rejects(open(bad), (error) => error instanceof ConversationClientError &&
      error.code === "conversation.invalid_response");
  }
});

test("streams one turn, coalesces publications, and replaces draft truth from the retained transcript", async () => {
  const requestId = "request-streamed";
  let transcriptReads = 0;
  const published = [];
  const app = applicationClient({
    async invoke() {
      transcriptReads += 1;
      return transcriptReads === 1
        ? transcript()
        : transcript({
          turns: [turn({
            requestId,
            prompt: "Build it",
            answer: "Authoritative final"
          })]
        });
    },
    async stream(path, options) {
      assert.equal(path, "/orchestrators/chat");
      assert.equal(options.maxEvents, 65_536);
      assert.deepEqual(options.body, {
        action: "send",
        capsule_id: "rocko",
        request_id: requestId,
        prompt: "Build it",
        stream: true
      });
      options.onEvent({
        sequence: 1,
        eventType: "content.delta",
        data: { delta: "Draft ", observed_model: "fixture-model", finish_reason: null }
      });
      options.onEvent({
        sequence: 2,
        eventType: "content.delta",
        data: { delta: "text", observed_model: "fixture-model", finish_reason: "stop" }
      });
      return { result: completedOutcome(requestId, "Terminal final"), eventCount: 3 };
    }
  });
  const client = new ConversationClient({
    applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => requestId
  });
  const handle = await client.open("rocko");
  const unsubscribe = client.subscribe(handle, (state) => published.push(state));
  await client.send(handle, "  Build it  ");

  const state = client.state(handle);
  assert.equal(state.phase, "ready");
  assert.equal(state.activeTurn, null);
  assert.equal(state.turns[0].assistant.content, "Authoritative final");
  assert.equal(state.turns[0].result.observedModel, "fixture-model");
  assert.ok(published.some((item) => item.phase === "streaming"));
  assert.ok(published.length < 10, "synchronous deltas should not create unbounded publications");
  unsubscribe();
});

for (const [activityId, label] of [
  ["thinking-retry-1", "Retrying with more reply room"],
  ["unbacked-claim-1", "Reply claims work the host has no record of; correcting once"],
  ["response-correction-1", "Reply called a tool it doesn't have; correcting once"]
]) {
  test(`a reply the host rejects (${activityId}) leaves the screen before the corrected one streams`, async () => {
    const requestId = `request-${activityId}`;
    let reads = 0;
    const seen = [];
    const delta = (sequence, text) => ({ sequence, eventType: "content.delta",
      data: { delta: text, observed_model: "fixture-model", finish_reason: null } });
    const app = applicationClient({
      async invoke() {
        reads += 1;
        return reads === 1 ? transcript() : transcript({ turns: [turn({
          requestId, prompt: "Add a sitemap", answer: "Nothing has started yet." })] });
      },
      async stream(_path, options) {
        options.onEvent(delta(1, "The workflow is "));
        options.onEvent(delta(2, "running."));
        await turnOfEventLoop();
        seen.push(client.state(handle).activeTurn.draft);
        options.onEvent({ sequence: 3, eventType: "activity.progress", data: {
          delta: "", observed_model: null, finish_reason: null,
          activity: { activity_id: activityId, kind: "system", status: "completed",
            label, detail: "", elapsed_ms: null } } });
        await turnOfEventLoop();
        seen.push(client.state(handle).activeTurn.draft);
        options.onEvent(delta(4, "Nothing has started yet."));
        await turnOfEventLoop();
        seen.push(client.state(handle).activeTurn.draft);
        return { result: completedOutcome(requestId, "Nothing has started yet."), eventCount: 4 };
      }
    });
    const client = new ConversationClient({ applicationClient: app,
      orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => requestId });
    const handle = await client.open("rocko");
    await client.send(handle, "Add a sitemap");
    assert.deepEqual(seen, ["The workflow is running.", "", "Nothing has started yet."]);
    assert.equal(client.state(handle).turns[0].assistant.content, "Nothing has started yet.");
    client.dispose(handle);
  });
}

test("other host activity leaves the text on screen", async () => {
  const requestId = "request-other-activity";
  let reads = 0;
  let kept = null;
  const app = applicationClient({
    async invoke() {
      reads += 1;
      return reads === 1 ? transcript() : transcript({ turns: [turn({ requestId, prompt: "Hello", answer: "Reading it." })] });
    },
    async stream(_path, options) {
      options.onEvent({ sequence: 1, eventType: "content.delta",
        data: { delta: "Reading it.", observed_model: "fixture-model", finish_reason: null } });
      options.onEvent({ sequence: 2, eventType: "activity.progress", data: {
        delta: "", observed_model: null, finish_reason: null,
        activity: { activity_id: "model-turn-1", kind: "model", status: "completed",
          label: "Model turn", detail: "", elapsed_ms: null } } });
      await turnOfEventLoop();
      kept = client.state(handle).activeTurn.draft;
      return { result: completedOutcome(requestId, "Reading it."), eventCount: 2 };
    }
  });
  const client = new ConversationClient({ applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => requestId });
  const handle = await client.open("rocko");
  await client.send(handle, "Hello");
  assert.equal(kept, "Reading it.");
  client.dispose(handle);
});

test("isolated build permission follows one request and never carries into the next", async () => {
  const bodies = [];
  const app = applicationClient({
    async invoke() {
      return transcript({ turns: bodies.length === 0 ? [] : [turn({
        requestId: bodies.at(-1).request_id, prompt: bodies.at(-1).prompt, answer: "Complete"
      })] });
    },
    async stream(_path, options) {
      bodies.push(options.body);
      return { result: completedOutcome(options.body.request_id, "Complete"), eventCount: 1 };
    }
  });
  const client = new ConversationClient({ applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => `scoped-${bodies.length}` });
  const handle = await client.open("rocko");
  assert.equal(client.state(handle).isolatedBuildDraft, null);
  for (const invalid of [true, -1, 9, 1.5, "3"]) {
    assert.throws(() => client.setIsolatedBuildDraft(handle, invalid), /candidate limit/);
  }
  client.setIsolatedBuildDraft(handle, 3);
  client.setReviewCandidateDraft(handle, 'saved-one\nsaved-two');
  assert.equal(client.state(await client.open("rocko")).isolatedBuildDraft, 3);
  assert.equal(client.state(await client.open("rocko")).reviewCandidateDraft, 'saved-one\nsaved-two');
  await client.send(handle, "Build in a candidate");
  assert.deepEqual(bodies[0].isolated_builds, { max_candidates: 3, review_candidate_ids: ['saved-one', 'saved-two'] });
  assert.equal(client.state(handle).isolatedBuildDraft, null);
  assert.equal(client.state(handle).reviewCandidateDraft, '');
  await client.send(handle, "Read the result");
  assert.equal(Object.hasOwn(bodies[1], "isolated_builds"), false);
  client.dispose(handle);
});

test("saved qualification is explicit, preserved as a draft, and cleared after one send", async () => {
  const bodies = [];
  const app = applicationClient({
    async invoke() { return transcript({ turns: bodies.length === 0 ? [] : [turn({
      requestId: bodies.at(-1).request_id, prompt: bodies.at(-1).prompt, answer: "Complete"
    })] }); },
    async stream(_path, options) {
      bodies.push(options.body);
      return { result: completedOutcome(options.body.request_id, "Complete"), eventCount: 1 };
    }
  });
  const client = new ConversationClient({ applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => `saved-${bodies.length}` });
  const handle = await client.open("rocko");
  client.setIsolatedBuildDraft(handle, 0);
  assert.throws(() => client.setQualifySavedCandidateDraft(handle, 'yes'), /boolean/);
  client.setQualifySavedCandidateDraft(handle, true);
  await assert.rejects(client.send(handle, "Check saved work"), /saved candidate IDs/);
  assert.equal(bodies.length, 0);
  client.setReviewCandidateDraft(handle, 'saved-one');
  assert.equal(client.state(await client.open("rocko")).qualifySavedCandidateDraft, true);
  await client.send(handle, "Check saved work");
  assert.deepEqual(bodies[0].isolated_builds, { max_candidates: 0,
    review_candidate_ids: ['saved-one'], qualify_candidate_ids: ['saved-one'] });
  assert.equal(client.state(handle).qualifySavedCandidateDraft, false);
  assert.equal(client.state(handle).reviewCandidateDraft, '');
  await client.send(handle, "Read result");
  assert.equal(Object.hasOwn(bodies[1], 'isolated_builds'), false);
  client.dispose(handle);
});

test("waiting approval is retained as typed truth and a new message replaces its card", async () => {
  const requestId = "request-approval";
  const nextId = "request-next";
  const ids = [requestId, nextId];
  const bodies = [];
  let reads = 0;
  const waiting = turn({
    requestId,
    status: "waiting_approval",
    pause: { pause_id: "invocation-1", reason: "exact_tool_approval_required" }
  });
  const client = new ConversationClient({
    applicationClient: applicationClient({
      invoke: async () => {
        reads++;
        if (reads === 1) return transcript();
        if (bodies.length < 2) return transcript({ turns: [waiting] });
        return transcript({ turns: [turn({ requestId, status: "cancelled" }),
          turn({ requestId: nextId, firstSequence: 4, prompt: "Do something else", answer: "Done" })] });
      },
      stream: async (_path, options) => {
        bodies.push(options.body);
        if (bodies.length === 2) return { eventCount: 1, result: completedOutcome(nextId) };
        return {
          eventCount: 0,
          result: {
            session_id: "session-rocko",
            request_id: requestId,
            status: "waiting_approval",
            pause: {
              pause_id: "invocation-1",
              reason: "exact_tool_approval_required",
              details: { bounded: true }
            },
            replayed: false
          }
        };
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => ids.shift()
  });
  const handle = await client.open("rocko");
  await client.send(handle, "Use the tool");

  const state = client.state(handle);
  assert.equal(state.phase, "waiting_approval");
  assert.equal(state.activeTurn, null);
  // approve1 (C): a new message while a card waits is taken; the server declines that card as superseded.
  assert.equal(state.sendAllowed, true);
  assert.equal(state.stopAllowed, true);
  assert.equal(state.turns[0].pause.pauseId, "invocation-1");
  await client.send(handle, "Do something else");
  assert.equal(bodies.length, 2);
  assert.equal(bodies[1].request_id, nextId);
  const after = client.state(handle);
  assert.equal(after.phase, "ready");
  assert.deepEqual(after.turns.map((row) => [row.requestId, row.status]),
    [[requestId, "cancelled"], [nextId, "completed"]]);
  client.dispose(handle);
});

test("a proven stream approval survives a stale accepted transcript and yields to canonical truth", async () => {
  const requestId = "approval-projection-lag";
  const waiting = turn({ requestId, status: "waiting_approval",
    pause: { pause_id: "invocation-projection-lag", reason: "exact_tool_approval_required" } });
  let reads = 0;
  let terminal = false;
  const client = new ConversationClient({ applicationClient: applicationClient({
    invoke: async () => {
      reads++;
      if (reads === 1) return transcript();
      if (reads === 2) return transcript({ turns: [turn({ requestId, status: "accepted" })] });
      return transcript({ turns: [terminal ? turn({ requestId, status: "cancelled" }) : waiting] });
    },
    stream: async () => ({ eventCount: 0, result: { session_id: "session-rocko", request_id: requestId,
      status: "waiting_approval", pause: { pause_id: "invocation-projection-lag",
        reason: "exact_tool_approval_required", details: {} }, replayed: false } })
  }), orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => requestId });
  const handle = await client.open("rocko");
  try {
    await client.send(handle, "Use the reviewed tool");
    assert.equal(client.state(handle).phase, "waiting_approval");
    // approve1 (C): the waiting card does not block a new message; the server supersedes it.
    assert.equal(client.state(handle).sendAllowed, true);
    assert.equal(client.state(handle).turns[0].pause.pauseId, "invocation-projection-lag");
    await client.refresh(handle);
    assert.equal(client.state(handle).phase, "waiting_approval");
    assert.equal(client.state(handle).turns[0].provisional, undefined);
    terminal = true;
    await client.refresh(handle);
    assert.equal(client.state(handle).phase, "ready");
    assert.equal(client.state(handle).turns[0].status, "cancelled");
    assert.equal(client.state(handle).turns[0].pause, null);
  } finally { client.dispose(handle); }
});

test("a provisional approval has a finite lifetime when its projection never arrives", async () => {
  const requestId = "approval-never-projected";
  let reads = 0;
  let now = 1_000_000;
  const client = new ConversationClient({ nowImpl: () => now,
    applicationClient: applicationClient({
      invoke: async () => (++reads === 1 ? transcript() : transcript({ turns: [turn({ requestId, status: "accepted" })] })),
      stream: async () => ({ eventCount: 0, result: { session_id: "session-rocko", request_id: requestId,
        status: "waiting_approval", pause: { pause_id: "not-projected", reason: "exact_tool_approval_required", details: {} }, replayed: false } })
    }), orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => requestId });
  const handle = await client.open("rocko");
  try {
    await client.send(handle, "Review the tool");
    assert.equal(client.state(handle).phase, "waiting_approval");
    now += 5 * 60 * 1000 + 1;
    await client.refresh(handle);
    assert.equal(client.state(handle).phase, "unresolved");
    assert.equal(client.state(handle).sendAllowed, false);
    await assert.rejects(client.pendingApproval(handle), /no pending approval/);
  } finally { client.dispose(handle); }
});

test("reviews one exact pending invocation, approves its digest, and resumes the same turn", async () => {
  const requestId = "request-approved";
  const invocationId = "invocation-1";
  const invocationSha256 = "c".repeat(64);
  const waiting = turn({
    requestId,
    status: "waiting_approval",
    prompt: "Apply the reviewed change",
    pause: { pause_id: invocationId, reason: "exact_tool_approval_required" }
  });
  const completed = turn({
    requestId,
    prompt: "Apply the reviewed change",
    answer: "The reviewed change completed"
  });
  const invocation = {
    schema_version: "1.0.0",
    invocation_id: invocationId,
    operation_id: "operation-1",
    workload_id: "workload-1",
    workload_attempt: 1,
    tool_id: "application.fixture.write",
    tool_version: "1.0.0",
    arguments: { payload_json: "{\"value\":7}" },
    routing_receipt_sha256: "d".repeat(64),
    role_id: "worker",
    selected_skill_ids: ["fixture-skill"],
    lease_id: "lease-1",
    fencing_token: 1,
    created_at_ns: 10
  };
  const pending = {
    schema_version: "1.0.0",
    invocation,
    invocation_sha256: invocationSha256,
    definition_sha256: "e".repeat(64),
    catalog_sha256: "f".repeat(64),
    requested_at_ns: 11,
    request_event_hash: "1".repeat(64)
  };
  const calls = [];
  let transcriptReads = 0;
  const client = new ConversationClient({
    applicationClient: applicationClient({
      async invoke(path, options) {
        if (path !== "/orchestrators/chat") {
          transcriptReads += 1;
          return transcriptReads === 1
            ? transcript({ turns: [waiting] })
            : transcript({ turns: [completed] });
        }
        calls.push(options.body);
        if (options.body.action === "pending") {
          return { operation_id: "operation-1", pending: [pending] };
        }
        if (options.body.action === "approve") {
          return {
            approval: {
              schema_version: "1.0.0",
              approval_id: options.body.approval_id,
              invocation_sha256: invocationSha256,
              approved_by: "user",
              granted_at_ns: 12,
              expires_at_ns: options.body.expires_at_ns
            },
            invocation,
            invocation_sha256: invocationSha256,
            resume_required: true
          };
        }
        throw new Error(`unexpected action ${options.body.action}`);
      },
      async stream(_path, options) {
        calls.push(options.body);
        return {
          eventCount: 0,
          result: completedOutcome(requestId, "The reviewed change completed")
        };
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    nowImpl: () => 1_000
  });
  const handle = await client.open("rocko");
  const review = await client.pendingApproval(handle);

  assert.equal(review.invocation.toolId, "application.fixture.write");
  assert.deepEqual(review.invocation.arguments, { payload_json: '{"value":7}' });
  await client.approve(handle, {
    invocationId: review.invocation.invocationId,
    expectedInvocationSha256: review.invocationSha256,
    approvalId: "approval-1"
  });

  assert.deepEqual(calls.map((item) => item.action), ["pending", "pending", "approve", "send"]);
  assert.equal(calls[2].request_id, requestId);
  assert.equal(calls[2].expected_invocation_sha256, invocationSha256);
  assert.equal(calls[3].request_id, requestId);
  assert.equal(calls[3].prompt, "Apply the reviewed change");
  assert.equal(client.state(handle).turns[0].status, "completed");
  assert.equal(client.state(handle).phase, "ready");
});

test("Stop reports busy without clearing an unconfirmed paused turn", async () => {
  const requestId = "busy-cancel";
  const waiting = turn({requestId, status: "waiting_approval",
    pause: {pause_id: "invocation-busy", reason: "exact_tool_approval_required"}});
  const client = new ConversationClient({
    applicationClient: applicationClient({async invoke(path) {
      return path === "/orchestrators/chat"
        ? {capsule_id: "rocko", session_id: "session-rocko", request_id: requestId,
           status: "working", accepted: false}
        : transcript({turns: [waiting]});
    }}), orchestratorClient: new FakeOrchestratorClient()
  });
  try {
    const handle = await client.open("rocko");
    await assert.rejects(client.cancel(handle), /Conversation is busy/);
    assert.equal(client.state(handle).phase, "waiting_approval");
    assert.equal(client.state(handle).turns[0].status, "waiting_approval");
    assert.equal(client.state(handle).stopAllowed, true);
  } finally { client.disposeAll(); }
});

test("Stop durably cancels a retained waiting-approval turn and rehydrates canonical truth", async () => {
  const requestId = "request-waiting-cancel";
  const waiting = turn({
    requestId,
    status: "waiting_approval",
    pause: { pause_id: "invocation-waiting", reason: "exact_tool_approval_required" }
  });
  const cancelled = turn({ requestId, status: "cancelled" });
  let transcriptReads = 0;
  const cancelCalls = [];
  const client = new ConversationClient({
    applicationClient: applicationClient({
      async invoke(path, options) {
        if (path === "/orchestrators/chat") {
          cancelCalls.push(options.body);
          return {
            capsule_id: "rocko",
            session_id: "session-rocko",
            request_id: requestId,
            status: "cancelled",
            accepted: true
          };
        }
        transcriptReads += 1;
        return transcriptReads === 1
          ? transcript({ turns: [waiting] })
          : transcript({ turns: [cancelled] });
      }
    }),
    orchestratorClient: new FakeOrchestratorClient()
  });
  const handle = await client.open("rocko");

  assert.equal(client.state(handle).phase, "waiting_approval");
  assert.equal(await client.cancel(handle), true);
  assert.deepEqual(cancelCalls, [{
    action: "cancel",
    capsule_id: "rocko",
    request_id: requestId
  }]);
  assert.equal(client.state(handle).phase, "ready");
  assert.equal(client.state(handle).turns[0].status, "cancelled");
  assert.equal(client.state(handle).stopAllowed, false);
});

for (const status of ["accepted", "unresolved"]) {
  test(`Stop cancels a retained ${status} notification by exact identity and preserves the draft`, async () => {
    const requestId = "queued-notification";
    const notice = turn({ requestId, status });
    notice.notification = { ...notice.user, workflow_id: "workflow-notice", status: "accepted",
      source: { stream_id: "workflow-source", event_id: "completed", event_hash: HEAD } };
    notice.user = null;
    const calls = [];
    let resolveCancel;
    const cancelled = structuredClone(notice);
    cancelled.status = "cancelled"; cancelled.notification.status = "cancelled";
    const client = new ConversationClient({
      orchestratorClient: new FakeOrchestratorClient(),
      applicationClient: applicationClient({ async invoke(path, options) {
        if (path === "/orchestrators/chat") {
          calls.push(options.body);
          return new Promise(resolve => { resolveCancel = resolve; });
        }
        return transcript({ turns: [calls.length ? cancelled : notice] });
      } })
    });
    try {
      const handle = await client.open("rocko");
      client.setDraft(handle, "Preserve this draft");
      assert.equal(client.state(handle).stopAllowed, true);
      const pending = client.cancel(handle);
      assert.equal(await client.cancel(handle), false);
      resolveCancel({ capsule_id: "rocko", session_id: "session-rocko", request_id: requestId,
        status: "cancelled", accepted: true });
      assert.equal(await pending, true);
      assert.deepEqual(calls, [{ action: "cancel", capsule_id: "rocko", request_id: requestId }]);
      assert.equal(client.state(handle).turns[0].status, "cancelled");
      assert.equal(client.state(handle).composerDraft, "Preserve this draft");
      assert.equal(client.state(handle).stopAllowed, false);
    } finally { client.disposeAll(); }
  });
}

test("Stop waits a bounded time for confirmation before aborting and reconciling", async () => {
  const requestId = "request-cancel";
  let reads = 0;
  let streamSignal;
  let confirmationTimeout;
  const cancelCalls = [];
  const app = applicationClient({
    async invoke(path, options) {
      if (path === "/orchestrators/chat") {
        cancelCalls.push(options.body);
        return {
          capsule_id: "rocko",
          session_id: "session-rocko",
          request_id: requestId,
          status: "cancel_requested",
          accepted: true
        };
      }
      reads += 1;
      return reads === 1
        ? transcript()
        : transcript({ turns: [turn({ requestId, status: "cancelled" })] });
    },
    async stream(_path, options) {
      streamSignal = options.signal;
      return new Promise((_resolve, reject) => {
        options.signal.addEventListener(
          "abort",
          () => reject(new DOMException("Aborted", "AbortError")),
          { once: true }
        );
      });
    }
  });
  const client = new ConversationClient({
    applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => requestId,
    setTimeoutImpl: (callback, delay) => {
      assert.equal(delay, 5000);
      confirmationTimeout = callback;
      return 1;
    },
    clearTimeoutImpl: () => {}
  });
  const handle = await client.open("rocko");
  const sending = client.send(handle, "Stop this turn");
  await turnOfEventLoop();
  assert.equal(streamSignal.aborted, false);
  assert.equal(await client.cancel(handle), true);
  assert.equal(streamSignal.aborted, false);
  confirmationTimeout();
  await sending;

  assert.deepEqual(cancelCalls, [{
    action: "cancel",
    capsule_id: "rocko",
    request_id: requestId
  }]);
  assert.equal(streamSignal.aborted, true);
  assert.equal(client.state(handle).phase, "ready");
  assert.equal(client.state(handle).turns[0].status, "cancelled");
});

test("Stop receives terminal cancellation and clears its timer without aborting the stream", async () => {
  const requestId = "request-confirmed-stop";
  let reads = 0;
  let finishStream;
  let signal;
  const cleared = [];
  const created = [];
  let nextTimer = 7;
  const client = new ConversationClient({
    applicationClient: applicationClient({
      async invoke(path) {
        if (path === "/orchestrators/chat") return {
          capsule_id: "rocko", session_id: "session-rocko", request_id: requestId,
          status: "cancel_requested", accepted: true
        };
        return ++reads === 1 ? transcript() : transcript({ turns: [turn({ requestId, status: "cancelled" })] });
      },
      stream(_path, options) {
        signal = options.signal;
        return new Promise((_resolve, reject) => { finishStream = reject; });
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => requestId,
    setTimeoutImpl: (_callback, delay) => { created.push({ id: nextTimer, delay }); return nextTimer++; },
    clearTimeoutImpl: (id) => cleared.push(id)
  });
  const handle = await client.open("rocko");
  const pending = client.send(handle, "Stop when requested");
  await turnOfEventLoop();
  await client.cancel(handle);
  assert.equal(signal.aborted, false);
  finishStream(new Error("Server confirmed cancellation"));
  await pending;
  assert.equal(signal.aborted, false);
  // The open-stream watch (id 7) and the Stop confirmation timer (id 8) are each cleared exactly once.
  assert.deepEqual(created.map((timer) => timer.id), [7, 8]);
  assert.deepEqual(cleared.slice().sort((a, b) => a - b), [7, 8]);
  assert.equal(client.state(handle).activityTurns.at(-1).status, "cancelled");
  assert.equal(client.state(handle).phase, "ready");
});

test("an ambiguous stream failure reconciles to unresolved and never replays the POST", async () => {
  const requestId = "request-unknown";
  let reads = 0;
  let streamCalls = 0;
  const unresolved = turn({ requestId, status: "unresolved" });
  const client = new ConversationClient({
    applicationClient: applicationClient({
      invoke: async () => (++reads === 1 ? transcript() : transcript({ turns: [unresolved] })),
      stream: async () => {
        streamCalls += 1;
        throw new ApplicationClientError("connection lost", {
          code: "ui.stream_response_invalid"
        });
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => requestId
  });
  const handle = await client.open("rocko");

  await assert.rejects(client.send(handle, "Was this accepted?"), /connection lost/);
  assert.equal(streamCalls, 1);
  assert.equal(client.state(handle).phase, "unresolved");
  assert.equal(client.state(handle).activeTurn, null);
  assert.equal(client.state(handle).sendAllowed, false);
  assert.equal(client.state(handle).turns[0].status, "unresolved");
});

for (const policy of ["routing", "system"]) {
  test(`typed ${policy} policy rejection is definite and never replays`, async () => {
    let reads = 0, posts = 0;
    const client = new ConversationClient({
      applicationClient: applicationClient({
        invoke: async () => { reads += 1; return transcript(); },
        stream: async () => {
          posts += 1;
          throw new ApplicationClientError("Request blocked before model execution", {
            code: `orchestrators.chat.${policy}_policy_rejected`, status: 409
          });
        }
      }),
      orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => "policy-blocked"
    });
    try {
      const handle = await client.open("rocko");
      await assert.rejects(client.send(handle, "Keep my work"), /blocked before model execution/);
      const state = client.state(handle);
      assert.equal(state.phase, "failed");
      assert.equal(state.activityTurns.at(-1).status, "failed");
      assert.equal(state.activeTurn, null);
      assert.equal(state.sendAllowed, false);
      assert.equal(posts, 1);
      assert.equal(reads, 1, "no uncertainty reconciliation for the definite host rejection");
      assert.equal(state.turns.length, 0, "no invented canonical turn");
    } finally { client.disposeAll(); }
  });
}

for (const failure of [
  { code: "orchestrators.chat.conflict", status: 409 },
  { code: "orchestrators.chat.routing_policy_rejected", status: 503 }
]) {
  test(`unproven policy failure ${failure.code}/${failure.status} still reconciles`, async () => {
    let reads = 0, posts = 0;
    const client = new ConversationClient({
      applicationClient: applicationClient({
        invoke: async () => { reads += 1; return transcript(); },
        stream: async () => {
          posts += 1;
          throw new ApplicationClientError("routing policy does not match", failure);
        }
      }),
      orchestratorClient: new FakeOrchestratorClient(), requestIdFactory: () => "policy-unproven"
    });
    try {
      const handle = await client.open("rocko");
      await assert.rejects(client.send(handle, "Keep my work"), /routing policy/);
      assert.equal(client.state(handle).phase, "unresolved");
      assert.equal(client.state(handle).activityTurns.at(-1).status, "unconfirmed");
      assert.equal(client.state(handle).sendAllowed, false);
      assert.equal(posts, 1);
      assert.equal(reads, 2);
    } finally { client.disposeAll(); }
  });
}

test("canonical terminal transcript truth resolves an ambiguous stream failure", async () => {
  const requestId = "request-confirmed-after-drop";
  let reads = 0;
  const client = new ConversationClient({
    applicationClient: applicationClient({
      invoke: async () => (++reads === 1
        ? transcript()
        : transcript({
          turns: [turn({ requestId, prompt: "Finish despite drop", answer: "Durable answer" })]
        })),
      stream: async () => {
        throw new ApplicationClientError("connection lost after commit", {
          code: "ui.stream_response_invalid"
        });
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => requestId
  });
  const handle = await client.open("rocko");

  const state = await client.send(handle, "Finish despite drop");
  assert.equal(state.phase, "ready");
  assert.equal(state.error, null);
  assert.equal(state.activeTurn, null);
  assert.equal(state.turns[0].assistant.content, "Durable answer");
});

test("view unsubscribe and orchestrator switching do not cancel a live turn; disposal does", async () => {
  const signals = new Map();
  const app = applicationClient({
    invoke: async (path) => {
      const capsuleId = new URL(path, "http://local").searchParams.get("capsule_id");
      return transcript({ capsuleId, sessionId: `session-${capsuleId}` });
    },
    stream: async (_path, options) => {
      signals.set(options.body.capsule_id, options.signal);
      return new Promise((_resolve, reject) => {
        options.signal.addEventListener(
          "abort",
          () => reject(new DOMException("Aborted", "AbortError")),
          { once: true }
        );
      });
    }
  });
  const ids = ["request-a", "request-b"];
  const client = new ConversationClient({
    applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => ids.shift()
  });
  const first = await client.open("agent-a");
  const unsubscribe = client.subscribe(first, () => {});
  const sending = client.send(first, "Continue while hidden").catch((error) => error);
  await turnOfEventLoop();
  unsubscribe();
  await client.open("agent-b");
  assert.equal(signals.get("agent-a").aborted, false);

  client.disposeAll();
  assert.equal(signals.get("agent-a").aborted, true);
  assert.equal((await sending).name, "AbortError");
});

function liveChats(silent = new Set()) {
  const signals = new Map();
  const endings = new Map();
  const running = new Set();
  const app = applicationClient({
    invoke: async (path) => {
      const url = new URL(path, "http://local");
      const capsuleId = url.searchParams.get("capsule_id");
      if (url.searchParams.get("action") === "chat_work_activity") {
        return { capsule_id: capsuleId, active_requests: [] };
      }
      return transcript({ capsuleId, sessionId: `session-${capsuleId}` });
    },
    stream: async (_path, options) => {
      const capsuleId = options.body.capsule_id;
      signals.set(capsuleId, options.signal);
      running.add(capsuleId);
      if (!silent.has(capsuleId)) options.onEvent({ sequence: 1, eventType: "content.delta", data: { delta: "Working", observed_model: "fixture-model", finish_reason: null } });
      return new Promise((resolve, reject) => {
        endings.set(capsuleId, resolve);
        options.signal.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")), { once: true });
      });
    }
  });
  let count = 0;
  const client = new ConversationClient({
    applicationClient: app,
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => `request-${++count}`
  });
  return { client, signals, running };
}

async function startHidden(fixture, capsuleId) {
  const handle = await fixture.client.open(capsuleId);
  const unsubscribe = fixture.client.subscribe(handle, () => {});
  const sending = fixture.client.send(handle, "Keep going").then(() => "resolved", (error) => error);
  await turnOfEventLoop();
  unsubscribe();
  return { handle, sending };
}

test("a fifth chat opens with four running, and the oldest hidden one lets its stream go", async () => {
  const fixture = liveChats();
  const first = await startHidden(fixture, "agent-a");
  for (const capsuleId of ["agent-b", "agent-c", "agent-d"]) await startHidden(fixture, capsuleId);
  const fifth = await fixture.client.open("agent-e");
  assert.equal(fixture.client.state(fifth).phase, "ready");
  assert.equal(fixture.signals.get("agent-a").aborted, true);
  assert.equal(fixture.signals.get("agent-b").aborted, false);
  assert.equal(await first.sending, "resolved");
  const released = fixture.client.state(first.handle);
  assert.equal(released.phase, "cold");
  assert.equal(released.activeTurn, null);
  assert.equal(fixture.client.hotSize, 4);
  fixture.client.disposeAll();
});

test("a released chat reads its saved state when it comes back", async () => {
  const fixture = liveChats();
  const first = await startHidden(fixture, "agent-a");
  for (const capsuleId of ["agent-b", "agent-c", "agent-d"]) await startHidden(fixture, capsuleId);
  const fifth = await fixture.client.open("agent-e");
  await first.sending;
  const back = await fixture.client.open("agent-a");
  assert.equal(back, first.handle);
  assert.equal(fixture.client.state(back).phase, "ready");
  // An idle chat cools before a running one has to let go.
  assert.equal(fixture.client.state(fifth).phase, "cold");
  assert.equal(fixture.signals.get("agent-b").aborted, false);
  fixture.client.disposeAll();
});

test("the chat on screen and a chat being stopped keep their streams", async () => {
  const fixture = liveChats();
  const seen = await fixture.client.open("agent-a");
  const unsubscribe = fixture.client.subscribe(seen, () => {});
  const sending = fixture.client.send(seen, "On screen").catch((error) => error);
  await turnOfEventLoop();
  const stopping = await startHidden(fixture, "agent-b");
  fixture.client._resolveHandle(stopping.handle).activeTurn.cancelRequested = true;
  await startHidden(fixture, "agent-c");
  await startHidden(fixture, "agent-d");
  await fixture.client.open("agent-e");
  assert.equal(fixture.signals.get("agent-a").aborted, false);
  assert.equal(fixture.signals.get("agent-b").aborted, false);
  assert.equal(fixture.signals.get("agent-c").aborted, true);
  unsubscribe();
  fixture.client.disposeAll();
  await sending;
});

test("a chat whose stream has delivered nothing keeps it, so a message can't be lost before it reaches the host", async () => {
  const fixture = liveChats(new Set(["agent-a"]));
  const first = await startHidden(fixture, "agent-a");
  for (const capsuleId of ["agent-b", "agent-c", "agent-d"]) await startHidden(fixture, capsuleId);
  await fixture.client.open("agent-e");
  assert.equal(fixture.signals.get("agent-a").aborted, false);
  assert.equal(fixture.signals.get("agent-b").aborted, true);
  assert.equal(fixture.client.state(first.handle).phase, "streaming");
  fixture.client.disposeAll();
});

test("with no chat free to let go there is still a plain refusal", async () => {
  const fixture = liveChats();
  const held = [];
  for (const capsuleId of ["agent-a", "agent-b", "agent-c", "agent-d"]) {
    const handle = await fixture.client.open(capsuleId);
    held.push(fixture.client.subscribe(handle, () => {}));
    fixture.client.send(handle, "On screen").catch(() => {});
    await turnOfEventLoop();
  }
  await assert.rejects(fixture.client.open("agent-e"), /all hot conversations are active/);
  held.forEach((release) => release());
  fixture.client.disposeAll();
});

test("retained state never exceeds the 200-message browser bound", async () => {
  const turns = [];
  for (let index = 0; index < 100; index += 1) {
    turns.push(turn({
      requestId: `request-${index}`,
      firstSequence: index * 5 + 1,
      prompt: `Question ${index}`,
      answer: `Answer ${index}`
    }));
  }
  const client = new ConversationClient({
    applicationClient: applicationClient({
      invoke: async (path) => {
        const older = new URL(path, "http://local").searchParams.has("before_sequence");
        return older
          ? transcript({ turns: turns.slice(0, 50), streamSequence: 500 })
          : transcript({
            turns: turns.slice(50),
            hasOlder: true,
            olderBeforeSequence: turns[50].first_sequence,
            streamSequence: 500
          });
      }
    }),
    orchestratorClient: new FakeOrchestratorClient()
  });
  const handle = await client.open("rocko");
  await client.loadOlder(handle);

  assert.equal(client.state(handle).messageCount, 200);
  assert.equal(client.state(handle).turns.length, 100);
  assert.equal(CONVERSATION_CLIENT_LIMITS.maxMessages, 200);
});

test("starting a live turn reserves two message slots without exceeding the browser bound", async () => {
  const turns = [];
  for (let index = 0; index < 100; index += 1) {
    turns.push(turn({
      requestId: `bounded-${index}`,
      firstSequence: index * 5 + 1,
      prompt: `Question ${index}`,
      answer: `Answer ${index}`
    }));
  }
  let streamSignal;
  const client = new ConversationClient({
    applicationClient: applicationClient({
      invoke: async (path) => {
        const older = new URL(path, "http://local").searchParams.has("before_sequence");
        return older
          ? transcript({ turns: turns.slice(0, 50), streamSequence: 500 })
          : transcript({
            turns: turns.slice(50),
            hasOlder: true,
            olderBeforeSequence: turns[50].first_sequence,
            streamSequence: 500
          });
      },
      stream: async (_path, options) => {
        streamSignal = options.signal;
        return new Promise((_resolve, reject) => {
          options.signal.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true }
          );
        });
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => "bounded-live-request"
  });
  const handle = await client.open("rocko");
  await client.loadOlder(handle);
  const sending = client.send(handle, "One more bounded turn").catch((error) => error);
  await turnOfEventLoop();

  const live = client.state(handle);
  assert.equal(live.messageCount, CONVERSATION_CLIENT_LIMITS.maxMessages);
  assert.equal(live.turns.length, 99);
  assert.equal(live.activeTurn.requestId, "bounded-live-request");
  client.disposeAll();
  assert.equal(streamSignal.aborted, true);
  assert.equal((await sending).name, "AbortError");
});

for (const isProduction of [false, true]) {
test(`${isProduction ? "Production stage" : "Workflow"} approval resumes owned work without sending a user prompt`, async () => {
  const identityKey = isProduction ? "production_id" : "workflow_id";
  const identity = isProduction ? "saved-production" : "workflow-notice";
  const requestId = "request-approved";
  const invocationId = "invocation-1";
  const invocationSha256 = "c".repeat(64);
  const waiting = turn({
    requestId,
    status: "waiting_approval",
    prompt: "Apply the reviewed change",
    pause: { pause_id: invocationId, reason: "exact_tool_approval_required" }
  });
  const completed = turn({
    requestId,
    prompt: "Apply the reviewed change",
    answer: "The reviewed change completed"
  });
  for (const value of [waiting, completed]) {
    value.notification = { ...value.user, [identityKey]: identity, status: isProduction ? "awaiting_review" : "accepted",
      source: { stream_id: "workflow-completion-stream", event_id: "completion-event", event_hash: HEAD } };
    value.user = null;
  }
  const invocation = {
    schema_version: "1.0.0",
    invocation_id: invocationId,
    operation_id: "operation-1",
    workload_id: "workload-1",
    workload_attempt: 1,
    tool_id: "application.fixture.write",
    tool_version: "1.0.0",
    arguments: { payload_json: "{\"value\":7}" },
    routing_receipt_sha256: "d".repeat(64),
    role_id: "worker",
    selected_skill_ids: ["fixture-skill"],
    lease_id: "lease-1",
    fencing_token: 1,
    created_at_ns: 10
  };
  const pending = {
    schema_version: "1.0.0",
    invocation,
    invocation_sha256: invocationSha256,
    definition_sha256: "e".repeat(64),
    catalog_sha256: "f".repeat(64),
    requested_at_ns: 11,
    request_event_hash: "1".repeat(64)
  };
  const calls = [];
  let transcriptReads = 0;
  const client = new ConversationClient({
    applicationClient: applicationClient({
      async invoke(path, options) {
        if (path !== "/orchestrators/chat") {
          transcriptReads += 1;
          return transcriptReads === 1
            ? transcript({ turns: [waiting] })
            : transcript({ turns: [completed] });
        }
        calls.push(options.body);
        if (options.body.action === "pending") {
          return { operation_id: "operation-1", pending: [pending] };
        }
        if (options.body.action === "approve") {
          return {
            approval: {
              schema_version: "1.0.0",
              approval_id: options.body.approval_id,
              invocation_sha256: invocationSha256,
              approved_by: "user",
              granted_at_ns: 12,
              expires_at_ns: options.body.expires_at_ns
            },
            invocation,
            invocation_sha256: invocationSha256,
            resume_required: true
          };
        }
        if (options.body.action === "resume_notification") {
          return { capsule_id: "rocko", request_id: requestId, [identityKey]: identity, status: "resume_requested" };
        }
        throw new Error(`unexpected action ${options.body.action}`);
      },
      async stream() { throw new Error("notification must not resend user chat"); }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    nowImpl: () => 1_000
  });
  const handle = await client.open("rocko");
  const review = await client.pendingApproval(handle);

  assert.equal(review.invocation.toolId, "application.fixture.write");
  assert.deepEqual(review.invocation.arguments, { payload_json: '{"value":7}' });
  await client.approve(handle, {
    invocationId: review.invocation.invocationId,
    expectedInvocationSha256: review.invocationSha256,
    approvalId: "approval-1"
  });

  assert.deepEqual(calls.map((item) => item.action), ["pending", "pending", "approve", "resume_notification"]);
  assert.equal(calls[2].request_id, requestId);
  assert.equal(calls[2].expected_invocation_sha256, invocationSha256);
  assert.equal(calls[3].request_id, requestId);
  assert.equal(calls[3][identityKey], identity);
  assert.equal(Object.hasOwn(calls[3], "prompt"), false);
  assert.equal(client.state(handle).turns[0].user, null);
  assert.equal(client.state(handle).messageCount, 2);
  assert.equal(client.state(handle).turns[0].status, "completed");
  assert.equal(client.state(handle).phase, "ready");
});
}

test("notification-only turns count toward the retained message bound", async () => {
  const turns = [];
  for (let index = 0; index < 100; index += 1) {
    const value = turn({
      requestId: `notice-${index}`,
      firstSequence: index * 5 + 1,
      prompt: `Notice ${index}`,
      answer: `Answer ${index}`
    });
    value.notification = { ...value.user, workflow_id: `workflow-${index}`, status: "cancelled",
      source: { stream_id: "workflow-completion-stream", event_id: `completion-${index}`, event_hash: HEAD } };
    value.user = null;
    turns.push(value);
  }
  let streamSignal;
  const client = new ConversationClient({
    applicationClient: applicationClient({
      invoke: async (path) => {
        const older = new URL(path, "http://local").searchParams.has("before_sequence");
        return older
          ? transcript({ turns: turns.slice(0, 50), streamSequence: 500 })
          : transcript({
            turns: turns.slice(50),
            hasOlder: true,
            olderBeforeSequence: turns[50].first_sequence,
            streamSequence: 500
          });
      },
      stream: async (_path, options) => {
        streamSignal = options.signal;
        return new Promise((_resolve, reject) => {
          options.signal.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true }
          );
        });
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => "notice-live-request"
  });
  const handle = await client.open("rocko");
  await client.loadOlder(handle);
  assert.equal(client.state(handle).messageCount, CONVERSATION_CLIENT_LIMITS.maxMessages);
  const sending = client.send(handle, "One more turn after notices").catch((error) => error);
  await turnOfEventLoop();

  const live = client.state(handle);
  assert.equal(live.messageCount, CONVERSATION_CLIENT_LIMITS.maxMessages);
  assert.equal(live.turns.length, 99);
  client.disposeAll();
  assert.equal(streamSignal.aborted, true);
  assert.equal((await sending).name, "AbortError");
});

function approvedResumeDeferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

async function approvedResumeFixture(t, {modelBackup = false,  notification = false, applicationUpdate = false, status, onStatus } = {}) {
  const requestId = "saved-approved-request";
  const invocationId = "saved-approved-invocation";
  const prompt = "  Resume the exact saved task.\nKeep its original spacing.  ";
  const calls = [];
  let factoryCalls = 0;
  const makeTurn = (changes = {}) => {
    const value = turn({ requestId, prompt, status: "waiting_approval",
      pause: { pause_id: invocationId, reason: "exact_tool_approval_required" }, ...changes });
    if (notification) {
      value.notification = { ...value.user,
        ...(modelBackup ? {model_backup_id: "saved-model-backup", status: "carrying_on", line: "grok-4.7 went quiet. Carrying on with deepseek-flash."}
          : applicationUpdate ? {application_update_id: "saved-source-update", status: "completed"}
          : {workflow_id: "saved-approved-workflow", status: "accepted"}),
        source: { stream_id: "saved-completion-stream", event_id: "saved-completion-event", event_hash: HEAD } };
      value.user = null;
    }
    return value;
  };
  let savedTurn = makeTurn();
  const client = new ConversationClient({
    applicationClient: applicationClient({
      async invoke(path, options) {
        if (path !== "/orchestrators/chat") return transcript({ turns: [savedTurn] });
        assert.equal(options.method, "POST");
        calls.push({ kind: "invoke", body: options.body });
        if (options.body.action === "pending") return { operation_id: "saved-operation", pending: [] };
        if (options.body.action === "status") {
          return onStatus ? onStatus() : status ?? { state: "approved", receipt: null, pending: null };
        }
        if (options.body.action === "resume_notification") {
          savedTurn = makeTurn({ status: "completed", pause: null });
          return { capsule_id: "rocko", request_id: requestId,
            ...(modelBackup ? {model_backup_id: "saved-model-backup"}
              : applicationUpdate ? {application_update_id: "saved-source-update"}
              : {workflow_id: "saved-approved-workflow"}), status: "resume_requested" };
        }
        throw new Error(`Unexpected approval effect: ${options.body.action}`);
      },
      async stream(path, options) {
        assert.equal(path, "/orchestrators/chat");
        assert.equal(options.method, "POST");
        assert.equal(notification, false, "notification resumes must never send user chat");
        calls.push({ kind: "stream", body: options.body });
        savedTurn = makeTurn({ status: "completed", pause: null });
        return { result: completedOutcome(requestId), eventCount: 1 };
      }
    }),
    orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => { factoryCalls += 1; throw new Error("Resume must not create a request ID"); }
  });
  t.after(() => client.disposeAll());
  const handle = await client.open("rocko");
  return { client, handle, calls, requestId, invocationId, prompt,
    factoryCalls: () => factoryCalls,
    setTurn: (changes) => { savedTurn = makeTurn(changes); } };
}

test("approved-resume reload rechecks approval and preserves exact saved input and unsent drafts", async (t) => {
  const f = await approvedResumeFixture(t);
  f.client.setDraft(f.handle, "An unsent next message");
  f.client.setIsolatedBuildDraft(f.handle, 2);
  f.client.setReviewCandidateDraft(f.handle, "saved-candidate");
  f.client.setQualifySavedCandidateDraft(f.handle, true);
  f.client.setWorkspaceTaskDraft(f.handle, { enabled: true, experimentId: "copy-next",
    paths: "next.py", maxWrites: "1", maxRuns: "1",
    commands: [{ arguments: "test_next.py", timeout: "5" }] });
  const before = f.client.state(f.handle);
  const review = await f.client.pendingApproval(f.handle);
  assert.deepEqual(review, { requestId: f.requestId, invocationId: f.invocationId, alreadyApproved: true });
  assert.ok(Object.isFrozen(review));
  await f.client.resumeApproved(f.handle, review);
  assert.deepEqual(f.calls.map(({ body }) => body.action), ["pending", "status", "status", "send"]);
  const expectedStatus = { action: "status", capsule_id: "rocko",
    request_id: f.requestId, invocation_id: f.invocationId };
  assert.deepEqual(f.calls[1].body, expectedStatus);
  assert.deepEqual(f.calls[2].body, expectedStatus);
  assert.deepEqual(f.calls[3].body, { action: "send", capsule_id: "rocko",
    request_id: f.requestId, prompt: f.prompt, stream: true });
  const after = f.client.state(f.handle);
  for (const field of ["composerDraft", "isolatedBuildDraft", "reviewCandidateDraft",
    "qualifySavedCandidateDraft", "workspaceTaskDraft"]) assert.deepEqual(after[field], before[field], field);
  assert.equal(f.factoryCalls(), 0);
  assert.equal(after.turns.length, 1);
  assert.equal(after.turns[0].requestId, f.requestId);
  assert.equal(after.turns[0].status, "completed");
});

test("approved-resume rejects nonapproved or malformed status without dispatch", async (t) => {
  const cases = {
    required: { state: "approval_required", receipt: null, pending: null },
    missing: { state: "missing", receipt: null, pending: null },
    terminal: { state: "completed", receipt: null, pending: null },
    receipt: { state: "approved", receipt: {}, pending: null },
    pending: { state: "approved", receipt: null, pending: {} },
    omitted: { state: "approved", receipt: null },
    extra: { state: "approved", receipt: null, pending: null, trusted: true },
    malformed: null
  };
  for (const [name, response] of Object.entries(cases)) {
    for (const method of ["pendingApproval", "resumeApproved"]) {
      await t.test(`${method} ${name}`, async (subtest) => {
        const f = await approvedResumeFixture(subtest, { onStatus: () => response });
        await assert.rejects(f.client[method](f.handle,
          { requestId: f.requestId, invocationId: f.invocationId }), ConversationClientError);
        assert.ok(f.calls.every(({ body }) => ["pending", "status"].includes(body.action)));
        assert.equal(f.factoryCalls(), 0);
      });
    }
  }
});

test("a model backup turn carries its plain line and resumes by its own identity", async (t) => {
  const f = await approvedResumeFixture(t, {notification: true, modelBackup: true});
  assert.equal(f.client.state(f.handle).turns[0].notification.line, "grok-4.7 went quiet. Carrying on with deepseek-flash.");
  assert.equal(f.client.state(f.handle).turns[0].notification.modelBackupId, "saved-model-backup");
  const review = await f.client.pendingApproval(f.handle);
  await f.client.resumeApproved(f.handle, review);
  assert.deepEqual(f.calls.at(-1).body, {action: "resume_notification", capsule_id: "rocko",
    request_id: f.requestId, model_backup_id: "saved-model-backup"});
});

test("application update approval resumes the exact notification without a user message", async (t) => {
  const f = await approvedResumeFixture(t, {notification: true, applicationUpdate: true});
  f.client.setDraft(f.handle, "Keep this unsent");
  const review = await f.client.pendingApproval(f.handle);
  await f.client.resumeApproved(f.handle, review);
  assert.deepEqual(f.calls.at(-1).body, {action: "resume_notification", capsule_id: "rocko",
    request_id: f.requestId, application_update_id: "saved-source-update"});
  assert.equal(f.calls.some(x => x.kind === "stream"), false);
  assert.equal(f.factoryCalls(), 0);
  assert.equal(f.client.state(f.handle).composerDraft, "Keep this unsent");
});

for (const status of ["completed", "rolled_back"]) {
  test(`installed source ${status} notice is readable alongside retained user turns`, async () => {
    const prior = turn({requestId: "original-source-task", firstSequence: 1});
    const notice = turn({requestId: "native-result", firstSequence: 7});
    notice.notification = {...notice.user, application_update_id: "source-update-one", status,
      source: {stream_id: "source-stream", event_id: "result-event", event_hash: HEAD}};
    notice.user = null;
    const client = new ConversationClient({orchestratorClient: new FakeOrchestratorClient(),
      applicationClient: applicationClient({invoke: async () => transcript({streamSequence: 10, turns: [prior, notice]})})});
    try {
      const handle = await client.open("rocko");
      const saved = client.state(handle).turns[1];
      assert.equal(saved.notification.applicationUpdateId, "source-update-one");
      assert.equal(saved.notification.status, status);
      assert.equal(saved.user, null);
    } finally {client.disposeAll();}
  });
}

test("mailbox wake notice is readable alongside retained user turns and carries wake identity", async () => {
  const prior = turn({requestId: "original-user-turn", firstSequence: 1});
  const wake = turn({requestId: "mailbox-wake-1", firstSequence: 7});
  wake.notification = {
    ...wake.user,
    wake_id: "wake-" + "a".repeat(40),
    message_ids: ["msg-1", "msg-2"],
    message_count: 2,
    hop_count: 1,
    status: "delivered",
    source: {stream_id: "session:agent_graph", event_id: "enqueue-event-2", event_hash: HEAD}
  };
  wake.user = null;
  const client = new ConversationClient({orchestratorClient: new FakeOrchestratorClient(),
    applicationClient: applicationClient({invoke: async () => transcript({streamSequence: 10, turns: [prior, wake]})})});
  try {
    const handle = await client.open("rocko");
    const saved = client.state(handle).turns[1];
    assert.equal(saved.notification.wakeId, "wake-" + "a".repeat(40));
    assert.deepEqual(saved.notification.messageIds, ["msg-1", "msg-2"]);
    assert.equal(saved.notification.messageCount, 2);
    assert.equal(saved.notification.hopCount, 1);
    assert.equal(saved.notification.status, "delivered");
    assert.equal(saved.user, null);
  } finally {client.disposeAll();}

  const badWake = turn({requestId: "mailbox-wake-bad-hop", firstSequence: 7});
  badWake.notification = {...wake.notification, hop_count: 33};
  badWake.user = null;
  const badClient = new ConversationClient({orchestratorClient: new FakeOrchestratorClient(),
    applicationClient: applicationClient({invoke: async () => transcript({streamSequence: 10, turns: [badWake]})})});
  try {
    await assert.rejects(() => badClient.open("rocko"), /bounded integer/);
  } finally {badClient.disposeAll();}
});

test("approved-resume rejects changed pause, terminal turn, or refreshed epoch during status read", async (t) => {
  for (const [name, changes] of Object.entries({
    pause: { pause: { pause_id: "replacement-invocation", reason: "exact_tool_approval_required" } },
    terminal: { status: "completed", pause: null },
    epoch: {}
  })) {
    await t.test(name, async (subtest) => {
      const gate = approvedResumeDeferred();
      const f = await approvedResumeFixture(subtest, { onStatus: () => gate.promise });
      const resumed = f.client.resumeApproved(f.handle,
        { requestId: f.requestId, invocationId: f.invocationId }).catch((error) => error);
      assert.equal(f.client.state(f.handle).phase, "reconciling");
      f.setTurn(changes);
      await f.client.refresh(f.handle);
      const refreshed = f.client.state(f.handle);
      gate.resolve({ state: "approved", receipt: null, pending: null });
      assert.ok(await resumed instanceof ConversationClientError);
      assert.deepEqual(f.calls.map(({ body }) => body.action), ["status"]);
      assert.equal(f.client.state(f.handle).phase, refreshed.phase);
      assert.deepEqual(f.client.state(f.handle).turns, refreshed.turns);
    });
  }
});

test("approved-resume owns the waiting turn synchronously so concurrent calls dispatch once", async (t) => {
  const gate = approvedResumeDeferred();
  const f = await approvedResumeFixture(t, { onStatus: () => gate.promise });
  const selection = { requestId: f.requestId, invocationId: f.invocationId };
  const first = f.client.resumeApproved(f.handle, selection);
  assert.equal(f.client.state(f.handle).phase, "reconciling");
  await assert.rejects(f.client.resumeApproved(f.handle, selection), ConversationClientError);
  assert.deepEqual(f.calls.map(({ body }) => body.action), ["status"]);
  gate.resolve({ state: "approved", receipt: null, pending: null });
  await first;
  assert.deepEqual(f.calls.map(({ body }) => body.action), ["status", "send"]);
  assert.equal(f.factoryCalls(), 0);
});

test("approved-resume rejects stale selected identities before reading or dispatching", async (t) => {
  for (const [name, selection] of Object.entries({
    request: { requestId: "another-request", invocationId: "saved-approved-invocation" },
    invocation: { requestId: "saved-approved-request", invocationId: "another-invocation" }
  })) {
    await t.test(name, async (subtest) => {
      const f = await approvedResumeFixture(subtest);
      await assert.rejects(f.client.resumeApproved(f.handle, selection), ConversationClientError);
      assert.equal(f.calls.length, 0);
      assert.equal(f.client.state(f.handle).phase, "waiting_approval");
    });
  }
});

test("approved-resume notification uses only exact owned resume without a fabricated prompt", async (t) => {
  const f = await approvedResumeFixture(t, { notification: true });
  f.client.setDraft(f.handle, "Preserve my next message");
  const review = await f.client.pendingApproval(f.handle);
  await f.client.resumeApproved(f.handle, review);
  assert.deepEqual(f.calls.map(({ body }) => body.action), ["pending", "status", "status", "resume_notification"]);
  assert.deepEqual(f.calls.at(-1), { kind: "invoke", body: { action: "resume_notification",
    capsule_id: "rocko", request_id: f.requestId, workflow_id: "saved-approved-workflow" } });
  assert.equal(f.factoryCalls(), 0);
  const state = f.client.state(f.handle);
  assert.equal(state.composerDraft, "Preserve my next message");
  assert.equal(state.turns.length, 1);
  assert.equal(state.turns[0].user, null);
  assert.equal(state.turns[0].notification.workflowId, "saved-approved-workflow");
  assert.equal(state.turns[0].status, "completed");
});


test("approved-resume stale approval submission never implicitly resumes or grants again", async (t) => {
  const f = await approvedResumeFixture(t);
  await assert.rejects(f.client.approve(f.handle, {
    invocationId: f.invocationId,
    expectedInvocationSha256: "9".repeat(64),
    approvalId: "stale-review-approval"
  }), (error) => error instanceof ConversationClientError
      && error.code === "conversation.approval_already_saved");
  assert.deepEqual(f.calls.map(({ body }) => body.action), ["pending", "status"]);
  assert.equal(f.factoryCalls(), 0);
  assert.equal(f.client.state(f.handle).phase, "waiting_approval");
});

test("approved-resume pending fallback rejects a changed pause while saved status loads", async (t) => {
  const gate = approvedResumeDeferred();
  const f = await approvedResumeFixture(t, { onStatus: () => gate.promise });
  const reviewed = f.client.pendingApproval(f.handle).catch((error) => error);
  await turnOfEventLoop();
  assert.deepEqual(f.calls.map(({ body }) => body.action), ["pending", "status"]);
  f.setTurn({ pause: { pause_id: "newer-pause", reason: "exact_tool_approval_required" } });
  await f.client.refresh(f.handle);
  gate.resolve({ state: "approved", receipt: null, pending: null });
  const error = await reviewed;
  assert.ok(error instanceof ConversationClientError);
  assert.equal(error.code, "conversation.stale_result");
  assert.equal(f.client.state(f.handle).turns[0].pause.pauseId, "newer-pause");
  assert.equal(f.calls.length, 2);
});

test("expired turn approval never sends a grant or resumes work", async t => {
  const calls = [];
  const waiting = turn({ requestId: "expired-turn", status: "waiting_approval", prompt: "Make a video",
    pause: { pause_id: "expired-call", reason: "exact_tool_approval_required" } });
  const client = new ConversationClient({
    applicationClient: applicationClient({ async invoke(path, options) {
      if (path !== "/orchestrators/chat") return transcript({ turns: [waiting] });
      calls.push(options.body.action);
      assert.equal(options.body.action, "pending");
      return { operation_id: "expired-operation", pending: [],
        approval_window: { deadline_at_ms: 1000, expired: true } };
    } }), orchestratorClient: new FakeOrchestratorClient()
  });
  t.after(() => client.disposeAll());
  const handle = await client.open("rocko");
  await assert.rejects(client.pendingApproval(handle), { code: "conversation.approval_expired" });
  await assert.rejects(client.approve(handle, { invocationId: "expired-call",
    expectedInvocationSha256: "c".repeat(64), approvalId: "approval-expired" }),
    { code: "conversation.approval_expired" });
  assert.deepEqual(calls, ["pending", "pending"]);
});

test("expired closure metadata distinguishes closed and busy without granting work", async t => {
  const cases = [
    [{turn_closed:true}, true, "conversation.approval_expired", /is closed/],
    [{turn_closed:false,close_deferred:"session_busy"}, true, "conversation.approval_expired", /waiting for active work/],
    [{turn_closed:true,close_deferred:"session_busy"}, true, "conversation.invalid_response", /closure fields/],
    [{turn_closed:"yes"}, true, "conversation.invalid_response", /closure fields/],
    [{close_deferred:"session_busy"}, true, "conversation.invalid_response", /closure fields/],
    [{turn_closed:true}, false, "conversation.invalid_response", /closure fields/]
  ];
  for (const [closure, expired, code, text] of cases) {
    const calls=[];
    const waiting=turn({requestId:"expired-turn",status:"waiting_approval",prompt:"Save value",
      pause:{pause_id:"expired-call",reason:"exact_tool_approval_required"}});
    const client=new ConversationClient({orchestratorClient:new FakeOrchestratorClient(),
      applicationClient:applicationClient({async invoke(path,options){
        if(path!=="/orchestrators/chat") return transcript({turns:[waiting]});
        calls.push(options.body.action);
        return {operation_id:"expired-operation",pending:[],
          approval_window:{deadline_at_ms:1000,expired},...closure};
      }})});
    try {
      const handle=await client.open("rocko");
      await assert.rejects(client.pendingApproval(handle), error=>error.code===code && text.test(error.message));
      assert.deepEqual(calls,["pending"]);
    } finally {client.disposeAll();}
  }
});

test("saved work survives a failed turn and malformed boundaries are refused", async () => {
  const saved = {sequence: 2, occurred_at_ns: 2, content: '{"instruction_authority":false,"completed_actions":[{"result_artifact_id":"sha256:receipt"}]}'};
  const raw = {...turn({status:"failed", failure:{error_code:"task_timeout",error_type:"ModelProviderError"}}), saved_work:saved};
  const makeClient = data => new ConversationClient({orchestratorClient:new FakeOrchestratorClient(),
    applicationClient:applicationClient({invoke:async () => transcript({turns:[data]})})});
  const client = makeClient(raw);
  const handle = await client.open('rocko');
  assert.equal(client.state(handle).turns[0].savedWork.content, saved.content);
  assert.equal(client.state(handle).turns[0].assistant, null);
  client.disposeAll();
  for (const data of [{...raw, saved_work:null}, {...raw, saved_work:{...saved,sequence:1}},
                     {...raw, saved_work:{...saved,sequence:4}}, {...turn(), saved_work:saved}]) {
    const bad = makeClient(data);
    await assert.rejects(bad.open('rocko'), /Saved work receipt/);
    bad.disposeAll();
  }
});


test('execution modes are per orchestrator and exact request; legacy and guided sends keep the old body', async () => {
  const bodies = []; let mismatch = false;
  const app = applicationClient({
    async invoke(path, options) {
      if (options?.body?.action === 'revoke_execution') return {revoked:true, capsule_id:mismatch ? 'other':options.body.capsule_id, request_id:options.body.request_id};
      if (path.includes('execution_grants')) return {capsule_id:'rocko',grants:[{request_id:'auto-0',state:'active',max_effects:4,effects_used:1,expires_at_ms:1000}],next_before_sequence:null};
      const capsuleId = new URL(path, 'http://localhost').searchParams.get('capsule_id') ?? 'rocko';
      return transcript({capsuleId,turns:bodies.filter(b=>b.capsule_id===capsuleId).map((b,i)=>turn({requestId:b.request_id,prompt:b.prompt,answer:'Saved',firstSequence:i*4+1}))});
    },
    async stream(_path, options) { bodies.push(options.body); return {result:completedOutcome(options.body.request_id,'Saved'),eventCount:1}; }
  });
  const client = new ConversationClient({applicationClient:app,orchestratorClient:new FakeOrchestratorClient(),requestIdFactory:()=>`auto-${bodies.length}`});
  const rocko = await client.open('rocko');
  const other = await client.open('other');
  await client.send(rocko,'Guided task');
  assert.equal(Object.hasOwn(bodies[0],'execution_policy'),false);
  for (const limit of [0,129,true,1.5]) assert.throws(()=>client.setExecutionMode(rocko,'full_auto',limit));
  client.setExecutionMode(rocko,'full_auto',4);
  await client.send(rocko,'Make local media');
  assert.deepEqual(bodies[1].execution_policy,{mode:'full_auto',max_effects:4});
  await client.send(other,'Another orchestrator stays guided');
  assert.equal(Object.hasOwn(bodies[2],'execution_policy'),false);
  assert.equal(client.state(rocko).executionPolicyDraft,null);
  await client.send(rocko,'Now guided again without reusing the earlier grant');
  assert.equal(Object.hasOwn(bodies[3],'execution_policy'),false);
  for (const invalid of [1, "yes", null]) assert.throws(()=>client.setExecutionMode(rocko,'full_auto',4,invalid));
  assert.throws(()=>client.setExecutionMode(rocko,'approval_guided',4,true));
  client.setExecutionMode(rocko,'full_auto',4,true);
  await client.send(rocko,'Research public sources');
  assert.deepEqual(bodies[4].execution_policy,{mode:'full_auto',max_effects:4,allow_public_research:true});
  assert.equal(client.state(rocko).executionPolicyDraft,null);
  await client.send(rocko,'An unrelated next request');
  assert.equal(Object.hasOwn(bodies[5],'execution_policy'),false);
  for (const origins of [['https://example.com'], ['http://127.0.0.1:8000/admin'], ['http://localhost:8000']]) {
    assert.throws(() => client.setExecutionMode(rocko,'full_auto',4,false,origins));
  }
  client.setExecutionMode(rocko,'full_auto',4,false,['http://127.0.0.1:8000']);
  await client.send(rocko,'Test my isolated game preview');
  assert.deepEqual(bodies[6].execution_policy,{mode:'full_auto',max_effects:4,
    browser_origins:['http://127.0.0.1:8000']});
  assert.equal(client.state(rocko).executionPolicyDraft,null);
  assert.equal((await client.executionGrantStatus(rocko)).grants[0].effects_used,1);
  assert.equal((await client.revokeExecutionGrant(rocko,'auto-0')).revoked,true);
  mismatch = true;
  await assert.rejects(client.revokeExecutionGrant(rocko,'auto-0'),/unconfirmed/);
  client.dispose(rocko);client.dispose(other);
});


test('Full auto stays set per agent, and per-message choices do not', async () => {
  const bodies = [];
  const saved = new Map();
  globalThis.localStorage = {getItem:(key)=>saved.get(key) ?? null, setItem:(key,value)=>saved.set(key,value), removeItem:(key)=>saved.delete(key)};
  try {
    const app = applicationClient({
      async invoke(path, options) {
        const capsuleId = new URL(path, 'http://localhost').searchParams.get('capsule_id') ?? 'rocko';
        return transcript({capsuleId,turns:bodies.filter(b=>b.capsule_id===capsuleId).map((b,i)=>turn({requestId:b.request_id,prompt:b.prompt,answer:'Saved',firstSequence:i*4+1}))});
      },
      async stream(_path, options) { bodies.push(options.body); return {result:completedOutcome(options.body.request_id,'Saved'),eventCount:1}; }
    });
    const make = () => new ConversationClient({applicationClient:app,orchestratorClient:new FakeOrchestratorClient(),requestIdFactory:()=>`standing-${bodies.length}`});
    const client = make();
    const rocko = await client.open('rocko');
    const other = await client.open('other');
    client.setExecutionMode(rocko,'full_auto',8,true);
    await client.send(rocko,'First');
    await client.send(rocko,'Second');
    await client.send(other,'Another agent stays as it was');
    assert.deepEqual(bodies[0].execution_policy,{mode:'full_auto',max_effects:8,allow_public_research:true});
    assert.deepEqual(bodies[1].execution_policy,{mode:'full_auto',max_effects:8});
    assert.equal(Object.hasOwn(bodies[2],'execution_policy'),false);
    client.dispose(rocko);client.dispose(other);
    const reloaded = make();
    const back = await reloaded.open('rocko');
    assert.deepEqual(reloaded.state(back).executionPolicyDraft,{mode:'full_auto',max_effects:8});
    reloaded.setExecutionMode(back,'approval_guided');
    await reloaded.send(back,'Asked this time');
    assert.equal(Object.hasOwn(bodies[3],'execution_policy'),false);
    assert.equal(saved.size,0);
    reloaded.dispose(back);
  } finally { delete globalThis.localStorage; }
});


test('interleaved retained turns and background notice events remain readable', async () => {
  const prior = turn({requestId:'old-timeout', firstSequence:1, status:'failed',
    failure:{error_code:'task_timeout',error_type:'ModelProviderError'}});
  prior.last_sequence = 12; // Its terminal reconciliation was recorded later.
  const recent = turn({requestId:'recent-user',firstSequence:3});
  const notice = turn({requestId:'background-stage',firstSequence:7,status:'accepted'});
  notice.notification = {...notice.user, production_id:'saved-story',status:'paused',
    source:{stream_id:'production-stage-stream',event_id:'stage-event',event_hash:HEAD}};
  notice.user = null;
  let settled = false;
  const client = new ConversationClient({orchestratorClient:new FakeOrchestratorClient(),
    applicationClient:applicationClient({invoke:async () => transcript({streamSequence:settled?15:12,
      turns:[prior,recent,settled ? {...notice,last_sequence:15,status:'failed',
        failure:{error_code:'task_timeout',error_type:'ModelProviderError'}} : notice]})})});
  try {
    const handle = await client.open('rocko');
    assert.deepEqual(client.state(handle).turns.map(x=>x.requestId), ['old-timeout','recent-user','background-stage']);
    assert.equal(client.state(handle).turns[2].notification.productionId, 'saved-story');
    client.setDraft(handle,'Keep my next request');
    settled = true;
    await client.refresh(handle);
    assert.equal(client.state(handle).turns[2].status,'failed');
    assert.equal(client.state(handle).composerDraft,'Keep my next request');
  } finally {client.disposeAll();}
});

for (const sameStart of [false,true]) {
  test(`interleaved transcript still rejects ${sameStart?'duplicate':'descending'} input order`, async () => {
    const first = turn({requestId:'first',firstSequence:5});
    const second = turn({requestId:'second',firstSequence:sameStart?5:1});
    const client = new ConversationClient({orchestratorClient:new FakeOrchestratorClient(),
      applicationClient:applicationClient({invoke:async () => transcript({streamSequence:8,turns:[first,second]})})});
    try {await assert.rejects(client.open('rocko'), /turn order is invalid/);}
    finally {client.disposeAll();}
  });
}

for (const defect of ['outside stream head', 'duplicate request identity']) {
  test(`transcript rejects ${defect} before merging rows`, async () => {
    const first = turn({requestId:'same-request',firstSequence:1});
    const second = turn({requestId:'same-request',firstSequence:4});
    const bad = defect === 'outside stream head'
      ? transcript({streamSequence:3,turns:[first]})
      : transcript({streamSequence:7,turns:[first,second]});
    const client = new ConversationClient({orchestratorClient:new FakeOrchestratorClient(),
      applicationClient:applicationClient({invoke:async () => bad})});
    try {await assert.rejects(client.open('rocko'), /stream head|request identity/);}
    finally {client.disposeAll();}
  });
}


test("saved provider HTTP status is optional and strictly typed", async () => {
  for (const status of [413, 429, 401]) {
    const row = turn({status: "failed", failure: {error_code: "upstream_status",
      error_type: "ModelProviderError", status_code: status}});
    const client = new ConversationClient({applicationClient: applicationClient({invoke: async () => transcript({turns: [row]})}),
      orchestratorClient: new FakeOrchestratorClient()});
    try {
      const handle = await client.open("rocko");
      assert.equal(client.state(handle).turns[0].failure.statusCode, status);
    } finally { client.disposeAll(); }
  }
  for (const status of [true, "413", null, 99, 600]) {
    const row = turn({status: "failed", failure: {error_code: "upstream_status",
      error_type: "ModelProviderError", status_code: status}});
    const client = new ConversationClient({applicationClient: applicationClient({invoke: async () => transcript({turns: [row]})}),
      orchestratorClient: new FakeOrchestratorClient()});
    try { await assert.rejects(client.open("rocko"), ConversationClientError); }
    finally { client.disposeAll(); }
  }
});

test("an oversized multibyte draft stays visible and yields to the saved transcript", async () => {
  const requestId = "large-answer", unit = String.fromCodePoint(0x1f680);
  let reads = 0, saved;
  const app = applicationClient({
    async invoke() {
      return ++reads === 1 ? transcript() : transcript({turns: [turn({requestId, prompt: "Hello", answer: saved})]});
    },
    async stream(_path, options) {
      for (const [i, delta] of [unit.repeat(16000), unit].entries()) {
        options.onEvent({sequence: i + 1, eventType: "content.delta",
          data: {delta, observed_model: "fixture-model", finish_reason: null}});
      }
      saved = client.state(handle).activeTurn.draft;
      const [prefix, note] = saved.split("\n\nHost record for this turn: ");
      assert.ok(Buffer.byteLength(saved) <= 49152);
      assert.ok(unit.repeat(16001).startsWith(prefix));
      assert.ok(note.includes((64004 - Buffer.byteLength(prefix)) + " UTF-8 bytes"));
      return {result: completedOutcome(requestId, saved), eventCount: 2};
    }
  });
  const client = new ConversationClient({applicationClient: app, orchestratorClient: new FakeOrchestratorClient(),
    requestIdFactory: () => requestId});
  const handle = await client.open("rocko");
  await client.send(handle, "Hello");
  assert.equal(client.state(handle).turns[0].assistant.content, saved);
  client.dispose(handle);
});

test("a saved length-limited reply opens as a completed assistant answer", async () => {
  const answer = 'Partial answer\nThe model stopped at its output limit of 100 tokens. You can say "continue".';
  const row = turn({answer});
  row.result.finish_reason = "length";
  const client = new ConversationClient({applicationClient: applicationClient({invoke: async () => transcript({turns: [row]})}),
    orchestratorClient: new FakeOrchestratorClient()});
  const handle = await client.open("rocko");
  const saved = client.state(handle).turns[0];
  assert.equal(saved.status, "completed");
  assert.equal(saved.assistant.content, answer);
  assert.equal(saved.result.finishReason, "length");
  client.dispose(handle);
});

test("missing account software locks the composer and explains how to open it", async () => {
  const message = "Saved. Install Claude software to use it.";
  const app = applicationClient({invoke: async () => ({...transcript(), chat_setup_message:message})});
  const client = new ConversationClient({applicationClient: app, orchestratorClient: new FakeOrchestratorClient()});
  const handle = await client.open("rocko");
  assert.equal(client.state(handle).sendAllowed, false);
  assert.equal(client.state(handle).chatSetupMessage, message);
  client.dispose(handle);
});

test("a model change notice stays with the turn that made the change", async () => {
  const line = "Rocko changed the chat model to opus; it applies from the next message.";
  const app = applicationClient({invoke: async () => transcript({turns:[{...turn(),primary_changes:[line]}]})});
  const client = new ConversationClient({applicationClient: app, orchestratorClient: new FakeOrchestratorClient()});
  const handle = await client.open("rocko");
  assert.deepEqual(client.state(handle).turns[0].primaryChanges, [line]);
  client.dispose(handle);
});

test('only an explicit Send anyway adds reviewed digests, and only for that request', async () => {
  const bodies = [];
  const app = applicationClient({
    async invoke() {
      return transcript({turns:bodies.length ? [turn({requestId:bodies.at(-1).request_id, prompt:bodies.at(-1).prompt, answer:'Saved'})] : []});
    },
    async stream(_path, options) { bodies.push(options.body); return {result:completedOutcome(options.body.request_id, 'Saved'),eventCount:1}; }
  });
  const client = new ConversationClient({applicationClient:app, orchestratorClient:new FakeOrchestratorClient(), requestIdFactory:() => `secret-${bodies.length}`});
  const handle = await client.open('rocko');
  await client.send(handle, 'An ordinary message');
  assert.equal(Object.hasOwn(bodies[0], 'reviewed_secret_sha256'), false);
  const reviewedSecretSha256 = ['a'.repeat(64)];
  await client.send(handle, 'A value the person confirmed is not a secret', [], {reviewedSecretSha256});
  assert.deepEqual(bodies[1].reviewed_secret_sha256, reviewedSecretSha256);
  await client.send(handle, 'The next message');
  assert.equal(Object.hasOwn(bodies[2], 'reviewed_secret_sha256'), false);
  client.dispose(handle);
});


test("retained transcript accepts 64-bit nanosecond timestamps above MAX_SAFE_INTEGER", async () => {
  const realNs = 1796972417685434204;
  const realTurn = turn({ requestId: "ns-real-1", prompt: "Real timestamp turn", answer: "OK" });
  realTurn.submitted_at_ns = realNs;
  realTurn.user.occurred_at_ns = realNs;
  realTurn.assistant.occurred_at_ns = realNs + 1000;
  const app = applicationClient({ invoke: async () => transcript({ turns: [realTurn] }) });
  const client = new ConversationClient({ applicationClient: app, orchestratorClient: new FakeOrchestratorClient() });
  const handle = await client.open("rocko");
  assert.equal(client.state(handle).turns.length, 1);
  assert.equal(client.state(handle).turns[0].submittedAtNs, realNs);
  client.dispose(handle);
});
