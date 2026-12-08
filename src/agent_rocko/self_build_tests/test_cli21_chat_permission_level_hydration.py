"""CLI21: Chat Permission level auto-hydrates after reconnect, turn-end, refresh, visibility, and resume.

The Chat ``Permission level`` select used to read once on mount and then ignore later
server values. These checks pin race-safe ``readPermissionLevel()`` in ``ui/app.js``:
syntax, six lifecycle hooks, TDZ order, and Node behavior against the real sliced
helper for reject-then-ready retry, null-level non-spam, stale-read discard, and
turn-end updates.
"""

import json
import subprocess
import unittest
from pathlib import Path

from agent_rocko.javascript_runtime import javascript_test_command

APP_JS = Path(__file__).resolve().parent.parent / "ui" / "app.js"

SUBSCRIBE = "const unsubscribe = conversationClient.subscribe(handle, renderState);"
READY_RETRY = (
    'if (snapshot.phase === "ready" && !permissionLevelHydrated && '
    "permissionLevelInFlightEpoch === 0 && !executionMode.dataset.savedLevel) "
    "readPermissionLevel();"
)


def _source():
    return APP_JS.read_text(encoding="utf-8").replace("\r\n", "\n")


def _run_node(script):
    result = subprocess.run(
        javascript_test_command() + ["--input-type=module"],
        input=script,
        text=True,
        capture_output=True,
        timeout=30,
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


def test_tdz_suspended_disposed_before_subscribe():
    source = _source()
    mount = source.find("function mountConversationHandle(")
    assert mount > 0, "mountConversationHandle is missing"
    unsub = source.find(SUBSCRIBE, mount)
    assert unsub > mount, "Chat subscribe() is missing from mountConversationHandle"
    mount_end = source.find("\n// Source320a:", unsub)
    assert mount_end > unsub, "mountConversationHandle end marker is missing"
    before = source[mount:unsub]
    after = source[unsub:mount_end]
    assert "let suspended = false;" in before, "suspended must be initialized before subscribe"
    assert "let disposed = false;" in before, "disposed must be initialized before subscribe"
    assert "let suspended = false;" not in after
    assert "let disposed = false;" not in after
    assert "const readPermissionLevel = () => {" in before, "readPermissionLevel must be declared before subscribe"


def test_six_permission_level_hooks():
    source = _source()
    assert "Promise.resolve().then(() => conversationClient.readPermissionLevel?.(handle))" not in source
    assert READY_RETRY in source
    assert "if (turnEnded) readChatSelection();\n    if (turnEnded) readPermissionLevel();" in source
    assert "readChatSelection();\n    readPermissionLevel();\n    conversationClient.refresh(handle)" in source
    visibility = source.find("const routingVisibilityChanged = () => {")
    assert visibility > 0
    vis_end = source.find(
        "document.addEventListener(\"visibilitychange\", routingVisibilityChanged);",
        visibility,
    )
    vis_body = source[visibility:vis_end]
    assert "if (!document.hidden && !suspended)" in vis_body
    assert "readChatSelection();\n      readPermissionLevel();" in vis_body
    resume = source.find("cleanup.resume = () => {")
    assert resume > 0
    resume_body = source[resume:source.find("cleanup.onProductState", resume)]
    assert "readChatSelection();\n    readPermissionLevel();" in resume_body
    on_product = source.find("cleanup.onProductState")
    mount = source[on_product:source.find("return cleanup;", on_product)]
    assert "readChatSelection();\n  readPermissionLevel();\n  syncActivityWatch();" in mount


def test_permission_level_hydration_behavior():
    script = r'''
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const app = readFileSync(APP_PATH, 'utf8').replace(/\r\n/g, '\n');
const start = app.indexOf('const saveExecutionMode = () => {');
const end = app.indexOf('previewOrigins.addEventListener("change", saveExecutionMode);', start);
assert.ok(start >= 0 && end > start, 'permission-level helpers missing from app.js');
const helperSource = app.slice(start, end);

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

function loadChat(overrides = {}) {
  const reads = [];
  const uses = [];
  const setModes = [];
  const unlocked = [];
  const executionMode = {
    value: overrides.initialValue ?? 'approval_guided',
    disabled: false,
    dataset: { ...(overrides.dataset || {}) },
  };
  const latest = { executionPolicyDraft: { mode: overrides.draftMode ?? 'approval_guided' } };
  const conversationClient = {
    readPermissionLevel: overrides.missingRead ? undefined : (handle) => {
      reads.push(handle);
      return overrides.read(reads.length, handle);
    },
    savePermissionLevel: async (handle, level) => {
      if (overrides.save) await overrides.save(handle, level);
    },
    usePermissionLevel(handle, level, ...rest) {
      uses.push({ handle, level, rest });
    },
    setExecutionMode(handle, mode, ...rest) {
      setModes.push({ handle, mode, rest });
    },
  };
  const sandbox = {
    Promise,
    Number,
    Boolean,
    String,
    Object,
    Array,
    Error,
    setImmediate,
    conversationClient,
    handle: 'chat-1',
    executionMode,
    latest,
    disposed: false,
    suspended: false,
    isMounted: () => sandbox.mounted !== false,
    mounted: true,
    error: { textContent: '', hidden: true },
    executionGrants: { checkUnlocked() { unlocked.push(true); } },
    syncLevelControls() {},
    researchLabel: { hidden: true },
    allowResearch: { checked: false },
    previewOrigins: { value: '', setCustomValidity() {}, reportValidity() {} },
    automaticLimit: { value: '32', hidden: false },
    send: { disabled: false },
  };
  const api = runInNewContext(
    helperSource + '\n({\n  readPermissionLevel,\n  saveLevel,\n  getEpoch: () => permissionLevelEpoch,\n  getHydrated: () => permissionLevelHydrated,\n  getInFlight: () => permissionLevelInFlightEpoch,\n})\n',
    sandbox,
  );
  const readyRetry = () => {
    const snapshot = { phase: 'ready' };
    const permissionLevelHydrated = api.getHydrated();
    const permissionLevelInFlightEpoch = api.getInFlight();
    if (snapshot.phase === 'ready' && !permissionLevelHydrated && permissionLevelInFlightEpoch === 0 && !executionMode.dataset.savedLevel) {
      api.readPermissionLevel();
    }
  };
  return { api, executionMode, reads, uses, setModes, unlocked, readyRetry, sandbox };
}

const READY_RETRY = 'if (snapshot.phase === "ready" && !permissionLevelHydrated && permissionLevelInFlightEpoch === 0 && !executionMode.dataset.savedLevel) readPermissionLevel();';
assert.ok(app.includes(READY_RETRY), 'renderState ready retry is missing');

// (b) initial reject, then ready / Refresh / turnEnded retry hydrates full_auto.
{
  const chat = loadChat({
    read: (n) => n === 1 ? Promise.reject(new Error('CONNECTION DELAYED')) : Promise.resolve('full_auto'),
  });
  chat.api.readPermissionLevel();
  await flush();
  assert.equal(chat.executionMode.value, 'approval_guided');
  assert.equal(chat.executionMode.dataset.savedLevel, undefined);
  assert.equal(chat.api.getHydrated(), false);
  assert.equal(chat.reads.length, 1);
  chat.readyRetry();
  await flush();
  assert.equal(chat.executionMode.value, 'full_auto');
  assert.equal(chat.executionMode.dataset.savedLevel, 'full_auto');
  assert.equal(chat.uses.at(-1)?.level, 'full_auto');
  assert.equal(chat.unlocked.length, 1);
  assert.equal(chat.api.getHydrated(), true);
}
{
  const chat = loadChat({
    read: (n) => n === 1 ? Promise.reject(new Error('CONNECTION DELAYED')) : Promise.resolve('full_auto'),
  });
  chat.api.readPermissionLevel();
  await flush();
  chat.api.readPermissionLevel();
  await flush();
  assert.equal(chat.executionMode.value, 'full_auto');
  assert.equal(chat.executionMode.dataset.savedLevel, 'full_auto');
  assert.equal(chat.uses.at(-1)?.level, 'full_auto');
}

// (c) null saved level hydrates once; later ready renders do not spam.
{
  const chat = loadChat({ read: () => Promise.resolve(null) });
  chat.api.readPermissionLevel();
  await flush();
  assert.equal(chat.api.getHydrated(), true);
  assert.equal(chat.executionMode.dataset.savedLevel, undefined);
  assert.equal(chat.executionMode.value, 'approval_guided');
  assert.equal(chat.reads.length, 1);
  for (let i = 0; i < 5; i += 1) chat.readyRetry();
  await flush();
  assert.equal(chat.reads.length, 1, 'ready renders must not spam after a successful null read');
}

// unsaved local choice is left untouched when the server has no saved level
{
  const chat = loadChat({ initialValue: 'ask_risky', read: () => Promise.resolve('') });
  chat.api.readPermissionLevel();
  await flush();
  assert.equal(chat.executionMode.value, 'ask_risky');
  assert.equal(chat.executionMode.dataset.savedLevel, undefined);
  assert.equal(chat.uses.length, 0);
}

// (d) a user saveLevel while a read is in flight discards the stale read.
{
  let resolveRead;
  const chat = loadChat({
    read: () => new Promise((resolve) => { resolveRead = resolve; }),
  });
  chat.api.readPermissionLevel();
  await flush();
  assert.equal(chat.api.getInFlight(), chat.api.getEpoch());
  chat.executionMode.value = 'ask_risky';
  await chat.api.saveLevel();
  assert.equal(chat.executionMode.dataset.savedLevel, 'ask_risky');
  resolveRead('full_auto');
  await flush();
  assert.equal(chat.executionMode.value, 'ask_risky');
  assert.equal(chat.executionMode.dataset.savedLevel, 'ask_risky');
  assert.ok(!chat.unlocked.length, 'stale full_auto read must not unlock grants');
  assert.equal(chat.uses.at(-1)?.level, 'ask_risky');
}

// (e) turnEnded re-read updates when the server level changed during the turn.
{
  const chat = loadChat({
    read: (n) => Promise.resolve(n === 1 ? 'ask' : 'full_auto'),
  });
  chat.api.readPermissionLevel();
  await flush();
  assert.equal(chat.executionMode.value, 'approval_guided');
  assert.equal(chat.executionMode.dataset.savedLevel, 'approval_guided');
  assert.equal(chat.uses.at(-1)?.level, 'ask');
  chat.api.readPermissionLevel();
  await flush();
  assert.equal(chat.executionMode.value, 'full_auto');
  assert.equal(chat.executionMode.dataset.savedLevel, 'full_auto');
  assert.equal(chat.uses.at(-1)?.level, 'full_auto');
  assert.ok(chat.unlocked.length >= 1);
}

// clearing a previously saved level when the server returns null
{
  const chat = loadChat({
    dataset: { savedLevel: 'full_auto' },
    initialValue: 'full_auto',
    draftMode: 'approval_guided',
    read: () => Promise.resolve(null),
  });
  chat.api.readPermissionLevel();
  await flush();
  assert.equal(chat.executionMode.dataset.savedLevel, undefined);
  assert.equal(chat.executionMode.value, 'approval_guided');
  assert.equal(chat.uses.at(-1)?.level, null);
}
'''.replace("APP_PATH", json.dumps(str(APP_JS)))
    _run_node(script)


class TestCli21ChatPermissionLevelHydration(unittest.TestCase):
    def test_app_js_syntax(self):
        test_app_js_syntax()

    def test_tdz_suspended_disposed_before_subscribe(self):
        test_tdz_suspended_disposed_before_subscribe()

    def test_six_permission_level_hooks(self):
        test_six_permission_level_hooks()

    def test_permission_level_hydration_behavior(self):
        test_permission_level_hydration_behavior()


if __name__ == "__main__":
    unittest.main()
