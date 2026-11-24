import assert from "node:assert/strict";
import test from "node:test";
import { buildDebugReport, formatDebugError, rememberBrowserIncident } from "../../src/agent_rocko/ui/debug-report.js";
import { OperationsClient } from "../../src/agent_rocko/ui/operations-client.js";

test("debug reports join bounded identities without copying private content", async () => {
  const calls = [];
  const client = { diagnosticSourceRevision: "a".repeat(64), async invoke(path) {
    calls.push(path);
    if (path === "/system/health") return { build_id: "build-test" };
    return { records: [{ event_id: "log-test", event_type: "test.failed", level: "ERROR",
      message: "PRIVATE", details: { apiKey: "PRIVATE", exception: { type: "KeyError", frames: [], message: "PRIVATE" } } }],
      skipped_records: 0, omitted_for_size: 0 };
  } };
  const text = await buildDebugReport(client, { requestId: "request-1", steps: [
    { status: "failed", kind: "tool", detail: "PRIVATE", arguments: { token: "PRIVATE" } }] });
  assert.ok(!text.includes("PRIVATE"));
  const report = JSON.parse(text);
  assert.equal(report.scope.request_id, "request-1");
  assert.equal(report.runtime.source_revision, "a".repeat(64));
  assert.equal(report.logs[0].exception.type, "KeyError");
  assert.deepEqual(JSON.parse(new URLSearchParams(calls[1].split("?")[1]).get("correlation")), { request_id: "request-1" });
  assert.equal(report.coverage.raw_content_included, false);
});

test("failed readers give a partial report and browser incidents stay bounded", async () => {
  for (let i = 0; i < 30; i++) rememberBrowserIncident("test", { name: "Error", code: "test.failed", message: "PRIVATE" });
  const error = Object.assign(new Error("Unavailable"), { code: "logs.denied", requestId: "request-2", status: 403 });
  const report = JSON.parse(await buildDebugReport({ async invoke() { throw error; } }));
  assert.equal(report.coverage.log_read_failed, true);
  assert.equal(report.browser_incidents.length, 20);
  assert.ok(!JSON.stringify(report).includes("PRIVATE"));
  const visible = formatDebugError(error, "Fallback");
  for (const value of ["Unavailable", "logs.denied", "403", "request-2"]) assert.ok(visible.includes(value));
});

test("log correlation is sent to the server and mixed-request responses are refused", async () => {
  let path, request = "request-1";
  const client = new OperationsClient({ async invoke(value) {
    path = value;
    return { state: "available", content_included: false, skipped_records: 0, records: [{
      event_id: `log-${"a".repeat(32)}`, occurred_at: "2026-09-05T12:00:00Z",
      occurred_at_ns: 1_788_609_600_000_000_000, level: "ERROR", event_type: "test.failed",
      component: "test.reader", correlation: { request_id: request }, outcome: "failed",
      duration_ms: null, redactions: [], truncated: false, content_included: false,
    }] };
  } });
  await client.readLogs({ requestId: "request-1" });
  assert.deepEqual(JSON.parse(new URLSearchParams(path.split("?")[1]).get("correlation")), { request_id: "request-1" });
  request = "other-request";
  await assert.rejects(client.readLogs({ requestId: "request-1" }), /crossed/);
});

test("persistent browser incidents and malformed metadata cannot export private payloads", async () => {
  const prior = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  let stored;
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: {
    setItem(_key, value) { stored = value; }
  } });
  try {
    rememberBrowserIncident("window.error", { name: "TypeError", message: "PRIVATE" }, {
      filename: "http://localhost:10190/ui/app.js?token=PRIVATE", lineno: 42, colno: 7,
    });
    assert.ok(!stored.includes("PRIVATE"));
    assert.deepEqual(JSON.parse(stored).at(-1).location, { file: "/ui/app.js", line: 42, column: 7 });
    const report = await buildDebugReport({ async invoke() { return { skipped_records: { token: "PRIVATE" },
      omitted_for_size: { token: "PRIVATE" }, records: [{ occurred_at: { token: "PRIVATE" } }] }; } },
      { steps: [{ sequence: { token: "PRIVATE" } }], savedPage: { after_sequence: { token: "PRIVATE" } } });
    assert.ok(!report.includes("PRIVATE"));
  } finally {
    if (prior) Object.defineProperty(globalThis, "localStorage", prior); else delete globalThis.localStorage;
  }
});
