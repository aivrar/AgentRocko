import assert from "node:assert/strict";
import test from "node:test";
import { OperationsClient, OperationsClientError } from "../../src/agent_rocko/ui/operations-client.js";

function page(after = null, next = after, more = false, omitted = 0) {
  return {
    provider_id: "product-operation-directory",
    page: { after_operation_id: after, next_operation_id: next, has_more: more, requested_limit: 25 },
    operations: [], omitted_item_count: omitted,
    health: { provider_id: "product-operation-directory", state: omitted > 0 ? "partial" : "available", freshness: "fresh",
      completeness: more || omitted > 0 ? "partial" : "complete", observed_at_ns: 1, safe_error_code: omitted > 0 ? "operations.omitted" : null },
    watermark: { provider_id: "product-operation-directory", page: { after, next, has_more: more },
      generation: "test-directory", revision: 1, sequence: null, change_token: null, items: [] }
  };
}

test("inventory paging bounds every provider read and binds the requested cursor", async () => {
  const calls = [];
  const expected = page("job/a", "job/b", true, 1);
  const client = new OperationsClient({ invoke: async (...args) => { calls.push(args); return { operations: expected }; } });
  const controller = new AbortController();
  assert.equal(await client.readInventory({ afterOperationId: "job/a", signal: controller.signal }), expected);
  const url = new URL(calls[0][0], "http://localhost");
  assert.equal(url.pathname, "/product/state");
  assert.deepEqual(Object.fromEntries(url.searchParams), { operations_limit: "25", artifacts_limit: "1",
    supplemental_limit: "1", supplemental_provider: "optional-components", operations_after: "job/a" });
  assert.equal(calls[0][1].signal, controller.signal);
  assert.equal(calls[0][1].timeoutMs, 15000);
  for (const options of [{ limit: 100 }, { limit: true }, { limit: 0 }, { afterOperationId: "bad ?cursor" }]) {
    await assert.rejects(client.readInventory(options));
  }
  assert.equal(calls.length, 1);
});

test("inventory rejects crossed, stalled, malformed and oversized pages", async () => {
  const crossed = page("job/c", "job/d", true, 1);
  const stalled = page("job/a", "job/a", true, 1);
  const malformed = page("job/a");
  malformed.page.next_after_operation_id = malformed.page.next_operation_id;
  delete malformed.page.next_operation_id;
  const oversized = page("job/a");
  oversized.omitted_item_count = 26;
  for (const operations of [crossed, stalled, malformed, oversized, null]) {
    const client = new OperationsClient({ invoke: async () => ({ operations }) });
    await assert.rejects(client.readInventory({ afterOperationId: "job/a" }), OperationsClientError);
  }
  const client = new OperationsClient({ invoke: async () => ({ operations: page() }) });
  assert.equal((await client.readInventory()).page.after_operation_id, null);
});

test("inventory preserves transport and cancellation failures", async () => {
  for (const failure of [new Error("request failed"), new DOMException("cancelled", "AbortError")]) {
    const client = new OperationsClient({ invoke: async () => { throw failure; } });
    await assert.rejects(client.readInventory(), (error) => error === failure);
  }
});

test("inventory deadline is independently configurable and does not change other reads", async () => {
  const calls = [];
  const transport = { invoke: async (path, options) => {
    calls.push({ path, options });
    return path.startsWith("/product/state") ? { operations: page() }
      : { state: "available", records: [], content_included: false };
  } };
  const client = new OperationsClient(transport, { requestTimeoutMs: 1000, inventoryRequestTimeoutMs: 7000 });
  await client.readInventory();
  await client.readLogs();
  assert.equal(calls[0].options.timeoutMs, 7000);
  assert.equal(calls[1].options.timeoutMs, 1000);
  for (const inventoryRequestTimeoutMs of [0, -1, true, 900001, NaN, Infinity]) {
    assert.throws(() => new OperationsClient(transport, { inventoryRequestTimeoutMs }));
  }
});
