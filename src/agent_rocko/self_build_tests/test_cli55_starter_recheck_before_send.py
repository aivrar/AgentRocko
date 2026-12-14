"""CLI55 / BS1: a first-chat starter re-reads the chat before it sends.

A tab left open on an empty chat kept its starter buttons after another tab sent the first
message, and a click there sent an unwanted second message. ``mountConversationHandle`` in
``ui/app.js`` now re-reads the chat with ``conversationClient.refresh(handle)`` and sends a
starter only while the refreshed snapshot still reports ``firstChatAvailable`` and
``sendAllowed``. These checks mount the real ``mountConversationHandle`` (with the real
``element`` helper, ``ConversationClient``, activity watch and ``chat-starters.js`` row) in a
small fake DOM through ``vm.runInNewContext`` and click its real starter buttons and composer.
"""

import json
import subprocess
import unittest
from pathlib import Path

from agent_rocko.javascript_runtime import javascript_test_command

UI_DIR = Path(__file__).resolve().parent.parent / "ui"
APP_JS = UI_DIR / "app.js"
SUBSCRIBE = "const unsubscribe = conversationClient.subscribe(handle, renderState);"


def _source():
    return APP_JS.read_text(encoding="utf-8").replace("\r\n", "\n")


def _run_node(script):
    result = subprocess.run(
        javascript_test_command() + ["--input-type=module"],
        input=script,
        text=True,
        capture_output=True,
        timeout=90,
    )
    if result.returncode != 0:
        raise AssertionError((result.stdout + result.stderr)[-6000:])
    return result


def test_app_js_syntax():
    result = subprocess.run(
        javascript_test_command() + ["--check", str(APP_JS)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, (result.stdout + result.stderr)[-3000:]


def test_starter_attempt_ends_on_cleanup_suspend_and_resume():
    source = _source()
    mount = source.find("function mountConversationHandle(")
    assert mount > 0
    unsub = source.find(SUBSCRIBE, mount)
    assert unsub > mount, "Chat subscribe() is missing from mountConversationHandle"
    mount_end = source.find("\n// Source320a:", unsub)
    assert mount_end > unsub, "mountConversationHandle end marker is missing"
    before = source[mount:unsub]
    after = source[unsub:mount_end]
    for declaration in ("let suspended = false;", "let disposed = false;"):
        assert declaration in before, f"{declaration} must be declared before subscribe"
        assert declaration not in after, f"{declaration} must not be declared after subscribe"
    for marker in ("const cleanup = () => {", "cleanup.suspend = () => {", "cleanup.resume = () => {"):
        start = source.find(marker, mount)
        assert start > 0, marker
        body = source[start:source.find("};", start)]
        assert "invalidateStarterAttempt();" in body, f"{marker} must end a pending starter"
    assert "{ canSend: canSend && !starterPending, available: latest.firstChatAvailable }" in source
    submit = 'composer.addEventListener("submit", (event) => {\n    event.preventDefault();\n    sendPrompt(input.value.trim());\n  });'
    assert submit in source, "typed submit stays a direct synchronous send"


def test_starter_recheck_behavior():
    script = r'''
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { runInNewContext } from 'node:vm';

const UI_DIR = UI_DIR_JSON;
const app = readFileSync(`${UI_DIR}/app.js`, 'utf8').replace(/\r\n/g, '\n');
const mountStart = app.indexOf('function mountConversationHandle(');
const mountEnd = app.indexOf('\n// Source320a:', mountStart);
assert.ok(mountStart > 0 && mountEnd > mountStart, 'mountConversationHandle is missing from app.js');
const mountSource = app.slice(mountStart, mountEnd);
const elementStart = app.indexOf('function element(tagName, className, text) {');
const elementEnd = app.indexOf('\n}\n', elementStart) + 3;
assert.ok(elementStart > 0 && elementEnd > elementStart, 'element() is missing from app.js');
const elementSource = app.slice(elementStart, elementEnd);

const clientModule = await import(pathToFileURL(`${UI_DIR}/conversation-client.js`).href);
const startersModule = await import(pathToFileURL(`${UI_DIR}/chat-starters.js`).href);
const savedActivity = await import(pathToFileURL(`${UI_DIR}/saved-chat-activity.js`).href);
const { createChatTokenVault } = await import(pathToFileURL(`${UI_DIR}/chat-token-vault.js`).href);
const { UI_OUTDATED_SEND_ERROR } = await import(pathToFileURL(`${UI_DIR}/application-client.js`).href);
const connectorAccounts = await import(pathToFileURL(`${UI_DIR}/connector-accounts.js`).href);
const { ConversationClient, CONVERSATION_CLIENT_LIMITS } = clientModule;

const STARTERS = ['Hello there', 'What can you do?'];
const CAPSULE = Object.freeze({
  capsuleId: 'rocko', sessionId: 'session-rocko', capsuleKind: 'master_orchestrator',
  status: 'active', revision: 1, name: 'Rocko', projectIds: Object.freeze([])
});

class FakeNode {
  constructor(tagName, ownerDocument) {
    this.tagName = String(tagName).toUpperCase();
    this.ownerDocument = ownerDocument;
    this.children = [];
    this.parentNode = null;
    this.attributes = new Map();
    this.listeners = new Map();
    this.dataset = {};
    this.style = { setProperty() {}, removeProperty() {} };
    this.hidden = false;
    this.disabled = false;
    this.textContent = '';
    this.value = '';
    this.checked = false;
    this.className = '';
    this.id = '';
    this.title = '';
    this.type = '';
    this.open = false;
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.clientHeight = 0;
    this.selectionStart = 0;
    this.selectionEnd = 0;
    const classes = new Set();
    this.classList = {
      add: (...names) => names.forEach((name) => classes.add(name)),
      remove: (...names) => names.forEach((name) => classes.delete(name)),
      toggle: (name, force) => {
        const on = force === undefined ? !classes.has(name) : Boolean(force);
        if (on) classes.add(name); else classes.delete(name);
        return on;
      },
      contains: (name) => classes.has(name),
    };
  }
  get childNodes() { return this.children; }
  get firstChild() { return this.children[0] ?? null; }
  get lastChild() { return this.children.at(-1) ?? null; }
  get isConnected() { return true; }
  append(...nodes) {
    for (const node of nodes) {
      if (node === null || node === undefined) continue;
      const child = typeof node === 'object' ? node : this.ownerDocument.createTextNode(String(node));
      if (child.parentNode) child.parentNode.children = child.parentNode.children.filter((n) => n !== child);
      child.parentNode = this;
      this.children.push(child);
    }
  }
  prepend(...nodes) {
    const rest = this.children;
    this.children = [];
    this.append(...nodes);
    this.children.push(...rest);
  }
  appendChild(node) { this.append(node); return node; }
  insertBefore(node) { this.append(node); return node; }
  replaceChildren(...nodes) {
    for (const child of this.children) child.parentNode = null;
    this.children = [];
    this.append(...nodes);
  }
  remove() {
    if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((n) => n !== this);
    this.parentNode = null;
  }
  replaceWith(...nodes) { this.remove(); }
  before() {}
  after() {}
  contains(node) {
    for (let current = node; current; current = current.parentNode) if (current === this) return true;
    return false;
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  hasAttribute(name) { return this.attributes.has(name); }
  removeAttribute(name) { this.attributes.delete(name); }
  toggleAttribute(name, force) {
    const on = force === undefined ? !this.attributes.has(name) : Boolean(force);
    if (on) this.attributes.set(name, ''); else this.attributes.delete(name);
    return on;
  }
  addEventListener(type, listener) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(listener);
  }
  removeEventListener(type, listener) {
    this.listeners.set(type, (this.listeners.get(type) || []).filter((fn) => fn !== listener));
  }
  dispatchEvent(event) {
    const ev = { target: this, currentTarget: this, preventDefault() {}, stopPropagation() {}, ...event };
    for (const listener of [...(this.listeners.get(ev.type) || [])]) listener(ev);
    return true;
  }
  click() { if (!this.disabled) this.dispatchEvent({ type: 'click' }); }
  requestSubmit() { this.dispatchEvent({ type: 'submit' }); }
  focus() { this.ownerDocument.activeElement = this; }
  blur() { if (this.ownerDocument.activeElement === this) this.ownerDocument.activeElement = this.ownerDocument.body; }
  select() {}
  setSelectionRange() {}
  checkValidity() { return true; }
  reportValidity() { return true; }
  setCustomValidity() {}
  querySelector() { return null; }
  querySelectorAll() { return []; }
  matches() { return false; }
  closest() { return null; }
  scrollIntoView() {}
  scrollTo() {}
  showModal() { this.open = true; }
  close() { this.open = false; }
  getBoundingClientRect() { return { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 }; }
}

function walk(root, visit) {
  visit(root);
  for (const child of root.children || []) walk(child, visit);
}

function flush(rounds = 8) {
  let chain = Promise.resolve();
  for (let i = 0; i < rounds; i += 1) chain = chain.then(() => new Promise((resolve) => setImmediate(resolve)));
  return chain.then(() => new Promise((resolve) => setTimeout(resolve, 0)));
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

function transcript(firstChatAvailable) {
  return {
    schema_version: 1, capsule_id: CAPSULE.capsuleId, session_id: CAPSULE.sessionId,
    stream_sequence: 0, stream_head_sha256: null, turns: [], has_older: false, older_before_sequence: null,
    has_newer: false, newer_after_sequence: null, first_chat_available: firstChatAvailable,
  };
}

function activityResult(firstChatAvailable) {
  return {
    schema_version: 2, capsule_id: CAPSULE.capsuleId, session_id: CAPSULE.sessionId, stream_sequence: 0,
    active_requests: [], delegated_work: { state: 'available', workflows: [] }, first_chat_available: firstChatAvailable,
  };
}

async function mountChat() {
  const document = {
    hidden: false,
    activeElement: null,
    listeners: new Map(),
    createElement(tagName) { return new FakeNode(tagName, document); },
    createTextNode(text) { const node = new FakeNode('#text', document); node.textContent = String(text); return node; },
    addEventListener(type, listener) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(listener);
    },
    removeEventListener(type, listener) {
      this.listeners.set(type, (this.listeners.get(type) || []).filter((fn) => fn !== listener));
    },
  };
  document.body = new FakeNode('body', document);
  document.activeElement = document.body;

  // Server truth: what the transcript and activity reads return. Tests change it to model another tab.
  const server = { firstChatAvailable: true, transcriptGate: null, transcriptReads: 0, activityReads: 0 };
  const applicationClient = {
    async invoke(path, options = {}) {
      if (path.startsWith('/orchestrators?') && path.includes('action=transcript')) {
        server.transcriptReads += 1;
        const gate = server.transcriptGate;
        if (gate) await gate();
        return transcript(server.firstChatAvailable);
      }
      if (path.startsWith('/orchestrators?') && path.includes('action=chat_work_activity')) {
        server.activityReads += 1;
        return activityResult(server.firstChatAvailable);
      }
      if (path.startsWith('/orchestrators?') && path.includes('action=model_selection')) {
        throw Object.assign(new Error('not used here'), { code: 'test.unused' });
      }
      throw Object.assign(new Error(`unexpected request ${path}`), { code: 'test.unexpected' });
    },
    stream() { throw new Error('stream is not used here'); },
  };
  const timers = new Set();
  const conversationClient = new ConversationClient({
    applicationClient,
    orchestratorClient: { async resolveCapsule() { return CAPSULE; } },
    setTimeoutImpl: (fn, ms) => {
      const delay = ms <= 0 ? 0 : ms;
      const timer = setTimeout(() => { timers.delete(timer); fn(); }, delay);
      timers.add(timer);
      return timer;
    },
    clearTimeoutImpl: (timer) => { timers.delete(timer); clearTimeout(timer); },
  });
  const handle = await conversationClient.open(CAPSULE.capsuleId);

  // Record the actions under test; refresh still runs the real client read.
  const calls = { send: [], refresh: 0, errors: [] };
  const realRefresh = conversationClient.refresh.bind(conversationClient);
  conversationClient.refresh = (...args) => { calls.refresh += 1; return realRefresh(...args); };
  conversationClient.send = (selected, prompt) => {
    calls.send.push(prompt);
    return new Promise(() => {});
  };
  conversationClient.readPermissionLevel = async () => null;

  const fakeElement = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  };
  const panel = () => ({ element: fakeElement('div'), banner: fakeElement('div'), panel: fakeElement('div'),
    update() {}, render() {}, dispose() {}, checkUnlocked() {} });
  const connectionNotice = document.createElement('div');
  connectionNotice.hidden = true;
  const context = {
    console, Promise, Object, Array, String, Number, Boolean, Error, TypeError, RangeError, JSON, Math, Date,
    Map, Set, WeakMap, Symbol, URLSearchParams, AbortController, TextEncoder, Intl, setTimeout, clearTimeout,
    document,
    requestAnimationFrame: (fn) => setTimeout(fn, 0),
    cancelAnimationFrame: (id) => clearTimeout(id),
    setInterval: () => 0,
    clearInterval() {},
    getComputedStyle: () => ({}),
    window: { confirm: () => false },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    conversationClient,
    applicationClient: { invoke: applicationClient.invoke, isUiOutdated: () => false, onUiOutdated: () => () => {} },
    elements: { connectionNotice },
    uiState: {
      settingsSnapshot: { items: [{ definition: { key: startersModule.CHAT_STARTERS_SETTING }, effective_value: STARTERS }] },
      selectedCapsuleId: CAPSULE.capsuleId, workflowToView: null,
    },
    CONVERSATION_CLIENT_LIMITS,
    chatStartersFromSettings: startersModule.chatStartersFromSettings,
    createChatStarterRow: startersModule.createChatStarterRow,
    ...savedActivity,
    permissionLevelLines: clientModule.permissionLevelLines,
    personOnlySettingLines: clientModule.personOnlySettingLines,
    personOnlySettingValues: clientModule.personOnlySettingValues,
    restartCutTurn: clientModule.restartCutTurn,
    waitingApprovalLine: clientModule.waitingApprovalLine,
    reportBrowserError: (...args) => { calls.errors.push(args); },
    browserCommandId: (prefix) => `${prefix}-1`,
    startNewChat: async () => {},
    navigate() {},
    humanizeToken: (value) => String(value),
    setupChatBridge: { peek: () => null, take: () => null, subscribe: () => () => {} },
    createConversationRoutingPreflight: () => ({ check() {}, dispose() {}, suspend() {} }),
    createExecutionGrantPanel: panel,
    createWorkspaceTaskPermissions: panel,
    createModelSwitchDialog: () => ({ open() {}, dispose() {} }),
    conversationActivity: panel,
    conversationInspector: () => ({ dialog: fakeElement('dialog'), body: fakeElement('div'), error: fakeElement('p'),
      element: fakeElement('div'), open() {}, close() {} }),
    conversationMessage: () => fakeElement('article'),
    conversationTurn: () => fakeElement('article'),
    sameConversationTurns: (left, right) => Array.isArray(left) && left.length === right.length,
    conversationPhaseLabel: (phase) => String(phase),
    conversationPhaseTone: () => 'info',
    conversationTeamLabel: () => '',
    STORAGE_APPLY_TOOL: 'storage.apply',
    storageApprovalTitle: () => '',
    storageApprovalWords: () => [],
    createChatTokenVault,
    UI_OUTDATED_SEND_ERROR,
    accountAccessApproval: connectorAccounts.accountAccessApproval,
    githubRepositoryApproval: connectorAccounts.githubRepositoryApproval,
    upstreamContributionApproval: connectorAccounts.upstreamContributionApproval,
    upstreamPreviewRequest: connectorAccounts.upstreamPreviewRequest,
  };
  context.globalThis = context;
  const mountConversationHandle = runInNewContext(
    `${elementSource}\n${mountSource}\nmountConversationHandle`, context, { filename: 'app.js#mountConversationHandle' });
  const target = document.createElement('div');
  let mounted = true;
  const cleanup = mountConversationHandle(handle, target, () => mounted, null);
  await flush();

  const starterSlot = () => {
    let slot = null;
    walk(target, (node) => { if (node.className === 'chat-starter-slot') slot = node; });
    assert.ok(slot, 'starter row is not mounted');
    return slot;
  };
  const starterButtons = () => {
    const slot = starterSlot();
    const row = slot.children[0];
    if (row.hidden) return [];
    return row.children.filter((node) => node.tagName === 'BUTTON');
  };
  const find = (predicate) => {
    let found = null;
    walk(target, (node) => { if (!found && predicate(node)) found = node; });
    return found;
  };
  const composer = find((node) => node.tagName === 'FORM');
  const input = find((node) => node.id === 'conversation-prompt');
  const error = find((node) => node.id === 'conversation-error');
  assert.ok(composer && input && error, 'composer, prompt and error must be mounted');
  return {
    conversationClient, handle, server, calls, cleanup, starterButtons, composer, input, error,
    unmount: () => { mounted = false; },
    dispose: () => { cleanup(); for (const timer of timers) clearTimeout(timer); timers.clear(); },
  };
}

async function settle(chat) {
  for (let i = 0; i < 40; i += 1) {
    await flush();
    const phase = chat.conversationClient.state(chat.handle).phase;
    if (!['checking_activity', 'reconciling', 'loading'].includes(phase)) return;
  }
}

// The initial mount shows the starters for an empty chat.
async function readyChat() {
  const chat = await mountChat();
  await settle(chat);
  const snapshot = chat.conversationClient.state(chat.handle);
  assert.equal(snapshot.firstChatAvailable, true);
  assert.equal(snapshot.sendAllowed, true);
  assert.deepEqual(chat.starterButtons().map((button) => button.textContent), STARTERS);
  return chat;
}

// (b) BS1: another tab sent the first message; the re-read shows it, so the starter sends nothing.
{
  const chat = await readyChat();
  chat.server.firstChatAvailable = false;
  chat.starterButtons()[0].click();
  await settle(chat);
  await flush();
  assert.equal(chat.calls.refresh, 1, 'a starter click must re-read the chat first');
  assert.deepEqual(chat.calls.send, [], 'a stale starter must not send a second first message');
  assert.equal(chat.conversationClient.state(chat.handle).firstChatAvailable, false);
  assert.deepEqual(chat.starterButtons(), [], 'starters are cleared once the chat is no longer empty');
  chat.dispose();
}

// (c) The chat is still empty after the re-read, so the exact starter text is sent once.
{
  const chat = await readyChat();
  chat.starterButtons()[1].click();
  await settle(chat);
  await flush();
  assert.equal(chat.calls.refresh, 1);
  assert.deepEqual(chat.calls.send, [STARTERS[1]]);
  chat.dispose();
}

// (d) A failed re-read fails closed and shows the error; a second click while re-reading adds nothing.
{
  const chat = await readyChat();
  const gate = deferred();
  chat.server.transcriptGate = () => gate.promise;
  const [first] = chat.starterButtons();
  first.click();
  await flush();
  assert.equal(chat.calls.refresh, 1);
  assert.deepEqual(chat.starterButtons(), [], 'starters hide while their re-read is pending');
  first.click();
  first.click();
  await flush();
  assert.equal(chat.calls.refresh, 1, 'a second click must not start another re-read');
  gate.reject(Object.assign(new Error('Transcript read failed'), { code: 'test.read_failed' }));
  await settle(chat);
  await flush();
  assert.deepEqual(chat.calls.send, [], 'a failed re-read must not send');
  assert.equal(chat.error.hidden, false, 'the re-read failure is shown');
  assert.match(chat.error.textContent, /Transcript read failed/);
  assert.ok(chat.calls.errors.some(([where]) => where === 'conversation starter refresh'));
  chat.dispose();
}
{
  const chat = await readyChat();
  const gate = deferred();
  chat.server.transcriptGate = () => gate.promise;
  const [first, second] = chat.starterButtons();
  first.click();
  second.click();
  first.click();
  await flush();
  assert.equal(chat.calls.refresh, 1, 'double clicks while re-reading start one re-read');
  chat.server.transcriptGate = null;
  gate.resolve();
  await settle(chat);
  await flush();
  assert.deepEqual(chat.calls.send, [STARTERS[0]], 'double clicks while re-reading send once');
  chat.dispose();
}

// (e) A typed message is sent at once, without a re-read.
{
  const chat = await readyChat();
  chat.input.value = '  Typed hello  ';
  chat.composer.requestSubmit();
  assert.equal(chat.calls.refresh, 0, 'typed send must not re-read first');
  assert.deepEqual(chat.calls.send, ['Typed hello'], 'typed send is synchronous');
  assert.equal(chat.input.value, '');
  chat.dispose();
}

// Suspend and resume end a pending starter: its re-read settling later sends nothing.
{
  const chat = await readyChat();
  const gate = deferred();
  chat.server.transcriptGate = () => gate.promise;
  chat.starterButtons()[0].click();
  await flush();
  assert.equal(chat.calls.refresh, 1);
  chat.cleanup.suspend();
  chat.cleanup.resume();
  await flush();
  chat.server.transcriptGate = null;
  gate.resolve();
  await settle(chat);
  await flush();
  assert.deepEqual(chat.calls.send, [], 'a re-read from before suspend must not send after resume');
  assert.equal(chat.starterButtons().length, STARTERS.length, 'the still-empty chat shows its starters again');
  // The ended attempt released its guard: a new click re-reads and sends once.
  chat.starterButtons()[1].click();
  await settle(chat);
  await flush();
  assert.equal(chat.calls.refresh, 2);
  assert.deepEqual(chat.calls.send, [STARTERS[1]]);
  chat.dispose();
}

// Cleanup ends a pending starter too.
{
  const chat = await readyChat();
  const gate = deferred();
  chat.server.transcriptGate = () => gate.promise;
  chat.starterButtons()[0].click();
  await flush();
  chat.cleanup();
  chat.server.transcriptGate = null;
  gate.resolve();
  await flush();
  assert.deepEqual(chat.calls.send, [], 'a re-read finishing after cleanup must not send');
  chat.dispose();
}

// Suspend while waiting for the activity check after the re-read also ends the attempt.
{
  const chat = await readyChat();
  const activityGate = deferred();
  const invoke = chat.conversationClient._applicationClient.invoke;
  let holdActivity = true;
  chat.conversationClient._applicationClient.invoke = async (path, options) => {
    if (holdActivity && path.includes('action=chat_work_activity')) await activityGate.promise;
    return invoke(path, options);
  };
  chat.starterButtons()[0].click();
  for (let i = 0; i < 10 && chat.conversationClient.state(chat.handle).phase !== 'checking_activity'; i += 1) await flush();
  assert.equal(chat.calls.refresh, 1);
  assert.equal(chat.conversationClient.state(chat.handle).phase, 'checking_activity');
  chat.cleanup.suspend();
  chat.cleanup.resume();
  holdActivity = false;
  activityGate.resolve();
  await settle(chat);
  await flush();
  assert.deepEqual(chat.calls.send, [], 'an attempt ended during its activity check must not send');
  chat.dispose();
}

console.log('cli55 ok');
'''.replace("UI_DIR_JSON", json.dumps(str(UI_DIR)))
    result = _run_node(script)
    assert "cli55 ok" in result.stdout


class TestCli55StarterRecheckBeforeSend(unittest.TestCase):
    def test_app_js_syntax(self):
        test_app_js_syntax()

    def test_starter_attempt_ends_on_cleanup_suspend_and_resume(self):
        test_starter_attempt_ends_on_cleanup_suspend_and_resume()

    def test_starter_recheck_behavior(self):
        test_starter_recheck_behavior()


if __name__ == "__main__":
    unittest.main()
