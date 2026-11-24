import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

// Import the browser module without depending on package.json module settings.
const source = await readFile(new URL("../../src/agent_rocko/ui/connection-notice.js", import.meta.url), "utf8");
const { connectionNoticeState: project } = await import(
  `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`
);

test("healthy and initial pending states stay hidden", () => {
  for (const status of ["ready", "loading", "refreshing", "suspended"]) {
    assert.deepEqual(project({ status, error: null }), {
      visible: false,
      disabled: status !== "ready"
    });
  }
});

test("read error is visible and permits a connection check", () => {
  assert.deepEqual(project({ status: "error", error: null }), {
    visible: true, disabled: false
  });
});

test("retained errors stay visible throughout pending states", () => {
  for (const status of ["loading", "refreshing", "suspended"]) {
    assert.deepEqual(project({ status, error: new Error("offline") }), {
      visible: true, disabled: true
    });
  }
});

test("failed initial read stays visible until successful recovery", () => {
  let visible = false;
  for (const [status, error, expected] of [
    ["loading", null, false],
    ["error", new Error("offline"), true],
    ["loading", null, true],
    ["suspended", null, true],
    ["refreshing", null, true],
    ["ready", new Error("retained"), true],
    ["ready", null, false],
    ["refreshing", null, false]
  ]) {
    visible = project({ status, error }, visible).visible;
    assert.equal(visible, expected, status);
  }
});
