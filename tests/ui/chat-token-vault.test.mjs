import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";

import {
  createChatTokenVault,
  detectChatSecrets,
  sanitizePromptWithVaultReceipt,
  safeVaultError,
  VAULT_PLACEHOLDER
} from "../../src/agent_rocko/ui/chat-token-vault.js";
import {needsEndpointKeyIntake, prepareEndpointKeyPrompt} from "../../src/agent_rocko/ui/endpoint-key-intake.js";

// Fixtures are assembled at run time so no literal provider-format token sits in the repository.
const join = (...parts) => parts.join("");
const GH = join("gh", "p_", "A1b2C3d4".repeat(5));
const GH_PAT = join("github", "_pat_", "11AB0CD", "_", "e5F6g7H8".repeat(4));
const GH_OAUTH = join("gh", "o_", "Z9y8X7w6".repeat(5));
const TELEGRAM = join("1234567890", ":", "AAH", "d5F6g7H8j9K0".repeat(3));
const DISCORD = join("MTA1NjM0NzY3ODk2MjM0NTY3OA", ".", "GhJkLm", ".", "abcDEF012345ghiJKL678901mnoP");
const OPENROUTER = join("sk-", "or-v1-", "0a1b2c3d".repeat(8));
const ANTHROPIC = join("sk-", "ant-api03-", "Ab1Cd2Ef3Gh4Ij5Kl6Mn7");
const OPENAI = join("sk-", "proj-", "Ab1Cd2Ef3Gh4Ij5Kl6Mn7");
const XAI = join("xai", "-", "Ab1Cd2Ef3Gh4Ij5Kl6Mn7");
const GROQ = join("gsk", "_", "Ab1Cd2Ef3Gh4Ij5Kl6Mn7");
const HF = join("hf", "_", "Ab1Cd2Ef3Gh4Ij5Kl6Mn7");
const GEMINI = join("AI", "za", "SyA1b2C3d4E5f6G7h8I9j0K1l2M3n4O5");
const CUSTOM = "Zx9Qw8Er7Ty6Ui5Op4As3";
const JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.abcdefghij1234";
const digest = value => createHash("sha256").update(value).digest("hex");

test("detectChatSecrets catches provider formats with their vault targets", () => {
  const cases = [
    [`here is my token ${GH}`, GH, "connector:github", "GitHub"],
    [GH_PAT, GH_PAT, "connector:github", "GitHub"],
    [`use ${GH_OAUTH} please`, GH_OAUTH, "connector:github", "GitHub"],
    [`bot ${TELEGRAM}`, TELEGRAM, "connector:telegram", "Telegram"],
    [`discord: ${DISCORD}`, DISCORD, "connector:discord", "Discord"],
    [OPENROUTER, OPENROUTER, "endpoint:openrouter", "OpenRouter API key"],
    [ANTHROPIC, ANTHROPIC, "endpoint:anthropic", "Anthropic API key"],
    [OPENAI, OPENAI, "endpoint:openai", "OpenAI API key"],
    [XAI, XAI, "endpoint:xai", "xAI API key"],
    [GROQ, GROQ, "endpoint:groq", "Groq API key"],
    [HF, HF, "endpoint:huggingface", "Hugging Face API key"],
    [GEMINI, GEMINI, "endpoint:gemini", "Gemini API key"],
    [DISCORD + ".", DISCORD, "connector:discord", "Discord"],
    [JWT, JWT, "other", "JWT"]
  ];
  for (const [prompt, token, target, label] of cases) {
    const found = detectChatSecrets(prompt);
    assert.equal(found.length, 1, prompt);
    assert.equal(found[0].token, token);
    assert.equal(found[0].suggestedTarget, target);
    assert.equal(found[0].label, label);
    assert.equal(prompt.slice(found[0].start, found[0].end), token);
  }
});

test("detectChatSecrets reads labeled tokens for any service and maps known names", () => {
  const cases = [
    [`myservice token: ${CUSTOM}`, "other", "myservice"],
    [`CUSTOM_TOKEN=${CUSTOM}`, "other", "CUSTOM_TOKEN"],
    [`MY_CUSTOM_TOKEN="${CUSTOM}"`, "other", "MY_CUSTOM_TOKEN"],
    [`discord bot token = ${CUSTOM}`, "connector:discord", "Discord"],
    [`DISCORD_BOT_TOKEN=${CUSTOM}`, "connector:discord", "Discord"],
    [`telegram token is ${CUSTOM}`, "connector:telegram", "Telegram"],
    [`my github token: ${CUSTOM}.`, "connector:github", "GitHub"],
    [`outlook token: ${CUSTOM}`, "connector:microsoft_mail", "Outlook"],
    [`twitter token: ${CUSTOM}`, "connector:x", "X"]
  ];
  for (const [prompt, target, label] of cases) {
    const found = detectChatSecrets(prompt);
    assert.equal(found.length, 1, prompt);
    assert.equal(found[0].token, CUSTOM, prompt);
    assert.equal(found[0].suggestedTarget, target, prompt);
    assert.equal(found[0].label, label, prompt);
  }
  // A provider format inside an assignment is reported once, with the provider's own target.
  const assigned = detectChatSecrets(`GITHUB_TOKEN=${GH}\nagain ${GH}`);
  assert.deepEqual(assigned.map(row => [row.token, row.suggestedTarget]), [[GH, "connector:github"]]);
  assert.equal(detectChatSecrets(`Slack ${join("xo", "xb-", "1234567890-abcdefghij")}`)[0].suggestedTarget, "other");
});

test("detectChatSecrets ignores prose, hashes, UUIDs, URLs, paths and prompts owned by key intake", () => {
  const sha1 = "3f786850e387550fdab836ed7e6dc881de23001b";
  const quiet = [
    "How do I count tokens in a 4096 context window?",
    "Please fix the token refresh bug in auth.py and add a test.",
    `commit ${sha1} fixed it`, `token: ${sha1}`, `token: ${"ab12".repeat(16)}`,
    "token: 123e4567-e89b-12d3-a456-426614174000",
    "token: https://example.com/a1b2c3d4e5f6g7h8i9", "token=/usr/local/bin/tool12345678",
    String.raw`key: E:\AgentRocko\src\agent_rocko\tool1.py`, "secret: ~/configs/settings2025.json",
    "token: ./nested1/settings2025.json", "token: ../nested1/settings2025.json",
    "token: nested1/config/settings2025.py", "token: sha256:" + "abcdef01".repeat(8),
    "token: data:application/octet-stream;base64,ZXhhbXBsZTEyMzQ1Njc4OTA=",
    "my key: short1", "token: ALLLETTERSNODIGITSATALL",
    `COMMIT_TOKEN="${sha1}",`, 'MY_TOKEN="${GITHUB_TOKEN_FROM_VAULT_2026:-UseA12Default}",',
    "token: `$GITHUB_TOKEN_FROM_VAULT_2026`", "MY_TOKEN=%GITHUB_TOKEN_FROM_VAULT_2026%"
  ];
  for (const prompt of quiet) assert.deepEqual(detectChatSecrets(prompt), [], prompt);
  const owned = `Groq API key: ${GROQ}`;
  assert.equal(needsEndpointKeyIntake(owned), true);
  assert.deepEqual(detectChatSecrets(owned), []);
});

test("sanitizePromptWithVaultReceipt leaves no token, handles repeats and bare tokens", () => {
  const receipt = "I just connected my GitHub account (aivrar) via Agent Rocko's secure vault.";
  const repeated = sanitizePromptWithVaultReceipt(`Review my repos with ${GH} and keep ${GH} handy`, [{token: GH}], receipt);
  assert.equal(repeated.includes(GH), false);
  assert.equal(repeated.split(VAULT_PLACEHOLDER).length - 1, 2);
  assert.ok(repeated.endsWith(receipt));
  assert.equal(sanitizePromptWithVaultReceipt(GH, [GH], receipt),
    "I just connected my GitHub account (aivrar) via Agent Rocko's secure vault. Please verify the connection.");
  const labeled = sanitizePromptWithVaultReceipt(`my github token: ${GH}`, [GH], receipt);
  assert.match(labeled, /^I just connected my GitHub account \(aivrar\).*Please verify the connection\.$/);
  // Overlapping tokens are replaced longest first; a receipt that repeats a token is scrubbed too.
  const inner = GH.slice(0, 20);
  const both = sanitizePromptWithVaultReceipt(`a ${GH} b ${inner} c`, [inner, GH], `saved ${GH}`);
  assert.equal(both.includes(inner), false);
  assert.equal(both.includes(GH), false);
});

test("safeVaultError never repeats the token", () => {
  const text = safeVaultError(new Error(`Provider refused ${CUSTOM} and ${GH}`), [CUSTOM]);
  assert.equal(text.includes(CUSTOM), false);
  assert.equal(text.includes(GH), false);
  assert.match(text, /Provider refused/);
});

// Minimal DOM for the panel.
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
  focus() { globalThis.__focused = this; }
  all() { return [this, ...this.children.flatMap(node => node.all())]; }
}
const fakeDocument = {createElement: tag => new Node(tag)};
const tick = () => new Promise(resolve => setImmediate(resolve));
const visibleText = node => node.hidden ? "" : node.text + node.children.map(visibleText).join("");

function harness(t, {connect = null, policy = null, fleet = null, status = null, agent = "rocko"} = {}) {
  const calls = [], offered = [], sent = [], notices = [], drafts = [], sendOptions = [];
  let fleetArrival;
  let sendAllowed = true;
  const composer = new Node("textarea");
  let draft = "";
  const applicationClient = {invoke: async (path, options) => {
    calls.push({path, options: structuredClone(options)});
    const {action} = options.body;
    if (path === "/connectors/actions" && action === "status") {
      if (status) return status();
      return {providers: [{provider: "github", title: "GitHub"}, {provider: "discord", title: "Discord"}, {provider: "telegram", title: "Telegram"}]};
    }
    if (path === "/connectors/actions" && action === "connect_token") {
      if (connect) return connect(options.body);
      return {id: "conn-1", provider: options.body.provider, account_label: "aivrar", status: "ready",
        policy: {allow_read: true, allow_write: false, allow_destructive: false, allowed_tools: [], agent_access: {}},
        policy_sha256: "a".repeat(64)};
    }
    if (path === "/connectors/actions" && action === "set_policy") {
      if (policy) return policy(options.body);
      return {id: options.body.connection_id, policy: options.body.policy};
    }
    if (path === "/models/fleet") {
      fleetArrival?.();
      if (fleet) return fleet(options.body);
      if (action === "endpoints.credential_save") {
        return {schema_version: 1, secret_included: false, credential: {credential_ref: options.body.provider + ":" + options.body.nickname}};
      }
      return {schema_version: 1, secret_included: false, prompt: options.body.prompt.replace("GROQ_API_KEY=" + GROQ, "Saved credential"),
        credentials: [{credential_ref: "groq:chat"}]};
    }
    throw new Error(`Unexpected ${path} ${action}`);
  }};
  const conversation = {send: async (prompt, afterIntake = []) => {
    offered.push(prompt);
    const prepared = await prepareEndpointKeyPrompt(applicationClient, prompt, undefined, afterIntake);
    sent.push(prepared);
  }};
  const vault = createChatTokenVault({
    applicationClient, documentRef: fakeDocument, getCurrentAgentId: () => typeof agent === "function" ? agent() : agent,
    canSend: () => sendAllowed, focusComposer: () => composer.focus(),
    getDraft: () => draft, setDraft: text => { draft = text; drafts.push(text); },
    onNotice: message => notices.push(message),
    onSendSanitized: (prompt, _recoveryDraft, afterIntake, options) => {
      sendOptions.push(options);
      draft = "";
      void conversation.send(prompt, afterIntake);
    }
  });
  // Mirrors the Chat submit handler in app.js: the vault check runs before conversationClient.send().
  function submit(prompt) {
    if (vault.intercept(prompt)) return false;
    void conversation.send(prompt);
    draft = "";
    return true;
  }
  t.after(() => vault.dispose());
  const nodes = () => vault.element.all();
  const field = name => nodes().find(node => node.dataset.vaultField === name);
  const button = label => nodes().find(node => node.tagName === "BUTTON" && node.textContent === label);
  const click = async label => {
    const node = button(label);
    assert.ok(node, `missing button ${label}`);
    assert.equal(node.disabled, false, `${label} disabled`);
    const results = node.dispatch("click");
    if (label === "Send anyway (not a secret)") await Promise.all(results);
    await tick();
    await tick();
  };
  const choose = value => { const select = field("target"); assert.ok(select.children.some(option => option.value === value), value); select.value = value; select.dispatch("change"); };
  return {vault, calls, offered, sent, notices, drafts, sendOptions, field, button, click, choose, submit, composer,
    setDraft: text => { draft = text; vault.draftChanged(); }, getDraft: () => draft,
    setCanSend: value => { sendAllowed = value; vault.render(); },
    nextFleet: () => new Promise(resolve => { fleetArrival = resolve; })};
}

const leaked = (h, token) => {
  const domText = h.vault.element.all().map(node => [node.text, node.value, node.placeholder ?? "", JSON.stringify(node.dataset), JSON.stringify(node.attributes)].join(" ")).join(" ");
  return domText.includes(token) || h.sent.some(text => text.includes(token)) || h.notices.some(text => text.includes(token));
};

test("a pasted GitHub PAT is intercepted before send, vaulted with read-only agent access and sent sanitized", async t => {
  const h = harness(t);
  const draft = `Please list my open pull requests. ${GH}`;
  h.setDraft(draft);
  assert.equal(h.submit(draft), false);
  assert.deepEqual(h.sent, [], "nothing may be sent before vaulting");
  assert.equal(h.vault.isOpen(), true);
  assert.match(visibleText(h.vault.element), /Possible GitHub token detected/);
  assert.match(visibleText(h.vault.element), /never saved in chat history or sent to the AI model/);
  assert.equal(h.field("target").value, "connector:github");
  assert.equal(h.field("token").type, "password");
  assert.equal(h.field("token").autocomplete, "off");
  assert.equal(h.field("token").spellcheck, false);
  assert.equal(h.field("token").value, "", "the detected token stays in memory, not in the DOM");
  assert.equal(h.field("allow-agent").checked, true);
  assert.ok(h.button("Send anyway (not a secret)"));
  await tick();
  await h.click("Vault & send");

  const connect = h.calls.find(call => call.options.body.action === "connect_token");
  assert.deepEqual(connect.options.body, {action: "connect_token", provider: "github", token: GH, account_label: ""});
  const grant = h.calls.find(call => call.options.body.action === "set_policy");
  assert.equal(grant.path, "/connectors/actions");
  assert.equal(grant.options.body.connection_id, "conn-1");
  assert.equal(grant.options.body.expected_policy_sha256, "a".repeat(64));
  assert.deepEqual(grant.options.body.policy.agent_access.principals, ["capsule/rocko"]);
  assert.equal(grant.options.body.policy.allow_write, false);
  assert.equal(grant.options.body.policy.allow_destructive, false);
  assert.equal(h.sent.length, 1);
  assert.equal(h.sent[0].includes(GH), false);
  assert.match(h.sent[0], /^Please list my open pull requests\. \[token vaulted securely\]/);
  assert.match(h.sent[0], /I just connected my GitHub account \(aivrar\) via Agent Rocko's secure vault\. You have read-only access to it\./);
  assert.equal(h.vault.isOpen(), false);
  assert.equal(leaked(h, GH), false);
});

test("a failed agent grant still reports the connected account and never widens a write-enabled account", async t => {
  const failing = harness(t, {policy: async () => { throw new Error("policy store busy"); }});
  failing.submit(GH);
  await failing.click("Vault & send");
  assert.equal(failing.sent.length, 1);
  assert.match(failing.sent[0], /^I just connected my GitHub account \(aivrar\).*Agent access is not enabled yet.*Please verify the connection\.$/);
  assert.match(failing.notices.at(-1), /GitHub account \(aivrar\) connected\. Agent access could not be enabled; enable it in Settings → Intelligence → Accounts\./);

  const writable = harness(t, {connect: async body => ({id: "conn-2", provider: body.provider, account_label: "work",
    policy: {allow_read: true, allow_write: true, allow_destructive: false, allowed_tools: [], agent_access: {}}})});
  writable.submit(`look ${GH}`);
  await writable.click("Vault & send");
  assert.equal(writable.calls.some(call => call.options.body.action === "set_policy"), false);
  assert.match(writable.sent[0], /Agent access was not changed because this account allows writes/);
});

test("Send anyway lets a false-positive draft through once without re-triggering", async t => {
  const h = harness(t);
  const draft = `myservice token: ${CUSTOM}`;
  assert.equal(h.submit(draft), false);
  assert.match(visibleText(h.vault.element), /Possible myservice token detected/);
  assert.equal(h.field("target").value, "", "unknown services ask the user to choose a target");
  assert.equal(h.button("Vault & send").disabled, true);
  await h.click("Send anyway (not a secret)");
  assert.deepEqual(h.sent, [draft]);
  assert.equal(h.calls.some(call => ["connect_token", "endpoints.chat_keys"].includes(call.options.body.action)), false);
  // The bypass was used once: the same draft is caught again next time.
  assert.equal(h.submit(draft), false);
  assert.equal(h.sent.length, 1);
});

test("Paste token vaults an arbitrary token to a connector or an AI key target and clears the input", async t => {
  const h = harness(t);
  const plain = "plainsecretvaluewithoutanyprefix";
  h.vault.openManual();
  assert.match(visibleText(h.vault.element), /Vault a token securely/);
  assert.match(visibleText(h.vault.element), /Stored directly in Agent Rocko's encrypted vault/);
  assert.ok(h.button("Vault & tell Rocko"));
  assert.ok(h.button("Vault only"));
  await tick();
  h.choose("connector:telegram");
  h.field("token").value = plain;
  h.field("account").value = "alerts-bot";
  await h.click("Vault only");
  assert.equal(h.field("token").value, "");
  const connect = h.calls.find(call => call.options.body.action === "connect_token");
  assert.deepEqual(connect.options.body, {action: "connect_token", provider: "telegram", token: plain, account_label: "alerts-bot"});
  assert.deepEqual(h.sent, []);
  assert.match(h.notices.at(-1), /Telegram account \(aivrar\) connected\./);
  assert.equal(leaked(h, plain), false);

  h.vault.openManual();
  h.choose("endpoint:openrouter");
  assert.equal(h.field("allow-agent").parent.hidden, true);
  h.field("token").value = OPENROUTER;
  await h.click("Vault & tell Rocko");
  const intake = h.calls.find(call => call.options.body.action === "endpoints.credential_save");
  assert.equal(intake.path, "/models/fleet");
  assert.equal(intake.options.readOnly, false);
  assert.deepEqual(intake.options.body, {action: "endpoints.credential_save", provider: "openrouter",
    nickname: "chat-vault", base_url: "https://openrouter.ai/api/v1", secret: OPENROUTER, expected_version: null});
  assert.equal(h.field("token").value, "");
  assert.equal(h.sent.length, 1);
  assert.equal(h.sent[0].includes(OPENROUTER), false);
  assert.match(h.sent[0], /saved my OpenRouter API key .*saved credential: openrouter:chat-vault/);

  h.vault.openManual();
  h.choose("endpoint:custom");
  assert.equal(h.field("base-url").parent.hidden, false);
  h.field("base-url").value = "https://api.example.com/v1";
  h.field("token").value = plain;
  const customSave = h.nextFleet();
  await h.click("Vault only");
  await customSave;
  const custom = h.calls.at(-1).options.body;
  assert.equal(custom.base_url, "https://api.example.com/v1");
  assert.equal(custom.provider, "api.example.com");
  assert.match(custom.nickname, /^chat-vault-[a-f0-9]{24}$/);
  assert.equal(custom.secret, plain);
});

test("manual vaulting with a draft sends the draft without the token", async t => {
  const h = harness(t);
  h.setDraft(`Check my bot with ${CUSTOM} now`);
  h.vault.openManual();
  assert.ok(h.button("Vault & send"));
  h.choose("connector:discord");
  h.field("token").value = CUSTOM;
  await h.click("Vault & send");
  assert.equal(h.sent.length, 1);
  assert.equal(h.sent[0].includes(CUSTOM), false);
  assert.match(h.sent[0], /^Check my bot with \[token vaulted securely\] now\n\nI just connected my Discord account/);
});

test("vault errors never show the token and keep the draft unsent", async t => {
  const h = harness(t, {connect: async body => { throw new Error(`Token validation failed for ${body.token}`); }});
  h.submit(`hello ${GH}`);
  await h.click("Vault & send");
  assert.deepEqual(h.sent, []);
  assert.equal(h.vault.isOpen(), true);
  const shown = visibleText(h.vault.element);
  assert.match(shown, /Could not save or verify that token with the provider/);
  assert.equal(leaked(h, GH), false);
  // The detected token is still held for a retry; a manual error is shown without echoing input either.
  const manual = harness(t, {fleet: async () => { throw new Error("bad"); }});
  manual.vault.openManual();
  manual.choose("endpoint:custom");
  manual.field("base-url").value = "http://insecure.example.com";
  manual.field("token").value = CUSTOM;
  await manual.click("Vault only");
  assert.match(visibleText(manual.vault.element), /HTTPS API base URL/);
  assert.equal(leaked(manual, CUSTOM), false);
  assert.equal(manual.field("token").value, "");
});

test("Cancel and dispose clear in-memory secrets and leave the draft for the user", async t => {
  const h = harness(t);
  const draft = `token ${GH}`;
  h.setDraft(draft);
  h.submit(draft);
  h.field("token").value = "something typed";
  await h.click("Cancel");
  assert.equal(h.vault.isOpen(), false);
  assert.equal(h.field("token").value, "");
  assert.equal(h.getDraft(), "token [token removed]");
  assert.equal(globalThis.__focused, h.composer);
  assert.deepEqual(h.sent, []);
  h.vault.openManual();
  h.field("token").value = CUSTOM;
  h.vault.dispose();
  assert.equal(h.field("token").value, "");
  assert.equal(h.vault.intercept(`token ${GH}`), false);
});

test("connector targets come from AR status with fallbacks when status is unavailable", async t => {
  const h = harness(t, {status: async () => ({providers: [{provider: "github", title: "GitHub"}, {provider: "newchat", title: "NewChat"}]})});
  h.vault.openManual();
  await tick(); await tick();
  const values = h.field("target").children.map(option => option.value);
  assert.ok(values.includes("connector:newchat"));
  for (const id of ["openrouter", "openai", "anthropic", "deepseek", "groq", "gemini", "huggingface",
    "xai", "mistral", "cohere", "cloudflare", "sambanova", "opencode", "nvidia", "custom"]) {
    assert.ok(values.includes("endpoint:" + id), id);
  }
  const offline = harness(t, {status: async () => { throw new Error("offline"); }});
  offline.vault.openManual();
  await tick(); await tick();
  const fallback = offline.field("target").children.map(option => option.value);
  for (const id of ["github", "discord", "telegram", "gmail", "microsoft_mail", "x"]) assert.ok(fallback.includes(`connector:${id}`), id);
  const status = offline.calls.find(call => call.options.body.action === "status");
  assert.equal(status.options.readOnly, true);
});

test("Enter inside the panel vaults instead of submitting the Chat form", async t => {
  const h = harness(t);
  h.submit(GH);
  let prevented = false;
  h.vault.element.dispatch("keydown", {key: "Enter", target: h.field("token"), preventDefault() { prevented = true; }});
  await tick(); await tick();
  assert.equal(prevented, true);
  assert.equal(h.sent.length, 1);
  assert.equal(h.sent[0].includes(GH), false);
});

test("a GitHub PAT is vaulted before legacy endpoint key intake or chat dispatch", async t => {
  const h = harness(t);
  const draft = "GROQ_API_KEY=" + GROQ + "\ngithub token: " + GH_PAT;
  assert.equal(h.submit(draft), false);
  assert.equal(h.field("target").value, "connector:github");
  assert.equal(h.getDraft().includes(GH_PAT), false);
  assert.equal(h.getDraft().includes(GROQ), false);
  assert.equal(h.offered.length, 0);
  assert.equal(h.calls.some(call => call.path === "/models/fleet"), false);
  await h.click("Vault & send");
  const operations = h.calls.filter(call => call.options.body.action !== "status");
  assert.deepEqual(operations.map(call => call.options.body.action), ["connect_token", "set_policy", "endpoints.chat_keys"]);
  assert.equal(operations[0].options.body.token, GH_PAT);
  const intake = operations[2].options.body.prompt;
  assert.match(intake, /^GROQ_API_KEY=/);
  assert.equal(intake.includes(GH_PAT), false);
  assert.equal(intake.includes("github token:"), false);
  assert.equal(h.offered[0].includes(GH_PAT), false);
  assert.equal(h.sent[0].includes(GROQ), false);
});

test("inline mixed prompts review both tokens instead of sending a combined value to legacy intake", async t => {
  const h = harness(t);
  h.submit("GROQ_API_KEY=" + GROQ + " github token: " + GH_PAT);
  assert.equal(h.field("target").value, "connector:github");
  await h.click("Vault & send");
  assert.equal(h.offered.length, 0);
  assert.equal(h.calls.some(call => call.path === "/models/fleet"), false);
  await h.click("Vault & send");
  assert.deepEqual(h.calls.filter(call => call.path === "/models/fleet").map(call => call.options.body.action),
    ["endpoints.credential_save"]);
  assert.equal(h.offered[0].includes(GH_PAT), false);
  assert.equal(h.offered[0].includes(GROQ), false);
});

test("connector syntax split across lines is removed in full before dispatch", async t => {
  const h = harness(t);
  h.submit("Endpoint: https://example.com/v1\nAPI key:\n" + GH);
  assert.equal(h.field("target").value, "connector:github");
  await h.click("Vault & send");
  assert.equal(h.calls.some(call => call.path === "/models/fleet"), false);
  assert.equal(h.sent.length, 1);
  assert.equal(needsEndpointKeyIntake(h.sent[0]), false);
  assert.equal(h.sent[0].includes(GH), false);
});

test("allowing one false positive still prompts for the third token after vaulting the first", async t => {
  const h = harness(t);
  h.submit(GH + "\nmyservice token: " + CUSTOM + "\n" + DISCORD);
  await h.click("Vault & send");
  assert.match(visibleText(h.vault.element), /Possible myservice token detected/);
  await h.click("Send anyway (not a secret)");
  assert.match(visibleText(h.vault.element), /Possible Discord token detected/);
  assert.deepEqual(h.offered, []);
  await h.click("Vault & send");
  assert.equal(h.sent.length, 1);
  assert.equal(h.sent[0].includes(CUSTOM), true);
  assert.equal(h.sent[0].includes(DISCORD), false);
  assert.equal(h.sent[0].includes(GH), false);
});

test("removing an approved false positive from the draft clears its approval", async t => {
  const h = harness(t);
  h.submit("myservice token: " + CUSTOM + "\n" + DISCORD);
  await h.click("Send anyway (not a secret)");
  const withoutApprovedMarker = h.getDraft().split("\n").at(-1);
  h.setDraft(withoutApprovedMarker);
  h.setDraft("myservice token: " + CUSTOM + "\n" + withoutApprovedMarker);
  await h.click("Vault & send");
  assert.match(visibleText(h.vault.element), /Possible myservice token detected/);
  assert.deepEqual(h.sent, []);
});

test("a false positive explicitly allowed in a mixed prompt bypasses legacy intake only", async t => {
  const h = harness(t);
  h.submit("GROQ_API_KEY=" + GROQ + "\nexample JWT: " + JWT);
  await h.click("Send anyway (not a secret)");
  const intake = h.calls.find(call => call.path === "/models/fleet");
  assert.equal(intake.options.body.prompt.includes(JWT), false);
  assert.equal(h.sent[0].includes(JWT), true);
  assert.equal(h.sent[0].includes(GROQ), false);
});

test("structured credential save preserves quotes, backticks and interior spaces and rejects multiline paste", async t => {
  const h = harness(t);
  h.vault.openManual();
  h.choose("endpoint:cloudflare");
  h.field("cloudflare-account").value = "0123456789abcdef".repeat(2);
  const input = h.field("token");
  let prevented = false;
  input.dispatch("paste", {clipboardData: {getData: () => "abc\r\ndef"}, preventDefault: () => { prevented = true; }});
  assert.equal(prevented, true);
  assert.match(visibleText(h.vault.element), /single-line token/);
  assert.equal(h.calls.some(call => call.path === "/models/fleet"), false);
  const exact = "abc" + String.fromCharCode(96) + "\"' with a space";
  input.value = " \t" + exact + "\t ";
  const save = h.nextFleet();
  await h.click("Vault only");
  await save;
  const body = h.calls.find(call => call.path === "/models/fleet").options.body;
  assert.equal(body.secret, exact);
  assert.equal(body.provider, "cloudflare");
  assert.equal(body.base_url, "https://api.cloudflare.com/client/v4/accounts/" + "0123456789abcdef".repeat(2) + "/ai/v1");
});

test("suspending and reopening a slow connector save never applies a stale grant", async t => {
  let finish;
  const h = harness(t, {connect: () => new Promise(resolve => { finish = resolve; })});
  h.submit(GH);
  h.field("allow-agent").checked = false;
  await h.click("Vault & send");
  h.vault.close();
  h.vault.openManual();
  assert.equal(h.field("allow-agent").checked, true);
  finish({id: "slow", policy: {allow_read: true, agent_access: {}}});
  await tick();
  assert.equal(h.calls.some(call => call.options.body.action === "set_policy"), false);
  assert.deepEqual(h.offered, []);
});

test("grant choice and agent identity come from the same submission", async t => {
  let finish;
  let agent = "first";
  const h = harness(t, {agent: () => agent, connect: () => new Promise(resolve => { finish = resolve; })});
  h.submit(GH);
  await h.click("Vault & send");
  agent = "second";
  h.field("allow-agent").checked = false;
  finish({id: "slow", policy: {allow_read: true, agent_access: {}}});
  await tick();
  const grant = h.calls.find(call => call.options.body.action === "set_policy");
  assert.deepEqual(grant.options.body.policy.agent_access.principals, ["capsule/first"]);
});

test("provider errors never expose token fragments near the display cutoff", async t => {
  const raw = "x".repeat(394) + CUSTOM + "y".repeat(80);
  const direct = safeVaultError(new Error(raw), [CUSTOM]);
  assert.equal(direct.length, 400);
  assert.equal(direct.includes(CUSTOM.slice(0, 6)), false);
  const h = harness(t, {fleet: async () => { throw new Error(raw); }});
  h.vault.openManual();
  h.choose("endpoint:openai");
  h.field("token").value = CUSTOM;
  await h.click("Vault only");
  const shown = visibleText(h.vault.element);
  assert.match(shown, /Could not save or verify that token with the provider/);
  assert.equal(shown.includes(CUSTOM.slice(0, 6)), false);
  assert.equal(shown.includes(CUSTOM.slice(6)), false);
});

test("provider and account labels are redacted before they reach the DOM, notice or receipt", async t => {
  const h = harness(t, {
    status: async () => ({providers: [{provider: "github", title: "GitHub " + CUSTOM}]}),
    connect: async () => ({id: "id", account_label: "Account " + CUSTOM, policy: {allow_read: true}})
  });
  h.submit("github token: " + CUSTOM);
  await tick();
  assert.equal(leaked(h, CUSTOM), false);
  await h.click("Vault & send");
  assert.equal(leaked(h, CUSTOM), false);
});

test("cancel and dispose after partial vaulting preserve composer edits and drop all raw tokens", async t => {
  for (const dispose of [false, true]) {
    const h = harness(t);
    h.submit('Review this with github token: "' + GH + '" and then ' + DISCORD);
    await h.click("Vault & send");
    h.setDraft(h.getDraft().replace("Review this", "Summarize this") + " tomorrow");
    if (dispose) h.vault.dispose();
    else await h.click("Cancel");
    const draft = h.getDraft();
    assert.match(draft, /^Summarize this with \[token vaulted securely\] and then \[token removed\] tomorrow/);
    assert.match(draft, /I just connected my GitHub account/);
    assert.equal(draft.includes(GH) || draft.includes(DISCORD), false);
    assert.equal(needsEndpointKeyIntake(draft), false);
    assert.deepEqual(detectChatSecrets(draft), []);
    assert.deepEqual(h.sent, []);
  }
});

test("labeled API credentials lose their complete assignment after structured vaulting", async t => {
  const bare = "OPENAI_API_KEY=" + OPENAI;
  const h = harness(t);
  h.submit("Configure " + bare + " for this app");
  await h.click("Vault & send");
  assert.equal(h.sent.length, 1);
  assert.match(h.sent[0], /^Configure \[token vaulted securely\] for this app/);
  assert.equal(needsEndpointKeyIntake(h.sent[0]), false);
  assert.deepEqual(detectChatSecrets(h.sent[0]), []);
});

test("a labeled endpoint key with internal quotes is saved verbatim", async t => {
  const key = CUSTOM + String.fromCharCode(96) + "\"'extended";
  const h = harness(t);
  h.submit("OpenRouter API key: " + key);
  await h.click("Vault & send");
  const save = h.calls.find(call => call.path === "/models/fleet").options.body;
  assert.equal(save.action, "endpoints.credential_save");
  assert.equal(save.secret, key);
  assert.equal(h.sent[0].includes("extended"), false);
});

test("read grants accurately report disabled, expired, time-limited and scoped access", async t => {
  const cases = [
    [false, {}, /Reads are disabled/],
    [true, {expires_at: 1}, /access has expired/],
    [true, {expires_at: Math.floor(Date.now() / 1000) + 3600}, /access is time-limited/],
    [true, {task_ids: ["task1"]}, /access is restricted/],
    [true, {github_repositories: ["owner/repo"]}, /access is restricted/]
  ];
  for (const [allowRead, agentAccess, description] of cases) {
    const h = harness(t, {connect: async () => ({id: "id", policy: {allow_read: allowRead, agent_access: agentAccess}})});
    h.submit(GH);
    await h.click("Vault & send");
    assert.match(h.sent[0], description);
    assert.doesNotMatch(h.sent[0], /You have read-only access to it/);
  }
});

test("manual vaulting remains usable when chat cannot send and returns focus", async t => {
  const h = harness(t);
  h.setDraft("Keep my draft");
  h.setCanSend(false);
  h.vault.openManual();
  h.choose("connector:github");
  h.field("token").value = GH;
  assert.equal(h.button("Vault & send").disabled, true);
  await h.click("Vault only");
  assert.equal(h.getDraft(), "Keep my draft");
  assert.equal(globalThis.__focused, h.composer);
  assert.deepEqual(h.offered, []);
});

test("48,000 characters of trailing punctuation are scanned in under 50 ms", () => {
  const input = "token: " + CUSTOM + ".".repeat(48000);
  const start = performance.now();
  const found = detectChatSecrets(input);
  const elapsed = performance.now() - start;
  assert.equal(found[0].token, CUSTOM);
  assert.ok(elapsed < 50, "took " + elapsed.toFixed(2) + " ms");
});

const NL = String.fromCharCode(10);

test("a comma-separated assignment reviews both provider tokens separately", async t => {
  const prompt = `GITHUB_TOKEN=${GH},${ANTHROPIC}`;
  for (const draft of [prompt, `GITHUB_TOKEN="${GH}","${ANTHROPIC}"`, `GITHUB_TOKEN="${GH},${ANTHROPIC}"`]) {
    assert.deepEqual(detectChatSecrets(draft).map(row => row.token), [GH, ANTHROPIC]);
  }
  const h = harness(t);
  assert.equal(h.submit(prompt), false);
  assert.equal(h.field("target").value, "connector:github");
  await h.click("Send anyway (not a secret)");
  assert.deepEqual(h.offered, []);
  assert.equal(h.field("target").value, "endpoint:anthropic");
  await h.click("Vault & send");
  assert.equal(h.calls.find(call => call.options.body.action === "endpoints.credential_save").options.body.secret, ANTHROPIC);
  assert.equal(h.sent[0].includes(ANTHROPIC), false);
  assert.match(h.sent[0], new RegExp(GH));
  assert.deepEqual(h.sendOptions, [{reviewedSecretSha256: [digest(GH)]}]);
});

test("a duplicate value receives a separate review for each occurrence", async t => {
  const h = harness(t);
  const prompt = `myservice token: ${CUSTOM}\nmyservice token: ${CUSTOM}`;
  h.submit(prompt);
  await h.click("Send anyway (not a secret)");
  assert.deepEqual(h.offered, []);
  await h.click("Send anyway (not a secret)");
  assert.equal(h.sent[0], prompt);
  assert.deepEqual(h.sendOptions, [{reviewedSecretSha256: [digest(CUSTOM), digest(CUSTOM)]}]);
});

test("only an explicit Send anyway includes a reviewed digest in the request", async t => {
  const vaulted = harness(t);
  vaulted.submit(`Please list my open pull requests. ${GH}`);
  await vaulted.click("Vault & send");
  assert.deepEqual(vaulted.sendOptions, [{reviewedSecretSha256: []}]);

  const anyway = harness(t);
  anyway.submit(`myservice token: ${CUSTOM}`);
  await anyway.click("Send anyway (not a secret)");
  assert.deepEqual(anyway.sendOptions, [{reviewedSecretSha256: [digest(CUSTOM)]}]);

  // A mixed prompt carries the digest of the reviewed value that remains.
  const mixed = harness(t);
  mixed.submit([GH, "myservice token: " + CUSTOM, DISCORD].join(NL));
  await mixed.click("Vault & send");
  await mixed.click("Send anyway (not a secret)");
  await mixed.click("Vault & send");
  assert.deepEqual(mixed.sendOptions, [{reviewedSecretSha256: [digest(CUSTOM)]}]);

  // Explicit API key intake is vaulted by endpoints.chat_keys first; the prompt Chat receives holds no key.
  const intake = harness(t);
  intake.submit(["GROQ_API_KEY=" + GROQ, "example JWT: " + JWT].join(NL));
  await intake.click("Send anyway (not a secret)");
  await tick();
  assert.deepEqual(intake.sendOptions, [{reviewedSecretSha256: [digest(JWT)]}]);
  assert.equal(intake.sent[0].includes(GROQ), false);
});

test("an approval removed from the draft no longer marks the send as allowed", async t => {
  const h = harness(t);
  h.submit(["myservice token: " + CUSTOM, DISCORD].join(NL));
  await h.click("Send anyway (not a secret)");
  // The person deletes the allowed value, then vaults the remaining token.
  h.setDraft(h.getDraft().split(NL).at(-1));
  await h.click("Vault & send");
  assert.deepEqual(h.sendOptions, [{reviewedSecretSha256: []}]);
  assert.equal(h.sent[0].includes(CUSTOM), false);
});

test("unlabeled AWS access key IDs open vault review and teardown still surfaces committed save notices", async t => {
  const aws = join("AK", "IA", "0123456789ABCDEF");
  const detected = detectChatSecrets(`Use ${aws} for deploy`);
  assert.equal(detected.length, 1);
  assert.equal(detected[0].token, aws);
  assert.equal(detected[0].label, "AWS access key");

  let finish;
  const h = harness(t, {
    fleet: () => new Promise(resolve => { finish = resolve; })
  });
  h.vault.openManual();
  h.choose("endpoint:openai");
  h.field("token").value = OPENAI;
  await h.click("Vault only");
  h.vault.dispose();
  finish({schema_version: 1, secret_included: false, credential: {credential_ref: "openai:chat-vault"}});
  await tick();
  assert.ok(h.notices.some(msg => /OpenAI API key saved\./.test(msg)));
  assert.equal(leaked(h, OPENAI), false);
});
