import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function declaration(name) {
  const start = source.indexOf(`function ${name}(`);
  assert.ok(start >= 0);
  return source.slice(start, source.indexOf("\n}", start) + 2);
}

function harness() {
  const uiState = {
    productState: { status: "ready", snapshot: { health: { state: "available" } }, error: null },
    settingsReady: false, settingsError: null
  };
  const classes = new Map();
  const elements = {
    connectionNotice: { hidden: true }, connectionCheck: {},
    serviceState: { classList: { toggle(name, enabled) { classes.set(name, enabled); } } },
    serviceStateLabel: { textContent: "" }, workspaceHeaderState: {}
  };
  const names = ["productHealthLabel", "applicationHealthLabel", "updateServiceState"];
  const api = vm.runInNewContext(`${names.map(declaration).join("\n")}\n({${names.join(",")}})`, {
    uiState, elements, connectionNoticeState: () => ({ visible: false, disabled: false })
  });
  return { ...api, uiState, elements, classes };
}

test("service status reflects Settings initialization, exhaustion and recovery", () => {
  const h = harness();
  h.updateServiceState();
  assert.equal(h.elements.serviceStateLabel.textContent, "Loading settings");
  assert.equal(h.classes.get("ready"), false);
  h.uiState.settingsError = new Error("timeout");
  h.updateServiceState();
  assert.equal(h.elements.serviceStateLabel.textContent, "Settings unavailable");
  assert.equal(h.classes.get("ready"), false);
  assert.equal(h.classes.get("unavailable"), true);
  // Product health remains its own fact, independent of Settings initialization.
  assert.equal(h.productHealthLabel(h.uiState.productState.snapshot), "Ready");
  h.uiState.settingsReady = true;
  h.uiState.settingsError = null;
  h.updateServiceState();
  assert.equal(h.elements.serviceStateLabel.textContent, "Ready");
  assert.equal(h.classes.get("ready"), true);
  assert.equal(h.classes.get("unavailable"), false);
});

for (const [status, error, expected] of [
  ["error", new Error("offline"), "Unavailable"],
  ["suspended", null, "Paused"],
  ["refreshing", new Error("offline"), "Recovering"]
]) {
  test(`product ${status} takes precedence over a Settings failure`, () => {
    const h = harness();
    Object.assign(h.uiState.productState, { status, error });
    h.uiState.settingsError = new Error("settings timeout");
    h.updateServiceState();
    assert.equal(h.elements.serviceStateLabel.textContent, expected);
    assert.equal(h.classes.get("ready"), false);
  });
}

test("a failed preference write does not erase successfully loaded Settings", () => {
  const h = harness();
  h.uiState.settingsReady = true;
  h.uiState.settingsError = new Error("revision conflict");
  h.updateServiceState();
  assert.equal(h.elements.serviceStateLabel.textContent, "Ready");
});
