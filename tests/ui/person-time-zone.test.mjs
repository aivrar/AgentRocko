// Source335a X3: when the page opens its session it tells AR the browser's own zone name, so the times AR writes for
// the person are on the person's clock. No zone, a zone that is not a plain name, or a browser that cannot say: no
// header, and the page opens as before.
import assert from "node:assert/strict";
import test from "node:test";

import { FirstPartyApplicationClient } from "../../src/agent_rocko/ui/application-client.js";

const encoder = new TextEncoder();

function jsonResponse(value) {
  const body = JSON.stringify(value);
  return new Response(body, { status: 200, headers: {
    "Content-Type": "application/json", "Content-Length": String(encoder.encode(body).byteLength) } });
}

function sessionResponse() {
  return jsonResponse({
    schema_version: 1, session_id: `ui-${"a".repeat(32)}`, csrf_token: "b".repeat(43),
    api_prefix: "/api/ui/v1", expires_at_ms: 9_000_000_000_000, idle_timeout_seconds: 900
  });
}

async function sessionZoneHeader(browserSays) {
  const real = Intl.DateTimeFormat;
  Intl.DateTimeFormat = function () {
    if (browserSays instanceof Error) throw browserSays;
    return { resolvedOptions: () => ({ timeZone: browserSays }) };
  };
  const sent = [];
  const client = new FirstPartyApplicationClient({ fetchImpl: async (path, options) => {
    sent.push({ path, headers: new Headers(options.headers) });
    return path === "/api/ui/session" ? sessionResponse() : jsonResponse({ ok: true, result: { done: true } });
  } });
  try {
    assert.deepEqual(await client.invoke("/x?action=state"), { done: true }, "the page works either way");
  } finally { Intl.DateTimeFormat = real; client.dispose(); }
  const opened = sent.filter(row => row.path === "/api/ui/session");
  assert.equal(opened.length, 1);
  for (const other of sent.filter(row => row.path !== "/api/ui/session")) {
    assert.equal(other.headers.get("X-Agent-Rocko-Time-Zone"), null, "only the session open says it");
  }
  return opened[0].headers.get("X-Agent-Rocko-Time-Zone");
}

test("the session open carries the browser's own zone name", async () => {
  assert.equal(await sessionZoneHeader("America/Denver"), "America/Denver");
});

test("no zone, a zone that is not a plain name, or a browser that cannot say sends no zone", async () => {
  for (const says of [undefined, "", "x".repeat(65), "Asia/Kolkäta", "a b", new Error("no Intl")]) {
    assert.equal(await sessionZoneHeader(says), null, String(says));
  }
});
