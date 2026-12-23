import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  APP_ID_PATTERN,
  APPS_PANEL_LIMITS,
  BRIDGE_VERSION,
  validateAppId,
  validateBridgeMessage,
  validateGithubRepoUrl,
} from "../../src/agent_rocko/ui/apps-panel.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const appsPanelPath = path.resolve(__dirname, "../../src/agent_rocko/ui/apps-panel.js");

test("APP_ID_PATTERN and validateAppId enforce safe lowercase IDs", () => {
  assert.equal(validateAppId("rocko-app-manager"), true);
  assert.equal(validateAppId("daw-2"), true);
  assert.equal(validateAppId("Bad_Caps"), false);
  assert.equal(validateAppId("../escape"), false);
  assert.equal(validateAppId("a"), false);
  assert.ok(APP_ID_PATTERN.test("pad-lite"));
});

test("validateGithubRepoUrl accepts canonical HTTPS GitHub URLs and rejects unsafe forms", () => {
  assert.equal(validateGithubRepoUrl("https://github.com/aivrar/rocko-daw").ok, true);
  assert.equal(validateGithubRepoUrl("https://github.com/aivrar/rocko-daw/tree/main").ok, true);
  assert.equal(validateGithubRepoUrl("http://github.com/aivrar/rocko-daw").ok, false);
  assert.equal(validateGithubRepoUrl("https://user:pass@github.com/aivrar/rocko-daw").ok, false);
  assert.equal(validateGithubRepoUrl("https://github.com/aivrar/rocko-daw.git").ok, false);
  assert.equal(validateGithubRepoUrl("https://github.com/aivrar/rocko-daw#frag").ok, false);
  assert.equal(validateGithubRepoUrl("https://evil.example/aivrar/rocko-daw").ok, false);
});

test("validateBridgeMessage enforces protocol, version, app_id, nonce, depth, and size", () => {
  const nonce = "0123456789abcdef0123456789abcdef";
  assert.equal(
    validateBridgeMessage(
      { protocol: "rocko-app-bridge", version: BRIDGE_VERSION, type: "app.ready", app_id: "rocko-app-manager" },
      "rocko-app-manager",
      nonce
    ).ok,
    true
  );
  assert.equal(
    validateBridgeMessage(
      {
        protocol: "rocko-app-bridge",
        version: BRIDGE_VERSION,
        type: "app.invoke",
        app_id: "rocko-app-manager",
        session_nonce: nonce,
        request_id: "req-1",
        tool: "save_workspace_state",
        arguments: { workspace_note: "hi" },
      },
      "rocko-app-manager",
      nonce
    ).ok,
    true
  );
  // Wrong nonce rejected
  assert.equal(
    validateBridgeMessage(
      {
        protocol: "rocko-app-bridge",
        version: BRIDGE_VERSION,
        type: "app.invoke",
        app_id: "rocko-app-manager",
        session_nonce: "wrong",
        request_id: "req-1",
        tool: "save_workspace_state",
      },
      "rocko-app-manager",
      nonce
    ).ok,
    false
  );
  // Mismatched app_id rejected
  assert.equal(
    validateBridgeMessage(
      { protocol: "rocko-app-bridge", version: BRIDGE_VERSION, type: "app.ready", app_id: "other-app" },
      "rocko-app-manager",
      nonce
    ).ok,
    false
  );
  // Deeply nested object rejected
  let deep = { x: 1 };
  for (let i = 0; i < APPS_PANEL_LIMITS.maxMessageDepth + 3; i += 1) {
    deep = { nested: deep };
  }
  assert.equal(
    validateBridgeMessage(
      {
        protocol: "rocko-app-bridge",
        version: BRIDGE_VERSION,
        type: "app.invoke",
        app_id: "rocko-app-manager",
        session_nonce: nonce,
        request_id: "req-deep",
        tool: "save_workspace_state",
        arguments: deep,
      },
      "rocko-app-manager",
      nonce
    ).ok,
    false
  );
});

test("apps-panel.js complies with strict CSP, no innerHTML, and opaque sandbox", () => {
  const src = fs.readFileSync(appsPanelPath, "utf8");
  assert.equal(src.includes('setAttribute("style"'), false);
  assert.equal(src.includes("innerHTML"), false);
  assert.equal(src.includes("allow-same-origin"), false);
  assert.equal(src.includes('"allow-scripts allow-forms allow-downloads"'), true);
});
