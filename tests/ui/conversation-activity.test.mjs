import assert from "node:assert/strict";
import test from "node:test";
import { ApplicationClientError } from "../../src/agent_rocko/ui/application-client.js";
import { ConversationClient } from "../../src/agent_rocko/ui/conversation-client.js";

const HEAD = "a".repeat(64);
const clone = (value) => structuredClone(value);
const flush = () => new Promise((resolve) => setImmediate(resolve));

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function capsule(id) {
  return Object.freeze({
    capsuleId: id, sessionId: `session-${id}`,
    capsuleKind: id === "rocko" ? "master_orchestrator" : "sub_orchestrator",
    status: "active", revision: 1, name: id, projectIds: Object.freeze([])
  });
}

function turn(status = "completed", requestId = "remote-1") {
  return {
    request_id: requestId, first_sequence: 1,
    last_sequence: status === "completed" ? 4 : 3,
    submitted_at_ns: 1, status,
    user: { sequence: 1, occurred_at_ns: 1, content: "Hello" },
    assistant: status === "completed"
      ? { sequence: 4, occurred_at_ns: 4, content: "Hi" } : null,
    result: status === "completed" ? {
      observed_model: "fixture-model", finish_reason: "stop",
      usage: { prompt_tokens: 2, completion_tokens: 3, total_tokens: 5 },
      latency_ms: 12.5, time_to_first_token_ms: 3.5,
      response_sha256: "b".repeat(64)
    } : null,
    pause: null, failure: null
  };
}

function transcript({ id = "rocko", turns = [], sequence = turns.at(-1)?.last_sequence ?? 0,
  older = false } = {}) {
  return {
    schema_version: 1, capsule_id: id, session_id: `session-${id}`,
    stream_sequence: sequence, stream_head_sha256: sequence ? HEAD : null,
    turns, has_older: older,
    older_before_sequence: older ? turns[0].first_sequence : null,
    has_newer: false, newer_after_sequence: null
  };
}

function activity(requests = [], sequence = 0) {
  return {
    schema_version: 2, capsule_id: "rocko", session_id: "session-rocko",
    active_requests: requests, stream_sequence: sequence,
    delegated_work: { state: "available", workflows: [] }
  };
}

function timers() {
  let next = 0;
  const pending = new Map();
  return {
    pending,
    set(fn, delay) { const id = ++next; pending.set(id, { fn, delay }); return id; },
    clear(id) { pending.delete(id); },
    async fire() {
      assert.equal(pending.size, 1, "exactly one shared activity timer");
      const [id, item] = pending.entries().next().value;
      pending.delete(id);
      item.fn();
      await flush();
      return item.delay;
    },
    delay() {
      assert.equal(pending.size, 1);
      return pending.values().next().value.delay;
    }
  };
}

function fixture(options = {}) {
  const clock = timers();
  const calls = [];
  const posts = [];
  const streams = [];
  const gates = [];
  const cleanups = [];
  const router = {
    page: transcript(), activity: activity(),
    transcriptRead: null, activityRead: null,
    streamHandler: null, postHandler: null
  };
  const client = new ConversationClient({
    applicationClient: {
      async invoke(path, request) {
        if (request.method !== "GET") {
          posts.push({ path, request });
          if (router.postHandler) return router.postHandler(path, request);
          throw new Error("unexpected application POST");
        }
        const url = new URL(path, "http://fixture.invalid");
        const action = url.searchParams.get("action");
        assert.ok(["transcript", "chat_work_activity"].includes(action));
        assert.ok(url.searchParams.get("capsule_id"));
        calls.push({ action, request });
        if (action === "chat_work_activity") {
          return router.activityRead ? router.activityRead(request) : clone(router.activity);
        }
        if (router.transcriptRead) return router.transcriptRead(request);
        const id = url.searchParams.get("capsule_id");
        return id === "rocko" ? clone(router.page) : transcript({ id });
      },
      async stream(...args) {
        streams.push(args);
        if (router.streamHandler) return router.streamHandler(...args);
        throw new Error("unexpected local stream");
      }
    },
    orchestratorClient: {
      async resolveCapsule(id, { signal = null } = {}) {
        if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
        return capsule(id);
      }
    },
    requestIdFactory: () => "local-request",
    setTimeoutImpl: clock.set,
    clearTimeoutImpl: clock.clear,
    ...options
  });
  return {
    client, clock, router, calls, posts, streams,
    count(action) { return calls.filter((call) => call.action === action).length; },
    gate() { const gate = deferred(); gates.push(gate); return gate; },
    async open() { this.handle = await client.open("rocko"); return this.handle; },
    subscribe() {
      const cleanup = client.subscribe(this.handle, () => {});
      cleanups.push(cleanup);
      return cleanup;
    },
    watch() {
      const cleanup = client.watchActivity(this.handle);
      cleanups.push(cleanup);
      return cleanup;
    },
    async close() {
      for (const cleanup of cleanups.reverse()) cleanup();
      client.disposeAll();
      for (const gate of gates) gate.resolve(activity());
      await flush();
    }
  };
}

test("exact approval review survives an in-flight background activity read", async () => {
  const f = fixture();
  const pending = deferred();
  try {
    const waiting = turn("waiting_approval");
    waiting.pause = {pause_id:"approval-race", reason:"exact_tool_approval_required"};
    f.router.page = transcript({turns:[waiting]});
    f.router.activity = activity([], 3);
    await f.open(); f.subscribe(); f.watch(); await f.clock.fire();
    const poll = f.gate();
    f.router.activityRead = () => poll.promise;
    await f.clock.fire();
    const signal = f.calls.at(-1).request.signal;
    f.router.postHandler = () => pending.promise;
    const review = f.client.pendingApproval(f.handle).catch(e => e);
    assert.equal(f.client.state(f.handle).phase,"waiting_approval",
      "Background checking must not hide a canonical approval dialog");
    poll.resolve(activity([], 4));
    await flush(); await flush();
    pending.resolve({operation_id:"operation-race",pending:[]});
    // A saved status read confirms the same exact already-approved invocation.
    f.router.postHandler = async () => ({state:"approved",receipt:null,pending:null});
    const result = await review;
    assert.equal(result.alreadyApproved, true, result.message);
    assert.equal(signal.aborted, true);
    assert.equal(f.clock.pending.size, 1);
  } finally {pending.resolve({operation_id:"operation-race",pending:[]});await f.close();}
});

test("approved continuation aborts a prior activity read and dispatches once", async () => {
  const f = fixture();
  const status = deferred();
  try {
    const waiting = turn("waiting_approval");
    waiting.pause = {pause_id:"approval-race", reason:"exact_tool_approval_required"};
    f.router.page = transcript({turns:[waiting]});
    f.router.activity = activity([], 3);
    await f.open(); f.subscribe(); f.watch(); await f.clock.fire();
    const poll = f.gate();
    f.router.activityRead = () => poll.promise;
    await f.clock.fire();
    const signal = f.calls.at(-1).request.signal;
    f.router.postHandler = () => status.promise;
    f.router.streamHandler = async () => {
      f.router.page = transcript({turns:[turn()]});
      return {eventCount:0,result:{session_id:"session-rocko",request_id:"remote-1",
        status:"completed",result:{content:"Hi"},context:{},replayed:false}};
    };
    const resumed = f.client.resumeApproved(f.handle,
      {requestId:"remote-1",invocationId:"approval-race"}).catch(e => e);
    poll.resolve(activity([], 4));
    await flush(); await flush();
    status.resolve({state:"approved",receipt:null,pending:null});
    const result = await resumed;
    assert.equal(result.turns?.at(-1)?.status,"completed",result.message);
    assert.equal(signal.aborted,true);
    assert.equal(f.streams.length,1);
    await f.clock.fire();
    assert.equal(f.client.state(f.handle).phase,"ready");
  } finally {status.resolve({state:"approved",receipt:null,pending:null});await f.close();}
});

test("Stop targets a single observed background request without needing its transcript row", async () => {
  const f = fixture();
  try {
    await f.open(); f.subscribe();
    f.client.setDraft(f.handle, "Keep this steering draft");
    f.router.activity = activity([{ request_id: "background-result", status: "working" }]);
    f.watch(); await f.clock.fire();
    assert.equal(f.client.state(f.handle).stopAllowed, true);
    const pending = deferred();
    f.router.postHandler = (path, request) => {
      assert.equal(path, "/orchestrators/chat");
      assert.deepEqual(request.body, { action: "cancel", capsule_id: "rocko", request_id: "background-result" });
      return pending.promise;
    };
    const cancelling = f.client.cancel(f.handle);
    assert.equal(await f.client.cancel(f.handle), false);
    pending.resolve({ capsule_id: "rocko", session_id: "session-rocko", request_id: "background-result",
      status: "cancel_requested", accepted: true });
    assert.equal(await cancelling, true);
    assert.equal(f.client.state(f.handle).stopAllowed, false);
    assert.equal(f.client.state(f.handle).composerDraft, "Keep this steering draft");
    assert.equal(f.posts.length, 1);
    assert.equal(f.streams.length, 0);
  } finally { await f.close(); }
});

test("Stop does not guess among multiple remote requests or claim a failed stop", async () => {
  const f = fixture();
  try {
    await f.open(); f.subscribe();
    f.router.activity = activity([{ request_id: "a", status: "working" }, { request_id: "b", status: "working" }]);
    f.watch(); await f.clock.fire();
    assert.equal(f.client.state(f.handle).stopAllowed, false);
    assert.equal(await f.client.cancel(f.handle), false);
    f.router.activity = activity([{ request_id: "a", status: "working" }]);
    await f.clock.fire();
    f.router.postHandler = async () => { throw new Error("stop unavailable"); };
    await assert.rejects(f.client.cancel(f.handle), /stop unavailable/);
    assert.equal(f.client.state(f.handle).stopAllowed, true);
    assert.match(f.client.state(f.handle).error.message, /Stop could not be confirmed/);
    assert.match(f.client.state(f.handle).error.message, /Check the request status/);
    assert.match(f.client.state(f.handle).error.message, /stop unavailable/);
    assert.equal(f.posts.length, 1);
  } finally { await f.close(); }
});

test("an in-flight activity refresh cannot reopen Stop during remote cancellation", async () => {
  const f = fixture();
  const post = deferred();
  let cancelling;
  try {
    await f.open(); f.subscribe();
    f.client.setDraft(f.handle, "Keep the new requirement");
    const request = { request_id: "background-result", status: "working" };
    f.router.activity = activity([request]);
    f.watch(); await f.clock.fire();
    const observation = f.gate();
    f.router.activityRead = () => observation.promise;
    await f.clock.fire();
    f.router.postHandler = () => post.promise;
    cancelling = f.client.cancel(f.handle);
    // This changed-sequence response triggers canonical transcript hydration.
    f.router.page = transcript({ sequence: 2 });
    observation.resolve(activity([request], 2));
    await flush(); await flush();
    assert.equal(f.client.state(f.handle).stopAllowed, false);
    assert.equal(await f.client.cancel(f.handle), false);
    assert.equal(f.posts.length, 1);
    assert.equal(f.client.state(f.handle).composerDraft, "Keep the new requirement");
  } finally {
    post.resolve({ capsule_id: "rocko", session_id: "session-rocko", request_id: "background-result",
      status: "cancel_requested", accepted: true });
    if (cancelling) await cancelling;
    await f.close();
  }
});

async function using(options, body) {
  const f = fixture(options);
  try { await f.open(); await body(f); }
  finally { await f.close(); }
}

async function idle(f) {
  f.subscribe();
  f.watch();
  await f.clock.fire();
  assert.equal(f.client.state(f.handle).sendAllowed, true);
}

async function blocked(f) {
  const state = f.client.state(f.handle);
  assert.equal(state.sendAllowed, false);
  assert.equal(state.canLoadOlder, false);
  const reads = f.calls.length;
  await assert.rejects(f.client.send(f.handle, "do not send"), { code: "conversation.busy" });
  await assert.rejects(f.client.loadOlder(f.handle), { code: "conversation.busy" });
  assert.equal(f.calls.length, reads);
  assert.equal(f.posts.length, 0);
  assert.equal(f.streams.length, 0);
}

test("background activity reconciliation preserves a policy block until explicit refresh", async () => {
  await using({}, async (f) => {
    await idle(f);
    f.router.streamHandler = async () => {
      throw new ApplicationClientError("Request blocked before model execution", {
        status: 409, code: "orchestrators.chat.routing_policy_rejected"
      });
    };
    await assert.rejects(f.client.send(f.handle, "Keep this draft"), /blocked before model execution/);
    const before = f.count("transcript");
    await f.clock.fire();
    assert.ok(f.count("transcript") > before, "exercise the real background history refresh");
    assert.equal(f.client.state(f.handle).phase, "failed");
    assert.equal(f.client.state(f.handle).sendAllowed, false);
    assert.equal(f.client.state(f.handle).activityTurns.at(-1).status, "failed");
    await assert.rejects(f.client.send(f.handle, "Do not resend"), { code: "conversation.busy" });
    assert.equal(f.streams.length, 1);
    await f.clock.fire();
    assert.equal(f.client.state(f.handle).phase, "failed");
    await f.client.refresh(f.handle);
    await f.clock.fire();
    assert.equal(f.client.state(f.handle).phase, "ready");
    assert.equal(f.client.state(f.handle).error, null);
    assert.equal(f.client.state(f.handle).sendAllowed, true);
    assert.equal(f.streams.length, 1);
  });
});

test("activity is opt-in and multiple watchers share one poll", async () => {
  await using({}, async (f) => {
    f.subscribe();
    await flush();
    assert.equal(f.count("chat_work_activity"), 0);
    assert.equal(f.clock.pending.size, 0);
    const first = f.watch();
    const second = f.watch();
    assert.equal(f.client.state(f.handle).phase, "checking_activity");
    await f.clock.fire();
    assert.equal(f.count("chat_work_activity"), 1);
    assert.equal(first(), true);
    assert.equal(first(), false);
    assert.equal(f.clock.pending.size, 1);
    assert.equal(second(), true);
    assert.equal(f.clock.pending.size, 0);
  });
});

test("remote ownership preserves history and allows cancelling the exact observed request", async () => {
  await using({}, async (f) => {
    f.client.setDraft(f.handle, "keep my draft");
    f.router.page = transcript({ turns: [turn("unresolved")] });
    f.router.activity = activity([{ request_id: "remote-1", status: "working" }], 3);
    f.subscribe(); f.watch();
    await f.clock.fire();
    const state = f.client.state(f.handle);
    assert.equal(state.phase, "working");
    assert.equal(state.turns[0].status, "unresolved");
    assert.equal(state.activeTurn, null);
    assert.equal(state.stopAllowed, true);
    assert.equal(state.composerDraft, "keep my draft");
    assert.deepEqual(state.remoteRequests, f.router.activity.active_requests);
    assert.ok(Object.isFrozen(state.remoteRequests));
    assert.ok(Object.isFrozen(state.remoteRequests[0]));
    await blocked(f);
  });
});

test("remote stopping remains readonly", async () => {
  await using({}, async (f) => {
    f.router.activity = activity([{ request_id: "remote-1", status: "stopping" }]);
    f.subscribe(); f.watch(); await f.clock.fire();
    const state = f.client.state(f.handle);
    assert.equal(state.phase, "stopping");
    assert.equal(state.stopAllowed, false);
    assert.equal(state.activeTurn, null);
    await blocked(f);
  });
});

for (const status of ["completed", "cancelled", "unresolved"]) {
  test(`empty ownership reconciles canonical ${status} before enabling send`, async () => {
    await using({}, async (f) => {
      f.router.page = transcript({ turns: [turn("unresolved")] });
      f.router.activity = activity([{ request_id: "remote-1", status: "working" }], 3);
      f.subscribe(); f.watch(); await f.clock.fire();
      const gate = f.gate();
      f.router.activity = activity([], 8);
      f.router.transcriptRead = () => gate.promise;
      await f.clock.fire();
      assert.equal(f.client.state(f.handle).sendAllowed, false);
      gate.resolve(transcript({ turns: [turn(status)], sequence: 8 }));
      await flush();
      const state = f.client.state(f.handle);
      assert.equal(state.turns[0].status, status);
      assert.deepEqual(state.remoteRequests, []);
      assert.equal(state.streamSequence, 8);
      assert.equal(state.phase, status === "unresolved" ? "unresolved" : "ready");
      assert.equal(state.sendAllowed, status !== "unresolved");
      assert.equal(state.activeTurn, null);
    });
  });
}

test("a whole remote job between idle polls is detected by sequence", async () => {
  await using({}, async (f) => {
    await idle(f);
    const before = f.count("transcript");
    f.router.activity = activity([], 9);
    f.router.page = transcript({ turns: [turn()], sequence: 9 });
    await f.clock.fire();
    assert.equal(f.count("transcript"), before + 1);
    assert.equal(f.client.state(f.handle).turns[0].status, "completed");
    assert.equal(f.client.state(f.handle).streamSequence, 9);
  });
});

test("unchanged idle polling does not reread transcript", async () => {
  await using({}, async (f) => {
    await idle(f);
    const before = f.count("transcript");
    await f.clock.fire();
    await f.clock.fire();
    assert.equal(f.count("transcript"), before);
    assert.equal(f.count("chat_work_activity"), 3);
  });
});

test("pending GET is shared across subscribers and extra watches", async () => {
  await using({}, async (f) => {
    const gate = f.gate();
    f.router.activityRead = () => gate.promise;
    f.subscribe(); f.watch(); await f.clock.fire();
    f.subscribe(); f.watch();
    await flush();
    assert.equal(f.count("chat_work_activity"), 1);
    assert.equal(f.clock.pending.size, 0);
    gate.resolve(activity()); await flush();
    assert.equal(f.clock.pending.size, 1);
  });
});

test("read failures have bounded backoff and a separate recoverable error", async () => {
  await using({}, async (f) => {
    f.client.setDraft(f.handle, "retained");
    f.router.activityRead = async () => { throw new Error("fixture unavailable"); };
    f.subscribe(); f.watch();
    for (const delay of [10000, 20000, 30000, 30000]) {
      await f.clock.fire();
      assert.equal(f.clock.delay(), delay);
      const state = f.client.state(f.handle);
      assert.equal(state.phase, "activity_unavailable");
      assert.ok(state.activityError);
      assert.equal(state.error, null);
      assert.equal(state.composerDraft, "retained");
      await blocked(f);
    }
    for (const call of f.calls.filter((call) => call.action === "chat_work_activity")) {
      assert.equal(call.request.timeoutMs, 10000);
    }
    f.router.activityRead = null;
    await f.clock.fire();
    assert.equal(f.client.state(f.handle).activityError, null);
    assert.equal(f.client.state(f.handle).sendAllowed, true);
    assert.equal(f.clock.delay(), 5000);
    assert.equal(f.calls.at(-1).request.timeoutMs, 10000);
  });
});

const invalidActivities = [
  ["foreign capsule", (a) => { a.capsule_id = "other"; }],
  ["foreign session", (a) => { a.session_id = "other"; }],
  ["extra field", (a) => { a.extra = true; }],
  ["legacy version", (a) => { a.schema_version = 1; }],
  ["boolean version", (a) => { a.schema_version = true; }],
  ["unsorted", (a) => { a.active_requests = ["z", "a"].map((request_id) => ({ request_id, status: "working" })); }],
  ["duplicate", (a) => { a.active_requests = ["a", "a"].map((request_id) => ({ request_id, status: "working" })); }],
  ["overflow", (a) => { a.active_requests = Array.from({ length: 65 }, (_, i) => ({ request_id: `r-${String(i).padStart(2, "0")}`, status: "working" })); }],
  ["status", (a) => { a.active_requests = [{ request_id: "a", status: "completed" }]; }],
  ["row fields", (a) => { a.active_requests = [{ request_id: "a", status: "working", extra: true }]; }],
  ...[-1, 1.5, true, "1", Number.MAX_SAFE_INTEGER + 1].map((sequence) => [
    `sequence ${sequence}`, (a) => { a.stream_sequence = sequence; }
  ])
];

test("invalid snapshots fail closed without changing local error or making POSTs", async (t) => {
  for (const [name, mutate] of invalidActivities) {
    await t.test(name, async () => {
      await using({}, async (f) => {
        mutate(f.router.activity);
        f.subscribe(); f.watch(); await f.clock.fire();
        const state = f.client.state(f.handle);
        assert.equal(state.phase, "activity_unavailable");
        assert.ok(state.activityError);
        assert.equal(state.error, null);
        assert.equal(state.activeTurn, null);
        assert.equal(f.count("transcript"), 1);
        await blocked(f);
      });
    });
  }
});

test("checking blocks send and older reads while preserving a draft", async () => {
  await using({}, async (f) => {
    f.router.page = transcript({ turns: [turn()], older: true });
    await f.client.refresh(f.handle);
    assert.equal(f.client.state(f.handle).canLoadOlder, true);
    f.client.setDraft(f.handle, "unfinished draft");
    f.subscribe(); f.watch();
    await blocked(f);
    assert.equal(f.client.state(f.handle).composerDraft, "unfinished draft");
  });
});

test("late activity response cannot overwrite a manual refresh", async () => {
  await using({}, async (f) => {
    const gate = f.gate();
    f.router.activityRead = () => gate.promise;
    f.subscribe(); f.watch(); await f.clock.fire();
    const poll = f.calls.at(-1);
    f.router.page = transcript({ turns: [turn()], sequence: 12 });
    await f.client.refresh(f.handle);
    assert.equal(poll.request.signal.aborted, true);
    gate.resolve(activity([{ request_id: "old", status: "working" }], 1));
    await flush();
    const state = f.client.state(f.handle);
    assert.equal(state.streamSequence, 12);
    assert.equal(state.turns[0].status, "completed");
    assert.deepEqual(state.remoteRequests, []);
    assert.equal(state.activityError, null);
    assert.notEqual(state.phase, "working");
  });
});

test("late reconciliation transcript cannot overwrite newer manual history", async () => {
  await using({}, async (f) => {
    const gate = f.gate();
    f.router.transcriptRead = () => gate.promise;
    f.subscribe(); f.watch(); await f.clock.fire();
    assert.equal(f.count("transcript"), 2);
    f.router.transcriptRead = null;
    f.router.page = transcript({ turns: [turn()], sequence: 14 });
    await f.client.refresh(f.handle);
    gate.resolve(transcript({ turns: [turn("unresolved")], sequence: 3 }));
    await flush();
    assert.equal(f.client.state(f.handle).streamSequence, 14);
    assert.equal(f.client.state(f.handle).turns[0].status, "completed");
    assert.equal(f.client.state(f.handle).activityError, null);
  });
});

for (const mode of ["unsubscribe", "stopwatch"]) {
  test(`${mode} aborts polling and resume waits for the aborted promise`, async () => {
    await using({}, async (f) => {
      const gate = f.gate();
      f.router.activityRead = () => gate.promise;
      const unsubscribe = f.subscribe();
      const unwatch = f.watch();
      await f.clock.fire();
      const signal = f.calls.at(-1).request.signal;
      if (mode === "unsubscribe") unsubscribe(); else unwatch();
      assert.equal(signal.aborted, true);
      assert.equal(f.clock.pending.size, 0);
      if (mode === "unsubscribe") f.subscribe(); else f.watch();
      await flush();
      assert.equal(f.clock.pending.size, 0);
      assert.equal(f.count("chat_work_activity"), 1);
      f.router.activityRead = null;
      gate.resolve(activity([{ request_id: "discard", status: "working" }]));
      await flush();
      assert.deepEqual(f.client.state(f.handle).remoteRequests, []);
      await f.clock.fire();
      assert.equal(f.count("chat_work_activity"), 2);
      assert.equal(f.client.state(f.handle).sendAllowed, true);
    });
  });
}

test("dispose cancels timers and discards pending results", async () => {
  await using({}, async (f) => {
    const gate = f.gate();
    f.router.activityRead = () => gate.promise;
    let publications = 0;
    const unsubscribe = f.client.subscribe(f.handle, () => { publications += 1; });
    try {
      f.watch(); await f.clock.fire();
      const signal = f.calls.at(-1).request.signal;
      f.client.dispose(f.handle);
      const before = publications;
      gate.resolve(activity([{ request_id: "late", status: "working" }]));
      await flush();
      assert.equal(signal.aborted, true);
      assert.equal(publications, before);
      assert.equal(f.clock.pending.size, 0);
    } finally { unsubscribe(); }
  });
});

test("handle eviction discards a late poll and leaves replacement history intact", async () => {
  await using({ maxHandles: 1, maxHotHandles: 1 }, async (f) => {
    const gate = f.gate();
    f.router.activityRead = () => gate.promise;
    const unsubscribe = f.subscribe();
    f.watch(); await f.clock.fire();
    const signal = f.calls.at(-1).request.signal;
    unsubscribe();
    const replacement = await f.client.open("other");
    gate.resolve(activity([{ request_id: "late", status: "working" }]));
    await flush();
    assert.equal(signal.aborted, true);
    assert.equal(f.client.state(replacement).capsule.capsuleId, "other");
    assert.deepEqual(f.client.state(replacement).remoteRequests, []);
    assert.equal(f.client.state(replacement).phase, "ready");
    assert.equal(f.clock.pending.size, 0);
  });
});

for (const status of ["failed", "waiting_approval"]) {
  test(`remote ownership ending preserves canonical ${status}`, async () => {
    await using({}, async (f) => {
      await idle(f);
      f.router.page = transcript({ turns: [turn("unresolved")] });
      f.router.activity = activity([{ request_id: "remote-1", status: "working" }], 3);
      await f.clock.fire();
      assert.equal(f.client.state(f.handle).phase, "working");
      await blocked(f);

      const canonical = turn(status);
      canonical.last_sequence = 4;
      if (status === "failed") {
        canonical.failure = { error_code: "fixture.failed", error_type: "FixtureError" };
      } else {
        canonical.pause = { pause_id: "pause-remote-1", reason: "Exact approval required" };
      }
      f.router.page = transcript({ turns: [canonical] });
      const originalPage = clone(f.router.page);
      f.router.activity = activity([], 4);
      await f.clock.fire();

      const state = f.client.state(f.handle);
      assert.deepEqual(state.remoteRequests, []);
      assert.equal(state.turns.length, 1);
      assert.equal(state.turns[0].requestId, "remote-1");
      assert.equal(state.turns[0].status, status);
      assert.equal(state.turns[0].assistant, null);
      assert.equal(state.phase, status === "failed" ? "ready" : "waiting_approval");
      // approve1 (C): a waiting card does not block a new message; the server supersedes it.
      assert.equal(state.sendAllowed, true);
      assert.equal(state.stopAllowed, status === "waiting_approval");
      if (status === "failed") {
        assert.deepEqual(state.turns[0].failure, {
          errorCode: "fixture.failed", errorType: "FixtureError"
        });
        assert.equal(state.turns[0].pause, null);
      } else {
        assert.deepEqual(state.turns[0].pause, {
          pauseId: "pause-remote-1", reason: "Exact approval required"
        });
        assert.equal(state.turns[0].failure, null);
      }
      const retained = clone(state.turns);
      const transcriptReads = f.count("transcript");
      await f.clock.fire();
      assert.deepEqual(f.client.state(f.handle).turns, retained);
      assert.deepEqual(f.router.page, originalPage);
      assert.equal(f.count("transcript"), transcriptReads);
      assert.equal(f.posts.length, 0);
      assert.equal(f.streams.length, 0);
    });
  });
}

test("activity watching yields to a local stream and cleanup leaves it running", async () => {
  await using({}, async (f) => {
    const unsubscribe = f.subscribe();
    const stopWatching = f.watch();
    await f.clock.fire();
    assert.equal(f.client.state(f.handle).sendAllowed, true);
    const gate = deferred();
    let streamOptions;
    f.router.streamHandler = (path, options) => {
      assert.equal(path, "/orchestrators/chat");
      assert.equal(options.body.capsule_id, "rocko");
      assert.equal(options.body.request_id, "local-request");
      streamOptions = options;
      return gate.promise;
    };
    const completed = {
      result: {
        session_id: "session-rocko", request_id: "local-request",
        status: "completed", result: { content: "Hi" }, context: {}, replayed: false
      }
    };
    const sending = f.client.send(f.handle, "Hello");
    try {
      await flush();
      assert.equal(f.streams.length, 1);
      assert.ok(streamOptions);
      assert.equal(streamOptions.signal.aborted, false);
      assert.equal(f.client.state(f.handle).phase, "streaming");
      assert.equal(f.client.state(f.handle).stopAllowed, true);
      const reads = f.calls.length;
      const activityReads = f.count("chat_work_activity");
      // cardfix1: the open stream keeps its own watch timer, separate from the shared activity timer.
      const [watchId, watchTimer] = [...f.clock.pending].at(-1);
      assert.equal(f.clock.pending.size, 2);
      assert.equal(watchTimer.delay, 5000);
      f.clock.pending.delete(watchId);
      await f.clock.fire();
      f.clock.pending.set(watchId, watchTimer);
      assert.equal(f.count("chat_work_activity"), activityReads);
      assert.equal(f.calls.length, reads);
      assert.equal(f.client.state(f.handle).phase, "streaming");
      assert.equal(f.client.state(f.handle).stopAllowed, true);
      assert.equal(f.client.state(f.handle).activeTurn.requestId, "local-request");
      stopWatching();
      unsubscribe();
      assert.deepEqual([...f.clock.pending.keys()], [watchId], "only the open stream's own watch remains");
      assert.equal(streamOptions.signal.aborted, false);
    } finally {
      stopWatching();
      unsubscribe();
      f.router.page = transcript({ turns: [turn("completed", "local-request")] });
      gate.resolve(completed);
      await sending;
    }
    assert.equal(streamOptions.signal.aborted, false);
    const state = f.client.state(f.handle);
    assert.equal(state.phase, "ready");
    assert.equal(state.activeTurn, null);
    assert.equal(state.turns.length, 1);
    assert.equal(state.turns[0].requestId, "local-request");
    assert.equal(state.turns[0].status, "completed");
    assert.equal(state.turns[0].assistant.content, "Hi");
    assert.equal(f.streams.length, 1);
    assert.equal(f.posts.length, 0);
    assert.equal(f.clock.pending.size, 0);
  });
});


test("a captured transcript head leaves a late terminal turn discoverable on the next activity poll", async () => {
  await using({}, async (f) => {
    const old = { ...turn("cancelled", "old"), last_sequence: 2 };
    const late = { ...turn("cancelled", "late"), first_sequence: 3, last_sequence: 4,
      user: { sequence: 3, occurred_at_ns: 3, content: "Production finished" } };
    f.router.activity = activity([], 4);
    f.router.page = transcript({ turns: [old], sequence: 2 });
    f.subscribe(); f.watch();
    await f.clock.fire();
    assert.equal(f.client.state(f.handle).streamSequence, 2);
    assert.deepEqual(f.client.state(f.handle).turns.map((t) => t.requestId), ["old"]);
    f.router.page = transcript({ turns: [old, late], sequence: 4 });
    await f.clock.fire();
    assert.deepEqual(f.client.state(f.handle).turns.map((t) => t.requestId), ["old", "late"]);
    assert.equal(f.client.state(f.handle).streamSequence, 4);
    assert.equal(f.count("transcript"), 3);
    assert.equal(f.posts.length, 0);
    assert.equal(f.streams.length, 0);
  });
});


test("foreground refresh of a saved approval cannot race its activity poll", async () => {
  const f = fixture();
  const page = deferred();
  try {
    const waiting = turn("waiting_approval", "saved-restart-request");
    waiting.pause = {pause_id: "saved-restart-invocation", reason: "exact_tool_approval_required"};
    f.router.page = transcript({turns: [waiting]});
    f.router.activity = activity([], 3);
    await f.open(); f.subscribe(); f.watch(); await f.clock.fire();
    let reads = 0;
    f.router.transcriptRead = () => ++reads === 1 ? page.promise : clone(f.router.page);
    const refresh = f.client.refresh(f.handle).catch(error => error);
    // Exercise the background timer if the foreground refresh incorrectly schedules one.
    if (f.clock.pending.size) await f.clock.fire();
    page.resolve(clone(f.router.page));
    const result = await refresh;
    assert.equal(result instanceof Error, false, result.message);
    const state = f.client.state(f.handle);
    assert.equal(state.phase, "waiting_approval");
    assert.equal(state.stopAllowed, true);
    assert.equal(state.error, null);
    assert.equal(reads, 1, "only the foreground transcript read runs until it settles");
    assert.equal(state.turns.at(-1).pause.pauseId, "saved-restart-invocation");
    await f.clock.fire();
    assert.equal(reads, 1, "unchanged activity must not duplicate the successful foreground transcript read");
    f.router.postHandler = async (_path, request) => {
      assert.equal(request.body.request_id, "saved-restart-request");
      return request.body.action === "pending"
        ? {operation_id:"saved-restart-operation", pending:[]}
        : {state:"approved", receipt:null, pending:null};
    };
    const review = await f.client.pendingApproval(f.handle);
    assert.equal(review.invocationId, "saved-restart-invocation");
    assert.equal(review.alreadyApproved, true);
    assert.equal(f.clock.pending.size, 1, "background observation resumes after foreground settlement");

  } finally {page.resolve(clone(f.router.page)); await f.close();}
});


test("disposing during foreground hydration does not revive its activity timer", async () => {
  const f = fixture();
  const page = deferred();
  try {
    await f.open(); f.subscribe(); f.watch(); await f.clock.fire();
    f.router.transcriptRead = () => page.promise;
    const refresh = f.client.refresh(f.handle).catch(error => error);
    f.client.dispose(f.handle);
    page.resolve(transcript());
    assert.ok((await refresh) instanceof Error);
    await flush();
    assert.equal(f.clock.pending.size, 0);
  } finally {page.resolve(transcript()); await f.close();}
});
