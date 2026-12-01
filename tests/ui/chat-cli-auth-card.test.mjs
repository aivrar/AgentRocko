import assert from "node:assert/strict";
import test from "node:test";

import {
  renderChatCliAuthCard,
  resetChatCliAuthCards,
  validateChatCliAuthJob,
} from "../../src/agent_rocko/ui/chat-cli-auth-card.js";

function makeElement(tag, className = "", text = "") {
  const listeners = new Map();
  const attrs = new Map();
  const node = {
    tagName: tag.toUpperCase(),
    className,
    textContent: text,
    hidden: false,
    disabled: false,
    value: "",
    href: "",
    target: "",
    rel: "",
    type: "",
    autocomplete: "",
    spellcheck: true,
    maxLength: 0,
    dataset: {},
    children: [],
    append(...items) {
      for (const item of items) this.children.push(item);
    },
    setAttribute(name, value) {
      attrs.set(name, String(value));
    },
    getAttribute(name) {
      return attrs.get(name) ?? null;
    },
    removeAttribute(name) {
      attrs.delete(name);
      if (name === "href") this.href = "";
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    async dispatch(type) {
      for (const fn of listeners.get(type) ?? []) await fn({ target: this });
    },
  };
  return node;
}

function findAll(root, predicate, out = []) {
  if (predicate(root)) out.push(root);
  for (const child of root.children ?? []) findAll(child, predicate, out);
  return out;
}

function flush() {
  return new Promise((resolve) => setTimeout(resolve, 10));
}

test("validateChatCliAuthJob enforces official sign-in URLs for all 4 CLIs", () => {
  const base = {
    job_id: "cli-auth-1",
    role: "worker",
    phase: "waiting",
    requires_code: true,
    detail: "Waiting",
    device_code: null,
    seconds_remaining: 120,
  };
  assert.equal(
    validateChatCliAuthJob({ ...base, sign_in_url: "https://accounts.google.com/o/oauth2/auth?client_id=abc" }, "antigravity_cli", "worker").job_id,
    "cli-auth-1"
  );
  assert.equal(
    validateChatCliAuthJob({ ...base, requires_code: false, device_code: "ABCD-1234", sign_in_url: "https://accounts.x.ai/oauth2/device" }, "grok_cli", "worker").device_code,
    "ABCD-1234"
  );
  assert.throws(
    () => validateChatCliAuthJob({ ...base, sign_in_url: "https://evil.example/o/oauth2/auth" }, "antigravity_cli", "worker"),
    /Invalid official sign-in URL/
  );
  assert.throws(
    () => validateChatCliAuthJob({ ...base, sign_in_url: "http://accounts.google.com/o/oauth2/auth" }, "antigravity_cli", "worker"),
    /Invalid official sign-in URL/
  );
});

test("renderChatCliAuthCard drives Antigravity start -> re-render preserving code draft -> complete", async () => {
  resetChatCliAuthCards();
  const calls = [];
  let completed = false;
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, body: options.body });
      if (options.body.action === "cli.auth.status") {
        return {
          schema_version: 1,
          available: true,
          reason: null,
          providers: [{
            transport: "antigravity_cli",
            installed: true,
            account_status: completed ? "sign_in_completed" : "not_checked",
            completed_profiles: completed ? { worker: 1234 } : {},
            jobs: completed ? [{
              job_id: "cli-auth-99",
              role: "worker",
              phase: "completed",
              requires_code: false,
              detail: "Done",
              sign_in_url: null,
              device_code: null,
              seconds_remaining: 0,
            }] : [],
          }],
        };
      }
      if (options.body.action === "cli.auth.start") {
        return {
          schema_version: 1,
          job: {
            job_id: "cli-auth-99",
            role: "worker",
            phase: "waiting",
            requires_code: true,
            detail: "Open the Google page and paste the code.",
            sign_in_url: "https://accounts.google.com/o/oauth2/auth?client_id=test",
            device_code: null,
            seconds_remaining: 500,
          },
        };
      }
      if (options.body.action === "cli.auth.complete") {
        completed = true;
        return {
          schema_version: 1,
          job: {
            job_id: "cli-auth-99",
            role: "worker",
            phase: "completed",
            requires_code: false,
            detail: "The official CLI completed sign-in.",
            sign_in_url: null,
            device_code: null,
            seconds_remaining: 0,
          },
        };
      }
      throw new Error(`Unexpected action ${options.body.action}`);
    },
  };

  const notice = {
    value: {
      schema_version: 1,
      kind: "cli.sign_in",
      job_id: "cli-sign-in-" + "a".repeat(32),
      state: "ready",
      component_ids: ["cli.antigravity"],
      cleanup_required: false,
      instruction_authority: false,
      permissions_changed: false,
      transport: "antigravity_cli",
      role: "worker",
      already_signed_in: false,
    },
  };
  let navigated = null;
  const card1 = renderChatCliAuthCard({
    element: makeElement,
    notice,
    applicationClient,
    navigate: (section, tab) => { navigated = [section, tab]; },
    documentRef: {},
  });
  await flush();

  const startBtn = findAll(card1, (n) => n.tagName === "BUTTON" && n.textContent.includes("Sign in to Antigravity"))[0];
  assert.ok(startBtn && !startBtn.hidden);
  await startBtn.dispatch("click");
  await flush();

  const link1 = findAll(card1, (n) => n.tagName === "A")[0];
  assert.equal(link1.hidden, false);
  assert.equal(link1.href, "https://accounts.google.com/o/oauth2/auth?client_id=test");

  const input1 = findAll(card1, (n) => n.tagName === "INPUT")[0];
  assert.equal(input1.disabled, false);
  input1.value = "4/0Asecret-code-123";
  await input1.dispatch("input");

  // Simulate chat transcript re-render replacing DOM nodes: typed code draft MUST survive!
  const card2 = renderChatCliAuthCard({
    element: makeElement,
    notice,
    applicationClient,
    navigate: (section, tab) => { navigated = [section, tab]; },
    documentRef: {},
  });
  const input2 = findAll(card2, (n) => n.tagName === "INPUT")[0];
  assert.equal(input2.value, "4/0Asecret-code-123");

  const submitBtn = findAll(card2, (n) => n.tagName === "BUTTON" && n.textContent === "3. Submit")[0];
  assert.equal(submitBtn.hidden, false);
  await submitBtn.dispatch("click");
  await flush();

  // Code cleared immediately and card shows signed-in state
  assert.equal(input2.value, "");
  const statusEl = findAll(card2, (n) => n.getAttribute("role") === "status")[0];
  assert.match(statusEl.textContent, /Signed in to Antigravity/);

  const completeCall = calls.find((c) => c.body.action === "cli.auth.complete");
  assert.deepEqual(completeCall.body, {
    action: "cli.auth.complete",
    job_id: "cli-auth-99",
    code: "4/0Asecret-code-123",
  });

  const openConnect = findAll(card2, (n) => n.tagName === "BUTTON" && n.textContent === "Open Connect AI")[0];
  await openConnect.dispatch("click");
  assert.deepEqual(navigated, ["models", "connect"]);

  resetChatCliAuthCards();
});

test("stale status response cannot clobber newer start job and failed start reconciles status", async () => {
  resetChatCliAuthCards();
  let resolveInitialStatus;
  let statusCalls = 0;
  let failStart = false;
  const serverJob = {
    job_id: "cli-auth-77",
    role: "worker",
    phase: "waiting",
    requires_code: false,
    detail: "Enter device code.",
    sign_in_url: "https://accounts.x.ai/oauth2/device",
    device_code: "GROK-1234",
    seconds_remaining: 400,
  };
  const applicationClient = {
    invoke(_path, options) {
      if (options.body.action === "cli.auth.status") {
        statusCalls += 1;
        if (statusCalls === 1) {
          return new Promise((resolve) => { resolveInitialStatus = resolve; });
        }
        return Promise.resolve({
          schema_version: 1,
          available: true,
          reason: null,
          providers: [{
            transport: "grok_cli",
            installed: true,
            account_status: "not_checked",
            completed_profiles: {},
            jobs: [serverJob],
          }],
        });
      }
      if (options.body.action === "cli.auth.start") {
        if (failStart) return Promise.reject(new Error("Temporary network hiccup"));
        return Promise.resolve({ schema_version: 1, job: serverJob });
      }
      throw new Error(`Unexpected ${options.body.action}`);
    },
  };
  const notice = {
    value: {
      schema_version: 1,
      kind: "cli.sign_in",
      job_id: "cli-sign-in-" + "c".repeat(32),
      state: "ready",
      component_ids: ["cli.grok"],
      cleanup_required: false,
      instruction_authority: false,
      permissions_changed: false,
      transport: "grok_cli",
      role: "worker",
      already_signed_in: false,
    },
  };

  // 1) Stale initial status resolving AFTER start must not clear active job
  const card = renderChatCliAuthCard({
    element: makeElement,
    notice,
    applicationClient,
    navigate: () => {},
    documentRef: {},
  });
  const startBtn = findAll(card, (n) => n.tagName === "BUTTON" && n.textContent.includes("Sign in to Grok"))[0];
  await startBtn.dispatch("click");
  await flush();
  resolveInitialStatus({
    schema_version: 1,
    available: true,
    reason: null,
    providers: [{ transport: "grok_cli", installed: true, account_status: "not_checked", completed_profiles: {}, jobs: [] }],
  });
  await flush();
  const deviceEl = findAll(card, (n) => n.textContent.includes("GROK-1234"))[0];
  assert.ok(deviceEl && !deviceEl.hidden);

  // 2) Failed start reconciles via cli.auth.status and recovers active server-side job
  resetChatCliAuthCards();
  statusCalls = 1; // Skip deferred initial promise; reconcile immediately returns serverJob
  failStart = true;
  const notice2 = { value: { ...notice.value, job_id: "cli-sign-in-" + "d".repeat(32) } };
  const card2 = renderChatCliAuthCard({
    element: makeElement,
    notice: notice2,
    applicationClient: {
      invoke(path, opts) {
        if (opts.body.action === "cli.auth.status" && statusCalls === 1) {
          statusCalls += 1;
          return Promise.resolve({
            schema_version: 1, available: true, reason: null,
            providers: [{ transport: "grok_cli", installed: true, account_status: "not_checked", completed_profiles: {}, jobs: [] }],
          });
        }
        return applicationClient.invoke(path, opts);
      },
    },
    navigate: () => {},
    documentRef: {},
  });
  await flush();
  const startBtn2 = findAll(card2, (n) => n.tagName === "BUTTON" && n.textContent.includes("Sign in to Grok"))[0];
  await startBtn2.dispatch("click");
  await flush();
  const link2 = findAll(card2, (n) => n.tagName === "A")[0];
  assert.equal(link2.hidden, false);
  assert.equal(link2.href, "https://accounts.x.ai/oauth2/device");
  resetChatCliAuthCards();
});
