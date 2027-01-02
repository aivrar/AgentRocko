import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  APP_ID_PATTERN,
  APPS_PANEL_LIMITS,
  BRIDGE_VERSION,
  createAppsPanel,
  mountCanvasAppHost,
  resolveBridgeDensity,
  resolveBridgeTheme,
  validateAppId,
  validateBridgeMessage,
  validateGithubRepoUrl,
} from "../../src/agent_rocko/ui/apps-panel.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const appsPanelPath = path.resolve(__dirname, "../../src/agent_rocko/ui/apps-panel.js");

class FakeNode {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.listeners = {};
    this.style = {};
    this.className = "";
    this.textContent = "";
    this.value = "";
    this.hidden = false;
    this.disabled = false;
    this.open = false;
    this.parent = null;
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node && typeof node === "object") node.parent = this;
      this.children.push(node);
    }
  }
  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }
  remove() {
    if (this.parent) {
      this.parent.children = this.parent.children.filter((c) => c !== this);
      this.parent = null;
    }
  }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }
  getAttribute(name) {
    return Object.hasOwn(this.attributes, name) ? this.attributes[name] : null;
  }
  addEventListener(type, fn) {
    if (!this.listeners[type]) this.listeners[type] = [];
    this.listeners[type].push(fn);
  }
  dispatchEvent(event) {
    for (const fn of this.listeners[event.type] || []) fn(event);
  }
  showModal() {
    this.open = true;
  }
  close() {
    this.open = false;
  }
  focus() {}
  querySelectorAll(selector) {
    const out = [];
    const visit = (node) => {
      if (!node || typeof node !== "object") return;
      if (selector === 'button[data-online-only="true"]') {
        if (node.tagName === "BUTTON" && node.dataset?.onlineOnly === "true") out.push(node);
      } else if (node.tagName === selector.toUpperCase()) {
        out.push(node);
      }
      for (const child of node.children || []) visit(child);
    };
    for (const child of this.children) visit(child);
    return out;
  }
}

function findNode(root, predicate) {
  if (!root || typeof root !== "object") return null;
  if (predicate(root)) return root;
  for (const child of root.children || []) {
    const hit = findNode(child, predicate);
    if (hit) return hit;
  }
  return null;
}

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
  assert.equal(src.includes("style.cssText"), false);
  assert.equal(src.includes("innerHTML"), false);
  assert.equal(src.includes("allow-same-origin"), false);
  assert.equal(src.includes('"allow-scripts allow-forms allow-downloads"'), true);
});

test("resolveBridgeTheme and validateBridgeMessage app.resize honor active theme and frame bounds", async () => {
  assert.equal(resolveBridgeTheme("daylight"), "light");
  assert.equal(resolveBridgeTheme("sand"), "light");
  assert.equal(resolveBridgeTheme("light"), "light");
  assert.equal(resolveBridgeTheme("midnight"), "dark");
  assert.equal(resolveBridgeTheme("contrast"), "dark");
  assert.equal(resolveBridgeDensity("compact"), "compact");
  assert.equal(resolveBridgeDensity("comfortable"), "normal");

  const nonce = "0123456789abcdef0123456789abcdef";
  assert.equal(
    validateBridgeMessage(
      { protocol: "rocko-app-bridge", version: BRIDGE_VERSION, type: "app.resize", app_id: "rocko-daw", session_nonce: nonce, height: 640 },
      "rocko-daw",
      nonce
    ).ok,
    true
  );
  assert.equal(
    validateBridgeMessage(
      { protocol: "rocko-app-bridge", version: BRIDGE_VERSION, type: "app.resize", app_id: "rocko-daw", session_nonce: nonce, height: -5 },
      "rocko-daw",
      nonce
    ).ok,
    false
  );

  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  const msgListeners = [];
  const posted = [];
  globalThis.document = {
    documentElement: { dataset: { theme: "daylight", density: "compact", dashboardLevel: "focus" } },
    createElement: (tag) => new FakeNode(tag),
  };
  globalThis.window = {
    location: { origin: "http://127.0.0.1:10190" },
    addEventListener: (type, fn) => { if (type === "message") msgListeners.push(fn); },
    removeEventListener: () => {},
  };
  try {
    const hostContainer = new FakeNode("div");
    const mounted = mountCanvasAppHost({
      host: hostContainer,
      app: { app_id: "rocko-daw", name: "Rocko DAW" },
      client: {
        invoke: async () => ({ state_revision: 3, tools: [], state: { bpm: 120 }, recent_activity: [] }),
      },
    });
    const fakeFrameWindow = { postMessage: (payload) => posted.push(payload) };
    mounted.iframe.contentWindow = fakeFrameWindow;
    for (const fn of msgListeners) {
      fn({
        source: fakeFrameWindow,
        origin: "null",
        data: { protocol: "rocko-app-bridge", version: BRIDGE_VERSION, type: "app.ready", app_id: "rocko-daw" },
      });
    }
    await new Promise((r) => setImmediate(r));
    assert.equal(posted.length, 1);
    assert.equal(posted[0].type, "host.init");
    assert.equal(posted[0].theme, "light");
    assert.equal(posted[0].theme_id, "daylight");
    assert.equal(posted[0].density, "compact");
    assert.equal(posted[0].dashboard_level, "focus");

    const liveNonce = posted[0].session_nonce;
    for (const fn of msgListeners) {
      fn({
        source: fakeFrameWindow,
        origin: "null",
        data: { protocol: "rocko-app-bridge", version: BRIDGE_VERSION, type: "app.resize", app_id: "rocko-daw", session_nonce: liveNonce, height: 99999 },
      });
    }
    assert.equal(mounted.iframe.style.height, `${APPS_PANEL_LIMITS.maxFrameHeightPx}px`);

    mounted.setAppearance({ theme: "midnight", density: "comfortable", dashboardLevel: "full" });
    assert.equal(posted.at(-1).theme, "dark");
    assert.equal(posted.at(-1).density, "normal");
    assert.equal(posted.at(-1).dashboard_level, "full");
    mounted.dispose();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

test("Canvas settles a delayed invocation without replacing a newer polled snapshot", async (t) => {
  const posted = [];
  const frame = { postMessage: msg => posted.push(msg) };
  let receive, finish, poll;
  const { document, window } = globalThis;
  t.after(() => Object.assign(globalThis, { document, window }));
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  globalThis.window = { addEventListener: (_, fn) => { receive = fn; }, removeEventListener() {} };
  t.mock.method(globalThis, "setTimeout", fn => { poll = fn; });
  const mounted = mountCanvasAppHost({
    host: new FakeNode("div"), app: { app_id: "rocko-daw" },
    client: { invoke: async (_, opts) => opts.body ? new Promise(resolve => { finish = resolve; })
      : { state_revision: opts.poll ? 3 : 1, state: { bpm: opts.poll ? 140 : 120 } } },
  });
  t.after(() => mounted.dispose());
  mounted.iframe.contentWindow = frame;
  const send = data => receive({ source: frame, origin: "null", data: {
    protocol: "rocko-app-bridge", version: BRIDGE_VERSION, app_id: "rocko-daw", ...data } });
  send({ type: "app.ready" });
  await new Promise(resolve => setImmediate(resolve));
  send({ type: "app.invoke", session_nonce: posted[0].session_nonce, request_id: "save", tool: "save_workspace_state" });
  await poll();
  assert.equal(posted.at(-1).type, "host.state.changed");
  assert.equal(posted.at(-1).state_revision, 3);
  finish({ app_id: "rocko-daw", state_revision: 2, result: { bpm: 130 } });
  await new Promise(resolve => setImmediate(resolve));
  const receipt = posted.at(-1);
  assert.equal(receipt.type, "host.invoke.error");
  assert.equal(receipt.request_id, "save");
  assert.equal(receipt.superseded, true);
  assert.equal(receipt.state_revision, 2);
  assert.equal(receipt.current_revision, 3);
  assert.ok(!("result" in receipt));
  mounted.setAppearance({ theme: "daylight" });
  assert.equal(posted.at(-1).initial_state.bpm, 140);
});

test("publish requires an unchanged app, repository and visibility through preview and click", async (t) => {
  const { document, window } = globalThis;
  t.after(() => Object.assign(globalThis, { document, window }));
  globalThis.document = { createElement: tag => new FakeNode(tag) };
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  const published = [];
  const panel = createAppsPanel({ initialTab: "publish", client: { invoke: async (path, { body }) => {
    if (path === "/apps") return { apps: [{ app_id: "rocko-daw" }, { app_id: "rocko-torrent" }] };
    if (body.action === "publish") published.push(body);
    return { files: ["rocko-app.json"], topic: "agent-rocko-app" };
  } } });
  t.after(() => panel.dispose());
  await new Promise(resolve => setImmediate(resolve));
  const [form] = panel.element.querySelectorAll("form");
  const [app, repo, visibility] = form.children;
  app.value = "rocko-daw";
  visibility.value = "public";
  const preview = () => form.listeners.submit[0]({ preventDefault() {} });
  const publish = () => findNode(panel.element, n => n.textContent === "Publish to GitHub");
  for (const [field, value, type] of [[visibility, "private", "change"], [app, "rocko-torrent", "change"], [repo, "edited", "input"]]) {
    await preview();
    const stale = publish();
    field.value = value;
    field.dispatchEvent({ type });
    assert.equal(publish(), null);
    await stale.listeners.click[0]();
  }
  const pending = preview();
  repo.dispatchEvent({ type: "input" });
  await pending;
  assert.equal(publish(), null);
  await preview();
  visibility.value = "public"; // No event, so the click must check the current form.
  await publish().listeners.click[0]();
  assert.equal(published.length, 0);
  visibility.value = "private";
  await preview();
  await publish().listeners.click[0]();
  assert.deepEqual(published, [{ action: "publish", app_id: "rocko-torrent", repo_name: "edited", visibility: "private" }]);
});

test("createAppsPanel isolates Discover/Publish from sticky initialAppId, routes Install component to models/install, and labels inputs/dialogs", async () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  globalThis.document = {
    documentElement: { dataset: { theme: "midnight" } },
    createElement: (tag) => new FakeNode(tag),
  };
  globalThis.window = {
    location: { origin: "http://127.0.0.1:10190" },
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  try {
    const navCalls = [];
    const notices = [];
    let openedStage = false;
    const discoverPanel = createAppsPanel({
      client: {
        invoke: async (path, opts) => {
          if (path === "/apps") {
            return {
              apps: [{ app_id: "rocko-daw", name: "Rocko DAW", version: "0.4.1", tier: 2, enabled: true, status: "ready" }],
              bundled_apps: [],
            };
          }
          if (path === "/apps/actions" && opts?.body?.action === "preflight") {
            return {
              app_id: "rocko-talking-studio",
              name: "Rocko Talking Studio",
              version: "0.3.1",
              tier: 1,
              plan_id: "plan-1",
              missing_components: [{ component_id: "speech.tts" }],
            };
          }
          return {};
        },
      },
      initialTab: "discover",
      initialAppId: "rocko-daw",
      navigate: (...args) => navCalls.push(args),
      notify: (m) => notices.push(m),
      openInCanvas: () => { openedStage = true; },
    });
    await new Promise((r) => setImmediate(r));

    // Mounting Discover must NOT auto-open the sticky installed app stage
    assert.equal(openedStage, false);

    // Every input on Discover must have an accessible aria-label
    const discoverInputs = discoverPanel.element.querySelectorAll("input");
    assert.ok(discoverInputs.length >= 5);
    for (const inp of discoverInputs) {
      assert.ok(inp.getAttribute("aria-label"), `Missing aria-label on input placeholder=${inp.placeholder}`);
    }

    // Trigger preflight via GitHub URL form and verify dialog aria-labelledby + models/install route
    const urlInput = discoverInputs.find((i) => i.getAttribute("aria-label") === "GitHub repository URL");
    urlInput.value = "https://github.com/aivrar/rocko-talking-studio";
    const forms = discoverPanel.element.querySelectorAll("form");
    await forms[1].listeners.submit[0]({ preventDefault() {} });

    const dialogs = discoverPanel.element.querySelectorAll("dialog");
    const preflightDialog = dialogs[0];
    assert.equal(preflightDialog.open, true);
    assert.ok(preflightDialog.getAttribute("aria-labelledby"));

    const installCompBtn = findNode(preflightDialog, (n) => n.tagName === "BUTTON" && n.textContent === "Install component");
    assert.ok(installCompBtn);
    installCompBtn.listeners.click[0]();
    assert.deepEqual(navCalls.at(-1), ["models", "install", { componentId: "speech.tts" }]);
    discoverPanel.dispose();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

test("apps-panel passes explicit preflight/install/update timeoutMs, shows busy preflight state, and supports non-destructive in-place update", async () => {
  const prevDoc = globalThis.document;
  const prevWin = globalThis.window;
  globalThis.document = {
    documentElement: { dataset: { theme: "midnight" } },
    createElement: (tag) => new FakeNode(tag),
  };
  globalThis.window = {
    location: { origin: "http://127.0.0.1:10190" },
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  try {
    const calls = [];
    let releasePreflight = null;
    let preflightPreview = {
      app_id: "rocko-daw",
      name: "Rocko DAW",
      version: "0.5.0",
      tier: 2,
      plan_id: "plan-upd-1",
      already_installed: true,
      missing_components: [],
    };
    const panel = createAppsPanel({
      client: {
        invoke: async (path, opts) => {
          calls.push({ path, opts });
          if (path === "/apps") {
            return {
              apps: [{ app_id: "rocko-daw", name: "Rocko DAW", version: "0.4.1", tier: 2, enabled: true, status: "ready" }],
              bundled_apps: [],
            };
          }
          if (path === "/apps/actions" && opts?.body?.action === "preflight") {
            return await new Promise((resolve) => {
              releasePreflight = () => resolve(preflightPreview);
            });
          }
          return { ok: true };
        },
      },
      initialTab: "discover",
    });
    await new Promise((r) => setImmediate(r));

    const inputs = panel.element.querySelectorAll("input");
    const urlInput = inputs.find((i) => i.getAttribute("aria-label") === "GitHub repository URL");
    urlInput.value = "https://github.com/aivrar/rocko-daw";
    const forms = panel.element.querySelectorAll("form");
    const checkBtn = findNode(forms[1], (n) => n.tagName === "BUTTON" && n.textContent === "Check app");
    assert.ok(checkBtn);

    const submitPromise = forms[1].listeners.submit[0]({ preventDefault() {} });
    // Busy state during preflight
    assert.equal(checkBtn.disabled, true);
    assert.equal(checkBtn.textContent, "Checking…");
    const preflightCall = calls.find((c) => c.opts?.body?.action === "preflight");
    assert.equal(preflightCall.opts.timeoutMs, 120_000);

    releasePreflight();
    await submitPromise;
    assert.equal(checkBtn.disabled, false);
    assert.equal(checkBtn.textContent, "Check app");

    // When preview.already_installed is true, confirmBtn is enabled as "Update app (keep data)" calling action: "update"
    const preflightDialog = panel.element.querySelectorAll("dialog")[0];
    assert.equal(preflightDialog.open, true);
    const updateBtn = findNode(preflightDialog, (n) => n.tagName === "BUTTON" && n.textContent === "Update app (keep data)");
    assert.ok(updateBtn);
    assert.equal(updateBtn.disabled, false);

    await updateBtn.listeners.click[0]();
    const updateCall = calls.find((c) => c.opts?.body?.action === "update");
    assert.ok(updateCall);
    assert.equal(updateCall.opts.body.plan_id, "plan-upd-1");
    assert.equal(updateCall.opts.timeoutMs, 600_000);

    // Fresh install also uses timeoutMs: 600_000
    preflightPreview = {
      app_id: "new-app",
      name: "New App",
      version: "1.0.0",
      tier: 1,
      plan_id: "plan-inst-2",
      already_installed: false,
      missing_components: [],
    };
    const discoverTabBtn = findNode(panel.element, (n) => n.tagName === "BUTTON" && n.textContent === "Discover & Wrap");
    discoverTabBtn.listeners.click[0]();
    const forms2 = panel.element.querySelectorAll("form");
    const urlInput2 = panel.element.querySelectorAll("input").find((i) => i.getAttribute("aria-label") === "GitHub repository URL");
    urlInput2.value = "https://github.com/aivrar/new-app";
    const sub2 = forms2[1].listeners.submit[0]({ preventDefault() {} });
    releasePreflight();
    await sub2;
    const installBtn = findNode(preflightDialog, (n) => n.tagName === "BUTTON" && n.textContent === "Confirm & install");
    assert.ok(installBtn);
    assert.equal(installBtn.disabled, false);
    await installBtn.listeners.click[0]();
    const installCall = calls.find((c) => c.opts?.body?.action === "install");
    assert.ok(installCall);
    assert.equal(installCall.opts.body.plan_id, "plan-inst-2");
    assert.equal(installCall.opts.timeoutMs, 600_000);

    panel.dispose();
  } finally {
    globalThis.document = prevDoc;
    globalThis.window = prevWin;
  }
});

test("createAppsPanel remembers the active Canvas app across refreshes and clears it on close or tab switch", async (t) => {
  const { document, window } = globalThis;
  t.after(() => Object.assign(globalThis, { document, window }));
  globalThis.document = {
    documentElement: { dataset: { theme: "midnight" } },
    createElement: (tag) => new FakeNode(tag),
  };
  globalThis.window = {
    location: { origin: "http://127.0.0.1:10190" },
    addEventListener: () => {},
    removeEventListener: () => {},
  };
  const store = new Map();
  const storage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, String(v)),
    removeItem: (k) => store.delete(k),
  };
  const client = {
    invoke: async (p) => {
      if (p === "/apps") {
        return {
          apps: [{ app_id: "rocko-daw", name: "Rocko DAW", version: "2.1.3", tier: 2, enabled: true, status: "ready" }],
          bundled_apps: [],
        };
      }
      return { state_revision: 1, tools: [], state: {}, recent_activity: [] };
    },
  };

  // First open via explicit initialAppId persists the active Canvas app
  const p1 = createAppsPanel({ client, initialTab: "installed", initialAppId: "rocko-daw", storage });
  await new Promise((r) => setImmediate(r));
  assert.equal(store.get("agent-rocko.active-canvas-app"), "rocko-daw");
  assert.ok(findNode(p1.element, (n) => n.tagName === "IFRAME"));
  p1.dispose();

  // Simulated browser refresh (initialAppId = null) automatically reopens rocko-daw in Canvas
  const p2 = createAppsPanel({ client, initialTab: "installed", initialAppId: null, storage });
  await new Promise((r) => setImmediate(r));
  const iframe = findNode(p2.element, (n) => n.tagName === "IFRAME");
  assert.ok(iframe, "Expected rocko-daw iframe to reopen automatically on refresh");
  assert.equal(iframe.src, "/apps/rocko-daw/");

  // Clicking Close clears the remembered Canvas app
  const closeBtn = findNode(p2.element, (n) => n.tagName === "BUTTON" && n.textContent === "Close");
  assert.ok(closeBtn);
  closeBtn.listeners.click[0]();
  assert.equal(store.has("agent-rocko.active-canvas-app"), false);
  p2.dispose();
});
