import assert from "node:assert/strict";
import test from "node:test";
import { FirstPartyApplicationClient } from "../../src/agent_rocko/ui/application-client.js";

const tick = () => new Promise((resolve) => setImmediate(resolve));
const json = (value) => new Response(JSON.stringify(value), {
  headers: { "Content-Type": "application/json", "Content-Length": String(Buffer.byteLength(JSON.stringify(value))) }
});

function harness(stage) {
  const timers = new Map();
  let sequence = 0;
  let blocked = true;
  let fetches = 0;
  const client = new FirstPartyApplicationClient({
    setTimeoutImpl(callback) { timers.set(++sequence, callback); return sequence; },
    clearTimeoutImpl(id) { timers.delete(id); },
    fetchImpl: async (path, { signal }) => {
      if (path === "/api/ui/session") return json({ schema_version: 1,
        session_id: `ui-${"a".repeat(32)}`, csrf_token: "b".repeat(43),
        api_prefix: "/api/ui/v1", expires_at_ms: 9_000_000_000_000,
        idle_timeout_seconds: 900 });
      fetches += 1;
      if (!blocked) return json({ ok: true, result: { recovered: true } });
      if (stage === "headers") return new Promise((resolve, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason), { once: true });
      });
      return new Response(new ReadableStream({ start(controller) {
        signal.addEventListener("abort", () => controller.error(signal.reason), { once: true });
      } }), { headers: { "Content-Type": "application/json", "Content-Length": "2" } });
    }
  });
  return { client, timers, fire() { for (const callback of [...timers.values()]) callback(); },
    recover() { blocked = false; }, get fetches() { return fetches; } };
}

for (const stage of ["headers", "body"]) {
  test(`owned timeout during ${stage} is actionable and releases the read slot`, async () => {
    const h = harness(stage);
    const pending = h.client.invoke("/system/health", { timeoutMs: 1000 });
    const rejected = assert.rejects(pending, (error) => error.code === "ui.request_timeout"
      && error.message === "The request timed out. Review saved activity before retrying.");
    await tick();
    assert.equal(h.timers.size, 1);
    h.fire();
    await rejected;
    await tick();
    assert.equal(h.timers.size, 0);
    assert.equal(h.fetches, 1, "timeouts must not replay requests");
    h.recover();
    assert.deepEqual(await h.client.invoke("/system/health"), { recovered: true });
    assert.equal(h.timers.size, 0);
    h.client.dispose();
  });
}

for (const mode of ["external", "dispose", "timeout then external", "timeout then dispose"]) {
  test(`${mode} cancellation is not mislabeled as a request timeout`, async () => {
    const h = harness("headers");
    const owner = new AbortController();
    const pending = h.client.invoke("/system/health", { signal: owner.signal });
    const rejected = assert.rejects(pending, (error) => error.code !== "ui.request_timeout");
    await tick();
    if (mode.startsWith("timeout")) h.fire();
    if (mode.endsWith("external")) owner.abort();
    else h.client.dispose();
    await rejected;
    await tick();
    if (mode === "external") {
      // View detachment intentionally leaves the shared bounded transport
      // admitted until completion; the owner has already received cancellation.
      assert.equal(h.timers.size, 1);
      h.fire();
      await tick();
    }
    assert.equal(h.timers.size, 0);
    assert.equal(h.fetches, 1);
    h.client.dispose();
  });
}
