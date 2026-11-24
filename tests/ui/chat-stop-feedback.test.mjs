import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

test("the execution mode help says Full auto may install Agent Rocko changes and other installs still ask", () => {
  const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
  const start = source.indexOf('const executionNotice = element("span", "conversation-help", "');
  const line = source.slice(start, source.indexOf("\n", start));
  assert.ok(start >= 0, "the execution mode help must be present");
  assert.match(line, /Full auto may change and install Agent Rocko itself when you ask it to\./);
  assert.match(line, /Other downloads and installs, paid media, destructive actions and stopping runtimes still ask\./);
  assert.doesNotMatch(line, /Downloads, installs, paid media/);
});

test("chat preserves the client Stop guidance when its request fails", async () => {
  const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
  const cancel = source.indexOf("conversationClient.cancel(handle).catch");
  const start = source.lastIndexOf('  stop.addEventListener("click", () => {', cancel);
  const end = source.indexOf("\n  });", start);
  assert.ok(start >= 0 && end > start, "chat Stop handler must be present");
  let click, displayed, reported;
  const cause = new Error("cleanup unavailable");
  const guidance = "Stop could not be confirmed. Check the request status.";
  const context = vm.createContext({
    stop: { addEventListener: (_event, handler) => { click = handler; } },
    error: { dataset: {} }, clearError() {}, handle: {}, isMounted: () => true,
    showError: (message) => { displayed = message; },
    reportBrowserError: (_label, error) => { reported = error; },
    conversationClient: { cancel: async () => { throw cause; }, state: () => ({ error: { message: guidance } }) }
  });
  vm.runInContext(source.slice(start, end + "\n  });".length), context);
  click();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(displayed, guidance);
  assert.equal(reported, cause);
});
