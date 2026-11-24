import assert from "node:assert/strict";
import test from "node:test";

import {
  APPLICATION_CLIENT_LIMITS,
  ApplicationClientError,
  FirstPartyApplicationClient,
  subscribeWorkflowChanges
} from "../../src/agent_rocko/ui/application-client.js";

const encoder = new TextEncoder();

function jsonResponse(value, status = 200) {
  const body = JSON.stringify(value);
  return new Response(body, {
    status,
    headers: {
      "Content-Type": "application/json",
      "Content-Length": String(encoder.encode(body).byteLength)
    }
  });
}

function sessionResponse() {
  return jsonResponse({
    schema_version: 1,
    session_id: `ui-${"a".repeat(32)}`,
    csrf_token: "b".repeat(43),
    api_prefix: "/api/ui/v1",
    expires_at_ms: 9_000_000_000_000,
    idle_timeout_seconds: 900
  });
}

test("workflow changes notify across clients only after success and unsubscribe cleanly", async () => {
  const observed = [];
  const unsubscribe = subscribeWorkflowChanges(id => observed.push(id));
  const removeBroken = subscribeWorkflowChanges(() => { throw new Error("broken view"); });
  let fail = false;
  const { client } = clientFor(() => jsonResponse(fail ? { ok: false, error: { message: "denied" } } :
    { ok: true, result: { accepted: true } }, fail ? 403 : 200));
  try {
    const request = { method: "POST", body: { action: "run_workflow", workflow_id: "flow:1" } };
    await client.invoke("/orchestrators/actions", request);
    assert.deepEqual(observed, ["flow:1"]);
    fail = true;
    await assert.rejects(client.invoke("/orchestrators/actions", request));
    assert.deepEqual(observed, ["flow:1"]);
    fail = false; unsubscribe();
    await client.invoke("/orchestrators/actions", request);
    assert.deepEqual(observed, ["flow:1"]);
  } finally { unsubscribe(); removeBroken(); client.dispose(); }
});

function streamResponse(body) {
  return new Response(body, {
    status: 200,
    headers: { "Content-Type": "text/event-stream; charset=utf-8" }
  });
}

function finiteStreamText(data = { value: "ok" }) {
  const event = JSON.stringify({
    sequence: 1,
    event_type: "product_state.snapshot",
    data
  });
  const terminal = JSON.stringify({
    schema_version: 1,
    request_id: "request-1",
    capability_id: "product.state",
    ok: true,
    status: 200,
    result: { completed: true }
  });
  return `id: 1\nevent: product_state.snapshot\ndata: ${event}\n\n` +
    `event: response.completed\ndata: ${terminal}\n\n`;
}

test("streamed application failures preserve their terminal status instead of HTTP 200", async () => {
  const terminal = {
    schema_version: 1, request_id: "policy-wire", capability_id: "orchestrators.chat",
    ok: false, status: 409,
    error: { code: "orchestrators.chat.routing_policy_rejected", message: "Request blocked before model execution" }
  };
  const { client } = clientFor(() => streamResponse(
    `event: response.failed\ndata: ${JSON.stringify(terminal)}\n\n`
  ));
  try {
    await assert.rejects(client.stream("/orchestrators/chat", {
      method: "POST", body: { action: "send", request_id: "policy-wire" }
    }), error => error instanceof ApplicationClientError && error.status === 409 &&
      error.code === terminal.error.code && error.message === terminal.error.message);
  } finally { client.dispose(); }
});

function clientFor(responseFactory) {
  let calls = 0;
  const client = new FirstPartyApplicationClient({
    fetchImpl: async (path) => {
      calls += 1;
      if (path === "/api/ui/session") return sessionResponse();
      return responseFactory(path);
    }
  });
  return { client, calls: () => calls };
}

async function settleClient() {
  await Promise.resolve();
  await Promise.resolve();
  await new Promise((resolve) => setImmediate(resolve));
}

test("identical reads share transport, cancel independently, and refresh after settlement", async () => {
  const pending = [];
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path, options) => {
    if (path === "/api/ui/session") return sessionResponse();
    return new Promise((resolve) => pending.push({ path, options, resolve }));
  }});
  const owner = new AbortController();
  const first = client.invoke("/same?action=state", { signal: owner.signal });
  const second = client.invoke("/same?action=state");
  await settleClient();
  assert.equal(pending.length, 1);
  owner.abort();
  await assert.rejects(first, (error) => error.name === "AbortError");
  assert.equal(pending[0].options.signal.aborted, false);
  pending[0].resolve(jsonResponse({ ok: true, result: { revision: 1 } }));
  assert.deepEqual(await second, { revision: 1 });
  const fresh = client.invoke("/same?action=state");
  await settleClient();
  assert.equal(pending.length, 2, "settled responses must never be reused as a cache");
  pending[1].resolve(jsonResponse({ ok: true, result: { revision: 2 } }));
  assert.deepEqual(await fresh, { revision: 2 });
  client.dispose();
});

test("a mutation separates shared reads from the prior snapshot generation", async () => {
  const pending = [];
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path, options) => {
    if (path === "/api/ui/session") return sessionResponse();
    if (options.method === "POST") return jsonResponse({ ok: true, result: { saved: true } });
    return new Promise((resolve) => pending.push(resolve));
  }});
  const old = client.invoke("/state");
  await settleClient();
  await client.invoke("/change", { method: "POST", body: { value: 2 } });
  const fresh = client.invoke("/state");
  await settleClient();
  assert.equal(pending.length, 2);
  pending[0](jsonResponse({ ok: true, result: { value: 1 } }));
  pending[1](jsonResponse({ ok: true, result: { value: 2 } }));
  assert.deepEqual(await old, { value: 1 });
  assert.deepEqual(await fresh, { value: 2 });
  client.dispose();
});

test("rapid cross-workspace reads drain within a shared bound while effects remain immediate", async () => {
  const serviceCalls = [];
  const pending = new Map();
  let activeServiceCalls = 0;
  let maximumActiveServiceCalls = 0;
  const client = new FirstPartyApplicationClient({
    fetchImpl: async (path, options) => {
      if (path === "/api/ui/session") return sessionResponse();
      activeServiceCalls += 1;
      maximumActiveServiceCalls = Math.max(maximumActiveServiceCalls, activeServiceCalls);
      serviceCalls.push({ path, method: options.method });
      return new Promise((resolve) => {
        pending.set(path, () => {
          activeServiceCalls -= 1;
          resolve(jsonResponse({ ok: true, status: 200, result: { path } }));
        });
      });
    }
  });
  const release = async (path) => {
    const resolve = pending.get(path);
    assert.equal(typeof resolve, "function", `missing transport for ${path}`);
    pending.delete(path);
    resolve();
    await settleClient();
  };

  const oldOwner = new AbortController();
  const oldReads = Array.from({ length: 4 }, (_, index) =>
    client.invoke(`/workspace/old-${index}`, { signal: oldOwner.signal })
  );
  await settleClient();
  assert.equal(serviceCalls.length, 4);

  const effect = client.invoke("/workspace/effect", {
    method: "POST",
    body: { confirmed: true }
  });
  await settleClient();
  assert.deepEqual(serviceCalls.at(-1), {
    path: "/api/ui/v1/workspace/effect",
    method: "POST"
  });
  assert.equal(maximumActiveServiceCalls, 5);
  await release("/api/ui/v1/workspace/effect");
  assert.deepEqual(await effect, { path: "/api/ui/v1/workspace/effect" });

  oldOwner.abort();
  const abandoned = await Promise.allSettled(oldReads);
  assert.equal(
    abandoned.every((item) => item.status === "rejected" && item.reason?.name === "AbortError"),
    true
  );

  const transientOwner = new AbortController();
  const transient = client.invoke("/workspace/transient", { signal: transientOwner.signal });
  transientOwner.abort();
  await assert.rejects(transient, (error) => error?.name === "AbortError");

  const nextOwner = new AbortController();
  const nextReads = [0, 1].map((index) =>
    client.invoke(`/workspace/next-${index}`, { signal: nextOwner.signal })
  );
  await settleClient();
  assert.equal(serviceCalls.some((call) => call.path.includes("transient")), false);
  assert.equal(serviceCalls.some((call) => call.path.includes("/next-")), false);

  await release("/api/ui/v1/workspace/old-0");
  assert.equal(serviceCalls.some((call) => call.path.endsWith("/next-0")), true);
  await release("/api/ui/v1/workspace/old-1");
  assert.equal(serviceCalls.some((call) => call.path.endsWith("/next-1")), true);
  for (let index = 2; index < 4; index += 1) {
    await release(`/api/ui/v1/workspace/old-${index}`);
  }
  await release("/api/ui/v1/workspace/next-0");
  await release("/api/ui/v1/workspace/next-1");
  assert.deepEqual(await Promise.all(nextReads), [
    { path: "/api/ui/v1/workspace/next-0" },
    { path: "/api/ui/v1/workspace/next-1" }
  ]);

  const snapshotOwner = new AbortController();
  const snapshot = client.invoke("/orchestrators?action=snapshot", {
    signal: snapshotOwner.signal
  });
  const routing = client.invoke("/orchestrators?action=routing");
  await settleClient();
  assert.equal(serviceCalls.some((call) => call.path.endsWith("action=snapshot")), true);
  assert.equal(serviceCalls.some((call) => call.path.endsWith("action=routing")), true);
  snapshotOwner.abort();
  await assert.rejects(snapshot, (error) => error?.name === "AbortError");
  await settleClient();
  assert.equal(serviceCalls.some((call) => call.path.endsWith("action=routing")), true);
  await release("/api/ui/v1/orchestrators?action=snapshot");
  assert.equal(serviceCalls.some((call) => call.path.endsWith("action=routing")), true);
  await release("/api/ui/v1/orchestrators?action=routing");
  assert.deepEqual(await routing, {
    path: "/api/ui/v1/orchestrators?action=routing"
  });

  assert.equal(maximumActiveServiceCalls <= 7, true);
  assert.equal(APPLICATION_CLIENT_LIMITS.maximumActiveReadRequests, 4);
  assert.equal(client.dispose(), true);
  assert.equal(client.dispose(), false);
});

test("explicit readOnly POSTs share read admission while mutation POSTs remain immediate", async () => {
  const calls = [];
  const pending = [];
  const client = new FirstPartyApplicationClient({
    fetchImpl: async (path, options) => {
      if (path === "/api/ui/session") return sessionResponse();
      return new Promise((resolve) => {
        calls.push({
          path,
          method: options.method,
          body: options.body,
          signal: options.signal
        });
        pending.push({ path, resolve });
      });
    }
  });
  const release = async (index) => {
    const request = pending[index];
    assert.ok(request, `missing transport ${index}`);
    request.resolve(jsonResponse({
      ok: true,
      status: 200,
      result: { index, path: request.path }
    }));
    await settleClient();
  };

  const firstOwner = new AbortController();
  const first = client.invoke("/vme/projects", {
    method: "POST",
    body: { action: "list" },
    signal: firstOwner.signal,
    readOnly: true
  });
  const second = client.invoke("/vme/projects", {
    method: "POST",
    body: { action: "load", project: { kind: "current" } },
    readOnly: true
  });
  await settleClient();
  assert.equal(calls.length, 2, "different read bodies can run concurrently");
  assert.deepEqual(JSON.parse(calls[0].body), { action: "list" });
  assert.deepEqual(JSON.parse(calls[1].body), { action: "load", project: { kind: "current" } });

  firstOwner.abort();
  await assert.rejects(first, (error) => error?.name === "AbortError");
  assert.equal(calls[0].signal.aborted, false, "detached read still owns its transport slot");
  const effect = client.invoke("/vme/projects", {
    method: "POST", body: { action: "create", confirmed: true }
  });
  await settleClient();
  assert.equal(calls.length, 3);
  assert.deepEqual(JSON.parse(calls[2].body), { action: "create", confirmed: true });
  await release(2);
  assert.deepEqual(await effect, { index: 2, path: "/api/ui/v1/vme/projects" });
  await release(0);
  await release(1);
  assert.deepEqual(await second, { index: 1, path: "/api/ui/v1/vme/projects" });

  await assert.rejects(
    client.invoke("/vme/projects", { method: "POST", readOnly: "yes" }),
    /readOnly must be a boolean/
  );
  const activeAtDispose = client.invoke("/vme/timeline", {
    method: "POST",
    body: { action: "capabilities" },
    readOnly: true
  });
  await settleClient();
  assert.equal(calls.length, 4);
  assert.equal(client.dispose(), true);
  await assert.rejects(
    activeAtDispose,
    (error) => error instanceof ApplicationClientError &&
      error.code === "ui.client_disposed"
  );
  assert.equal(calls[3].signal.aborted, true);
  await release(3);
  assert.equal(client.dispose(), false);
});

test("SSE events are delivered incrementally before the terminal chunk", async () => {
  let streamController;
  const first = finiteStreamText({ stage: "first" }).split("event: response.completed")[0];
  const terminal = `event: response.completed${finiteStreamText().split("event: response.completed")[1]}`;
  const body = new ReadableStream({
    start(controller) {
      streamController = controller;
      controller.enqueue(encoder.encode(first));
    }
  });
  const { client } = clientFor(() => streamResponse(body));
  const events = [];
  const pending = client.stream("/product/state", {
    onEvent: (event) => events.push(event)
  });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(events.length, 1);
  assert.deepEqual(events[0].data, { stage: "first" });
  streamController.enqueue(encoder.encode(terminal));
  streamController.close();
  const result = await pending;
  assert.deepEqual(result.result, { completed: true });
  assert.equal(result.eventCount, 2);
});

test("fragmented UTF-8 and line boundaries produce one exact event", async () => {
  const bytes = encoder.encode(finiteStreamText({ label: "Rocko 🪨" }));
  const body = new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    }
  });
  const { client } = clientFor(() => streamResponse(body));
  const events = [];
  const result = await client.stream("/product/state", {
    onEvent: (event) => events.push(event)
  });
  assert.equal(result.eventCount, 2);
  assert.deepEqual(events.map((event) => event.data), [{ label: "Rocko 🪨" }]);
});

test("SSE parsing enforces the per-event byte bound while reading", async () => {
  const body = new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode(`data: ${"x".repeat(80)}\n\n`));
      controller.close();
    }
  });
  const { client } = clientFor(() => streamResponse(body));
  await assert.rejects(
    client.stream("/product/state", {
      maxResponseBytes: 256,
      maxEventBytes: 32
    }),
    (error) => error instanceof ApplicationClientError &&
      error.code === "ui.stream_event_too_large"
  );
});

test("SSE event byte bounds include fragmented CRLF framing", async () => {
  const text = finiteStreamText({ label: "x".repeat(256) }).replaceAll("\n", "\r\n");
  const records = text
    .split("\r\n\r\n")
    .filter(Boolean)
    .map((record) => encoder.encode(`${record}\r\n\r\n`).byteLength);
  const exactRecordLimit = Math.max(...records);
  const fragmentedBody = () => new ReadableStream({
    start(controller) {
      for (const byte of encoder.encode(text)) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    }
  });

  const exact = clientFor(() => streamResponse(fragmentedBody())).client;
  const result = await exact.stream("/product/state", {
    maxResponseBytes: 4096,
    maxEventBytes: exactRecordLimit
  });
  assert.equal(result.eventCount, 2);

  const over = clientFor(() => streamResponse(fragmentedBody())).client;
  await assert.rejects(
    over.stream("/product/state", {
      maxResponseBytes: 4096,
      maxEventBytes: exactRecordLimit - 1
    }),
    (error) => error instanceof ApplicationClientError &&
      error.code === "ui.stream_event_too_large"
  );
});

test("SSE parsing enforces total bytes and the event-count bound", async () => {
  const totalBody = new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode("x".repeat(65)));
      controller.close();
    }
  });
  const first = clientFor(() => streamResponse(totalBody)).client;
  await assert.rejects(
    first.stream("/product/state", { maxResponseBytes: 64 }),
    (error) => error instanceof ApplicationClientError && error.code === "ui.response_too_large"
  );

  const countBody = new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode(finiteStreamText()));
      controller.close();
    }
  });
  const second = clientFor(() => streamResponse(countBody)).client;
  await assert.rejects(
    second.stream("/product/state", { maxEvents: 1 }),
    (error) => error instanceof ApplicationClientError && error.code === "ui.stream_event_limit"
  );
});

test("bounded chat-scale streams accept more than 128 ordered events", async () => {
  const records = [];
  for (let sequence = 1; sequence <= 256; sequence += 1) {
    const payload = JSON.stringify({
      sequence,
      event_type: "content.delta",
      data: { delta: "x", observed_model: "fixture", finish_reason: null }
    });
    records.push(`id: ${sequence}\nevent: content.delta\ndata: ${payload}\n\n`);
  }
  const terminal = JSON.stringify({
    schema_version: 1,
    request_id: "chat-many-events",
    capability_id: "orchestrators.chat",
    ok: true,
    status: 200,
    result: { status: "completed" }
  });
  records.push(`event: response.completed\ndata: ${terminal}\n\n`);
  const bytes = encoder.encode(records.join(""));
  const body = new ReadableStream({
    start(controller) {
      for (let offset = 0; offset < bytes.byteLength; offset += 37) {
        controller.enqueue(bytes.subarray(offset, Math.min(offset + 37, bytes.byteLength)));
      }
      controller.close();
    }
  });
  const events = [];
  const client = clientFor(() => streamResponse(body)).client;
  const result = await client.stream("/orchestrators/chat", {
    method: "POST",
    body: { action: "send" },
    onEvent: (event) => events.push(event.sequence)
  });

  assert.equal(APPLICATION_CLIENT_LIMITS.maximumStreamEvents, 65_536);
  assert.equal(result.eventCount, 257);
  assert.equal(events.length, 256);
  assert.deepEqual(events.slice(-3), [254, 255, 256]);
});

test("SSE parsing rejects sequence gaps and streams without a terminal receipt", async () => {
  const gap = finiteStreamText().replace('"sequence":1', '"sequence":2').replace("id: 1", "id: 2");
  const gapClient = clientFor(() => streamResponse(gap)).client;
  await assert.rejects(
    gapClient.stream("/product/state"),
    (error) => error instanceof ApplicationClientError && error.code === "ui.stream_invalid"
  );

  const incomplete = finiteStreamText().split("event: response.completed")[0];
  const incompleteClient = clientFor(() => streamResponse(incomplete)).client;
  await assert.rejects(
    incompleteClient.stream("/product/state"),
    (error) => error instanceof ApplicationClientError && error.code === "ui.stream_incomplete"
  );
});


test("only a chat send receives the longer stream timeout", async () => {
  let sent;
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path, options) => {
    if (path === "/api/ui/session") return sessionResponse();
    sent = { path, options };
    return new Promise((resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(options.signal.reason));
    });
  }});
  try {
    for (const [path, method, body, timeoutMs] of [
      ["/orchestrators/other", "POST", { action: "send" }, 2100000],
      ["/orchestrators/chat", "POST", { action: "cancel" }, 2100000],
      ["/orchestrators/chat", "PUT", { action: "send" }, 2100000],
      ["/orchestrators/chat", "POST", { action: "send" }, 2100001]
    ]) await assert.rejects(client.stream(path, { method, body, timeoutMs }), RangeError);
    assert.equal(sent, undefined);
    const abort = new AbortController();
    const rejected = assert.rejects(client.stream("/orchestrators/chat", { method: "POST", body: { action: "send" }, timeoutMs: 2100000, signal: abort.signal }));
    await settleClient();
    assert.ok(Number(sent.options.headers["X-Agent-Rocko-Timeout-Ms"]) <= 2100000);
    abort.abort(); await rejected;
  } finally { client.dispose(); }
});

test("only pack acquisition receives the longer bounded timeout and remains cancellable", async () => {
  let sent;
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path, options) => {
    if (path === "/api/ui/session") return sessionResponse();
    sent = { path, options };
    return new Promise((resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(options.signal.reason));
    });
  }});
  try {
    for (const [path, method, body, timeoutMs] of [
      ["/components/actions", "POST", { action: "pack_install" }, 1800000],
      ["/other/actions", "POST", { action: "pack_acquire" }, 1800000],
      ["/components/actions", "PUT", { action: "pack_acquire" }, 1800000],
      ["/components/actions", "POST", { action: "pack_acquire" }, 1800001]
    ]) await assert.rejects(client.invoke(path, { method, body, timeoutMs }), RangeError);
    assert.equal(sent, undefined);
    const abort = new AbortController();
    const pending = client.invoke("/components/actions", { method: "POST",
      body: { action: "pack_acquire", timeout_seconds: 1795 }, timeoutMs: 1800000,
      signal: abort.signal });
    const rejected = assert.rejects(pending);
    await settleClient();
    assert.equal(sent.path, "/api/ui/v1/components/actions");
    const timeout = Number(sent.options.headers["X-Agent-Rocko-Timeout-Ms"]);
    assert.ok(timeout > 1795000 && timeout <= 1800000);
    assert.equal(JSON.parse(sent.options.body).timeout_seconds, 1795);
    abort.abort(); await rejected;
    assert.equal(sent.options.signal.aborted, true);
  } finally { client.dispose(); }
});


test("model load and integrity review alone get the bounded cold-start allowance and remain cancellable", async () => {
  let sent;
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path, options) => {
    if (path === "/api/ui/session") return sessionResponse();
    sent = { path, options };
    return new Promise((resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(options.signal.reason));
    });
  }});
  try {
    for (const [path, method, action, timeoutMs] of [
      ["/models/fleet", "POST", "release", 1800000],
      ["/other", "POST", "load", 1800000],
      ["/models/fleet", "PUT", "load", 1800000],
      ["/models/fleet", "POST", "load", 1800001],
      ["/models/fleet", "POST", "load_plan", 1800001]
    ]) await assert.rejects(client.invoke(path, { method, body: { action }, timeoutMs }), RangeError);
    assert.equal(sent, undefined);
    for (const action of ["load", "load_plan"]) {
      const abort = new AbortController();
      const pending = client.invoke("/models/fleet", { method: "POST", body: { action },
        timeoutMs: 1800000, signal: abort.signal, readOnly: action === "load_plan" });
      const rejected = assert.rejects(pending);
      await settleClient();
      assert.equal(sent.path, "/api/ui/v1/models/fleet");
      const timeout = Number(sent.options.headers["X-Agent-Rocko-Timeout-Ms"]);
      assert.ok(timeout > 1795000 && timeout <= 1800000);
      abort.abort(); await rejected;
      assert.equal(sent.options.signal.aborted, action === "load",
        "a detached review retains its bounded read slot until it settles; a load aborts its transport");
    }
  } finally { client.dispose(); }
});


test("network failures and transport timeouts retain the dispatched request identity", async () => {
  for (const mode of ["network", "timeout"]) {
    let sentId;
    const client = new FirstPartyApplicationClient({ fetchImpl: async (path, init) => {
      if (path === "/api/ui/session") return sessionResponse();
      sentId = init.headers["X-Agent-Rocko-Request-Id"];
      if (mode === "network") throw new TypeError("Synthetic disconnected transport");
      return await new Promise((_resolve, reject) => init.signal.addEventListener("abort", () =>
        reject(new DOMException("Aborted", "AbortError")), { once: true }));
    } });
    try {
      await assert.rejects(client.invoke("/system/health", { timeoutMs: 200 }), (error) => {
        assert.ok(sentId); assert.equal(error.requestId, sentId);
        if (mode === "timeout") assert.equal(error.code, "ui.request_timeout");
        return true;
      });
    } finally { client.dispose(); }
  }
});
