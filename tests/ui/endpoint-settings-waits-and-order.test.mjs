// Source332a and Source333a (second review S7): the Saved connections page renders the new harness controls, saves
// what a person picks, and shows them again when reopened. 332a: "Pass over a login near its limit", the route waits
// as numbers, and a route's held and account notes. 333a: "Backup order" with "My own backup order".
import assert from "node:assert/strict";
import test from "node:test";
import { createEndpointSettingsRenderer } from "../../src/agent_rocko/ui/endpoint-settings.js";

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {}; this.dataset = {}; this.listeners = {}; this.value = ""; this._text = ""; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { for (const child of children) { if (child.parentNode) child.parentNode.children = child.parentNode.children.filter(n => n !== child); child.parentNode = this; this.children.push(child); } }
  replaceChildren(...children) { this.children = []; this._text = ""; this.append(...children); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  dispatch(name) { for (const callback of this.listeners[name] || []) callback({ target: this }); }
  click() { if (!this.disabled) this.dispatch("click"); }
  querySelectorAll(tag) { return all(this).filter(node => node.tagName === tag.toUpperCase()); }
}
const all = root => root.children.flatMap(child => [child, ...all(child)]);
const settle = async () => { await new Promise(resolve => setTimeout(resolve, 0)); await new Promise(resolve => setTimeout(resolve, 0)); };

function initial(settings = {}) {
  return { schema_version: 1, available: true, saved: { schema_version: 1, revision: 0, routes: [], routes_sha256: "a".repeat(64) },
    source: "saved", loaded_revision: 0, restart_required: false, load_error: null, limits: { routes: 32, context_tokens: [512, 2097152], capacity: [1, 64], timeout_seconds: [0.1, 3600] }, provider_limits: { openrouter: 2 }, running_provider_limits: { openrouter: 2 }, credentials: [],
    harness: { saved: { revision: 0, settings: { schema_version: 1, provider_limits: {}, cli: {}, background_slots: null, ...settings }, sha256: "b".repeat(64) }, loaded: null, overridden: [], restart_required: false, error: null,
      primary: { configured_route_ref: null, loaded_route_ref: null, configured_cli_transport: null, loaded_transport: null } } };
}

function page(value = initial()) {
  const panel = new Element("main");
  let identity = 0;
  const server = body => {
    if (body.action === "endpoints.status") return structuredClone(value);
    if (body.action === "load_presets") return { schema_version: 1, presets: [] };
    if (body.action === "endpoints.harness_save") {
      assert.equal(body.expected_revision, value.harness.saved.revision, "harness revision");
      value.harness.saved = { ...value.harness.saved, revision: value.harness.saved.revision + 1, settings: structuredClone(body.settings) };
      value.harness.restart_required = true;
      return { schema_version: 1, saved: structuredClone(value.harness.saved) };
    }
    assert.fail(`unexpected effect ${body.action}`);
  };
  const mount = createEndpointSettingsRenderer({ panel: () => panel, documentRef: { createElement: tag => new Element(tag) },
    makeIdentity: prefix => `${prefix}-${++identity}`,
    applicationClient: { invoke: async (path, options) => {
      if (path === "/resources?action=hardware") return null;
      assert.equal(path, "/models/fleet");
      return server(structuredClone(options.body));
    } } })();
  const field = label => { const node = all(panel).find(node => node.attributes["aria-label"] === label); assert.ok(node, label); return node; };
  const button = text => { const node = all(panel).find(node => node.tagName === "BUTTON" && node.textContent === text); assert.ok(node, text); return node; };
  const set = (label, val) => { const node = field(label); node.value = val; node.dispatch(node.tagName === "SELECT" ? "change" : "input"); };
  const save = async () => { button("Save harness settings").click(); await settle(); return value.harness.saved.settings; };
  const options = label => field(label).children.map(child => child.value);
  return { panel, value, mount, field, set, save, options };
}

test("account tool startup shows a launch override even when the saved choice is on", async () => {
  const status = initial({ cli_prewarm: true });
  status.harness.account_tool_startup = { cli_prewarm: false, cli_prewarm_set_at_launch: true };
  const t = page(status);
  await settle();
  const warm = t.field("Warm account tools after startup");
  assert.equal(warm.value, "off");
  assert.equal(warm.children[0].textContent, "Off (set at launch)");
  assert.equal(warm.disabled, true);
  t.mount.dispose();
});

test("account tool startup controls show defaults and save the owner's choices", async () => {
  const t = page(); await settle();
  const wait = "Account tool discovery wait (seconds)", warm = "Warm account tools after startup";
  assert.equal(t.field(wait).placeholder, "20");
  assert.equal(t.field(warm).value, "on");
  t.set(wait, "45"); t.set(warm, "off");
  const saved = await t.save();
  assert.equal(saved.cli_tool_discovery_seconds, 45);
  assert.equal(saved.cli_prewarm, false);
  t.mount.dispose();
  const again = page(t.value); await settle();
  assert.equal(again.field(wait).value, "45");
  assert.equal(again.field(warm).value, "off");
  again.mount.dispose();
});

test("B1: a login near its limit goes last by default; each choice saves and blank clears it", async () => {
  const label = "When a login is near its limit";
  const t = page(); await settle();
  assert.equal(t.field(label).value, "");
  assert.deepEqual(t.field(label).children.map(node => node.value), ["", "saved_last", "ar_decides", "ignore"]);
  t.set(label, "saved_last");
  assert.equal((await t.save()).cli_avoid_near_limit, "saved_last");
  t.mount.dispose();
  const again = page(t.value); await settle();
  assert.equal(again.field(label).value, "saved_last");
  again.set(label, "ignore");
  assert.equal((await again.save()).cli_avoid_near_limit, "ignore");
  again.mount.dispose();
  const third = page(t.value); await settle();
  assert.equal(third.field(label).value, "ignore");
  third.set(label, "ar_decides");
  assert.equal((await third.save()).cli_avoid_near_limit, "ar_decides");
  third.mount.dispose();
  const last = page(t.value); await settle();
  assert.equal(last.field(label).value, "ar_decides");
  last.set(label, "");
  assert.equal(Object.hasOwn(await last.save(), "cli_avoid_near_limit"), false);
  last.mount.dispose();
});

test("B1: an older saved on/off keeps its meaning in the near-limit choice", async () => {
  const label = "When a login is near its limit";
  const off = page(initial({ cli_avoid_near_limit: false })); await settle();
  assert.equal(off.field(label).value, "ignore");
  off.mount.dispose();
  const on = page(initial({ cli_avoid_near_limit: true })); await settle();
  assert.equal(on.field(label).value, "");
  on.mount.dispose();
});

test("332a: the route waits are numbers with their ranges; blank keeps the default", async () => {
  const t = page(); await settle();
  const rows = [["Balance read again after (seconds)", "balance_recheck_seconds", "60", "86400", "600"],
    ["First wait after a rate limit (seconds)", "rate_wait_first_seconds", "1", "3600", "30"],
    ["Longest wait after rate limits (seconds)", "rate_wait_cap_seconds", "30", "86400", "3600"],
    ["First wait for a login that ran out (seconds)", "out_wait_first_seconds", "60", "86400", "3600"],
    ["Longest wait for a login that ran out (seconds)", "out_wait_cap_seconds", "600", "604800", "86400"],
    ["Longest provider reset used (days)", "reset_cap_days", "1", "31", "7"]];
  for (const [label, , low, high, blank] of rows) {
    const input = t.field(label);
    assert.deepEqual([input.type, input.min, input.max, input.placeholder, input.value], ["number", low, high, blank, ""], label);
  }
  t.set("Balance read again after (seconds)", "900");
  t.set("First wait after a rate limit (seconds)", "45");
  let saved = await t.save();
  assert.equal(saved.balance_recheck_seconds, 900);
  assert.equal(saved.rate_wait_first_seconds, 45);
  assert.equal(Object.hasOwn(saved, "reset_cap_days"), false, "untouched stays unset");
  t.mount.dispose();
  const again = page(t.value); await settle();
  assert.equal(again.field("Balance read again after (seconds)").value, "900");
  again.set("Balance read again after (seconds)", "");
  saved = await again.save();
  assert.equal(Object.hasOwn(saved, "balance_recheck_seconds"), false);
  assert.equal(saved.rate_wait_first_seconds, 45);
  again.mount.dispose();
});

test("332a: a saved connection shows its login's hold and its account note", async () => {
  const value = initial();
  value.saved.routes = [{ route_ref: "endpoint:deepseek", provider_id: "deepseek", endpoint: "https://api.deepseek.com/v1", model: "deepseek-chat",
    privacy: "remote_allowed", context_tokens: 65536, capacity: 1, credential_ref: null, timeout_seconds: 120 }];
  value.provider_limits = { deepseek: 2 };
  value.running_routes = [{ route_ref: "endpoint:deepseek", held_note: "out (balance at zero) until 14:05",
    account_note: "balance 0.00 USD, read at 13:55" }];
  const t = page(value); await settle();
  t.set("Saved connection", "endpoint:deepseek"); await settle();
  assert.match(t.panel.textContent, /This login is out \(balance at zero\) until 14:05\./);
  assert.match(t.panel.textContent, /Account: balance 0\.00 USD, read at 13:55\./);
  t.mount.dispose();
});

test("333a: the backup order is As today until chosen, and a preset is saved by its name", async () => {
  const t = page(); await settle();
  assert.equal(t.field("Backup order").value, "");
  assert.deepEqual(t.options("Backup order"), ["", "strongest_first", "free_first", "no_spending", "custom"]);
  assert.equal(t.field("My own backup order").value, "");
  assert.match(t.panel.textContent, /A paid entry is your consent to paid backups/);
  t.set("Backup order", "strongest_first");
  assert.equal((await t.save()).backup_order, "strongest_first");
  t.set("Backup order", "");
  assert.equal(Object.hasOwn(await t.save(), "backup_order"), false, "As today is no saved order");
  t.mount.dispose();
});

test("333a: my own order starts from a safe order, is saved as typed, and shows again when reopened", async () => {
  const t = page(); await settle();
  t.set("Backup order", "custom");
  assert.equal(t.field("My own backup order").value, "cli, free, local", "the starting order is shown in the box");
  t.set("My own backup order", "  cli, wait_cli:5, endpoint:deepseek, free  ");
  assert.equal((await t.save()).backup_order, "cli, wait_cli:5, endpoint:deepseek, free");
  t.mount.dispose();
  const again = page(t.value); await settle();
  assert.equal(again.field("Backup order").value, "custom");
  assert.equal(again.field("My own backup order").value, "cli, wait_cli:5, endpoint:deepseek, free");
  again.set("Backup order", "no_spending");
  assert.equal(again.field("My own backup order").value, "", "a preset clears the box");
  assert.equal((await again.save()).backup_order, "no_spending");
  again.mount.dispose();
});

test("333a: paid reviewer backups say they apply only under As today", async () => {
  const t = page(); await settle();
  assert.match(t.panel.textContent, /Paid routes may back up reviewers/);
  assert.match(t.panel.textContent, /Only with the backup order As today/);
  t.mount.dispose();
});

test("issue #25: failed remove keeps Check remove enabled and disables Save connection", async () => {
  const value = initial();
  value.saved.routes = [{ route_ref: "endpoint:deepseek", provider_id: "deepseek", endpoint: "https://api.deepseek.com/v1", model: "deepseek-chat",
    privacy: "remote_allowed", context_tokens: 65536, capacity: 1, credential_ref: null, timeout_seconds: 120 }];
  value.provider_limits = { deepseek: 2 };
  const panel = new Element("main");
  let identity = 0;
  let removeAttempts = 0;
  const actions = [];
  const mount = createEndpointSettingsRenderer({
    panel: () => panel,
    documentRef: { createElement: tag => new Element(tag) },
    makeIdentity: prefix => `${prefix}-${++identity}`,
    applicationClient: { invoke: async (path, options) => {
      if (path === "/resources?action=hardware") return null;
      const body = structuredClone(options.body);
      actions.push(body.action);
      if (body.action === "endpoints.status") return structuredClone(value);
      if (body.action === "load_presets") return { schema_version: 1, presets: [] };
      if (body.action === "endpoints.remove") {
        removeAttempts++;
        if (removeAttempts === 1) throw new Error("Network drop");
        value.saved.revision += 1;
        value.saved.routes = [];
        return { schema_version: 1, saved: structuredClone(value.saved), source: "saved", apply_mode: "restart" };
      }
      assert.fail(`unexpected effect ${body.action}`);
    } }
  })();
  await settle();
  const findBtn = text => all(panel).find(node => node.tagName === "BUTTON" && node.textContent === text);
  const picker = all(panel).find(node => node.attributes["aria-label"] === "Saved connection");
  picker.value = "endpoint:deepseek";
  picker.dispatch("change");
  await settle();
  const removeBtn = findBtn("Remove saved connection");
  const saveBtn = findBtn("Save connection");
  assert.ok(removeBtn && !removeBtn.disabled);
  removeBtn.click();
  await settle();
  // After ambiguous network failure on remove: Save must be disabled & NOT relabeled "Check save", Remove must be "Check remove".
  assert.equal(saveBtn.disabled, true);
  assert.equal(saveBtn.textContent, "Save connection");
  assert.equal(removeBtn.disabled, false);
  assert.equal(removeBtn.textContent, "Check remove");
  assert.match(panel.textContent, /Remove outcome needs checking\. Check remove repeats the same request safely\./);
  // Clicking Check remove safely replays the exact remove request and completes.
  removeBtn.click();
  await settle();
  assert.equal(removeAttempts, 2);
  assert.equal(removeBtn.textContent, "Remove saved connection");
  assert.deepEqual(actions.filter(a => a === "endpoints.update"), []);
  mount.dispose();
});
