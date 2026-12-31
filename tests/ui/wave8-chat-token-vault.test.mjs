import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";

import {
  createChatTokenVault,
  detectChatSecrets,
  sanitizePromptWithVaultReceipt
} from "../../src/agent_rocko/ui/chat-token-vault.js";

const join = (...parts) => parts.join("");
const A20 = "Ab1Cd2Ef3Gh4Ij5Kl6Mn";
const GH = join("gh", "p_", "A1b2C3d4".repeat(5));
const OPENAI_PROJ = join("sk-", "proj-", A20, "_tail");
const OPENAI_SVCACCT = join("sk-", "svcacct-", A20, "_svc1");
const OPENAI_ADMIN = join("sk-", "admin-", A20, "_adm1");
const AWS_ASIA = join("AS", "IA", "0123456789ABCDEF");
const PEM_KEY = join("-----BEGIN ", "RSA ", "PRIVATE KEY-----");
const CUSTOM = "Zq9Wx8Ec7Rv6Tb5Yn4Um";
const STRONG_PW = "Correct-Horse_Battery:Staple";
const DB_URL_BASE = join("postgres://admin:", "Secr3tPass!", "@db.example.com:5432");
const DB_URL_FULL = DB_URL_BASE + "/mydb";
const digest = value => createHash("sha256").update(value).digest("hex");

class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.listeners = new Map(); this.dataset = {};
    this.attributes = {}; this.text = ""; this.value = ""; this.hidden = false; this.disabled = false; this.checked = false;
  }
  set textContent(value) { this.text = String(value); this.children = []; }
  get textContent() { return this.text + this.children.map(node => node.textContent).join(""); }
  append(...nodes) { for (const node of nodes) { node.parent = this; this.children.push(node); } }
  replaceChildren(...nodes) { this.text = ""; this.children = []; this.append(...nodes); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener(type, callback) { this.listeners.set(type, [...(this.listeners.get(type) ?? []), callback]); }
  dispatch(type, event = {}) {
    return (this.listeners.get(type) ?? []).map(callback =>
      callback({target: this, preventDefault() { this.prevented = true; }, ...event}));
  }
  focus() {}
  all() { return [this, ...this.children.flatMap(node => node.all())]; }
}
const fakeDocument = {createElement: tag => new Node(tag)};
const tick = () => new Promise(resolve => setImmediate(resolve));

function sendAnywayHarness(t) {
  const sendOptions = [];
  const sent = [];
  let draft = "";
  const applicationClient = {
    invoke: async () => ({providers: [{provider: "github", title: "GitHub"}]})
  };
  const vault = createChatTokenVault({
    applicationClient,
    documentRef: fakeDocument,
    getDraft: () => draft,
    setDraft: text => { draft = text; },
    onSendSanitized: (prompt, _recovery, _afterIntake, options) => {
      sent.push(prompt);
      sendOptions.push(options);
    }
  });
  t.after(() => vault.dispose());
  const click = async label => {
    const node = vault.element.all().find(n => n.tagName === "BUTTON" && n.textContent === label);
    assert.ok(node, `missing button ${label}`);
    const results = node.dispatch("click");
    await Promise.all(results);
    await tick();
    await tick();
  };
  return {vault, sent, sendOptions, click, submit: text => { draft = text; return vault.intercept(text); }};
}

test("JSON and dict credential forms are caught in chat-token-vault.js", () => {
  const cases = [
    [`{"api_key": "${CUSTOM}"}`, CUSTOM, "other"],
    [`{"password": "${STRONG_PW}"}`, STRONG_PW, "other"],
    [`{"access_token": "${CUSTOM}"}`, CUSTOM, "other"],
    [`{'secret': '${CUSTOM}'}`, CUSTOM, "other"],
    [`{"github_token": "${CUSTOM}"}`, CUSTOM, "connector:github"],
    [`{"api_key":"short","password":"${CUSTOM}"}`, CUSTOM, "other"],
    [`{"api_key": "${OPENAI_PROJ}"}`, OPENAI_PROJ, "endpoint:openai"]
  ];
  for (const [prompt, expectedToken, expectedTarget] of cases) {
    const found = detectChatSecrets(prompt);
    assert.equal(found.length, 1, prompt);
    assert.equal(found[0].token, expectedToken, prompt);
    assert.equal(found[0].suggestedTarget, expectedTarget, prompt);
  }
  const benign = [
    '{"api_key": "short"}',
    '{"password": "your_key_here"}',
    '{"access_token": "123e4567-e89b-12d3-a456-426614174000"}'
  ];
  for (const prompt of benign) {
    assert.deepEqual(detectChatSecrets(prompt), [], prompt);
  }
});

test("all 7 synced patterns from chat_secret_guard.py are detected in chat-token-vault.js", () => {
  const cases = [
    [`use ${OPENAI_SVCACCT}`, OPENAI_SVCACCT, "endpoint:openai", "OpenAI API key"],
    [`use ${OPENAI_ADMIN}`, OPENAI_ADMIN, "endpoint:openai", "OpenAI API key"],
    [`temp key ${AWS_ASIA}`, AWS_ASIA, "other", "AWS access key"],
    [`key:\n${PEM_KEY}\nMIIE...`, PEM_KEY, "other", "private key"],
    [`Authorization: Bearer ${CUSTOM}`, CUSTOM, "other", "Bearer token"],
    [`Authorization: Bearer ${OPENAI_PROJ}`, OPENAI_PROJ, "endpoint:openai", "OpenAI API key"],
    [`connect ${DB_URL_FULL}`, DB_URL_BASE, "other", "credentialed URL"],
    [`password: ${STRONG_PW}`, STRONG_PW, "other", "Token"],
    [`passwd: ${CUSTOM}`, CUSTOM, "other", "Token"]
  ];
  for (const [prompt, token, target, label] of cases) {
    const found = detectChatSecrets(prompt);
    assert.equal(found.length, 1, prompt);
    assert.equal(found[0].token, token, prompt);
    assert.equal(found[0].suggestedTarget, target, prompt);
    assert.equal(found[0].label, label, prompt);
  }
  // Placeholder URL passwords remain ignored, matching Python.
  assert.deepEqual(detectChatSecrets("postgres://admin:password@db.example.com:5432/mydb"), []);
  assert.deepEqual(detectChatSecrets("postgres://admin:${DB_PASS}@db.example.com:5432/mydb"), []);
});

test("opening brackets around known tokens preserve KNOWN target, label, and exact token", () => {
  const cases = [
    [`token: (${OPENAI_PROJ})`, OPENAI_PROJ, "endpoint:openai", "OpenAI API key"],
    [`token: [${OPENAI_PROJ}]`, OPENAI_PROJ, "endpoint:openai", "OpenAI API key"],
    [`token: ("${OPENAI_PROJ}")`, OPENAI_PROJ, "endpoint:openai", "OpenAI API key"],
    [`{"token": ["${OPENAI_PROJ}"]}`, OPENAI_PROJ, "endpoint:openai", "OpenAI API key"],
    [`myservice token: (${GH})`, GH, "connector:github", "GitHub"],
    [`Authorization: Bearer (${OPENAI_PROJ})`, OPENAI_PROJ, "endpoint:openai", "OpenAI API key"]
  ];
  for (const [prompt, token, target, label] of cases) {
    const found = detectChatSecrets(prompt);
    assert.equal(found.length, 1, prompt);
    assert.equal(found[0].token, token, prompt);
    assert.equal(found[0].suggestedTarget, target, prompt);
    assert.equal(found[0].label, label, prompt);
    const cleaned = sanitizePromptWithVaultReceipt(prompt, [token]);
    assert.equal(cleaned.includes(token), false, prompt);
  }
});

test("unclosed quotes and credentialed URL assignments align reviewedSecretSha256 with Python", async t => {
  const cases = [
    [`token: "${CUSTOM}`, CUSTOM],
    [`token: "${OPENAI_PROJ} trailing text`, OPENAI_PROJ],
    [`token: (${OPENAI_PROJ})`, OPENAI_PROJ],
    [`DB_PASSWORD=${DB_URL_FULL}`, DB_URL_BASE],
    [`{"password": "${DB_URL_FULL}"}`, DB_URL_BASE],
    [`{"api_key": "${CUSTOM}"}`, CUSTOM],
    [`GITHUB_TOKEN=${GH},[token vaulted securely]`, GH]
  ];
  for (const [prompt, expectedToken] of cases) {
    const h = sendAnywayHarness(t);
    assert.equal(h.submit(prompt), true, prompt);
    await h.click("Send anyway (not a secret)");
    assert.deepEqual(h.sent, [prompt], prompt);
    assert.deepEqual(h.sendOptions, [{reviewedSecretSha256: [digest(expectedToken)]}], prompt);
  }
});

test("new JS patterns stay linear-time on 48 KB adversarial inputs", () => {
  const inputs = [
    '{"api_key":"' + "a".repeat(48000),
    "a_".repeat(24000),
    "a_a_a_a_ ".repeat(5000),
    "Authorization: Bearer " + ".".repeat(48000) + "x",
    "postgres://" + "a:".repeat(12000)
  ];
  for (const sample of inputs) {
    const started = performance.now();
    detectChatSecrets(sample.slice(0, 48 * 1024));
    const elapsed = performance.now() - started;
    assert.ok(elapsed < 50, `slow scan: ${elapsed.toFixed(2)} ms`);
  }
});
