"""Source271: the New chat button waits with its own long timeout and, on a timeout, asks again with the same
command_id (the server replays it); other errors are reported at once; attempts are bounded."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest

UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui"

SCRIPT = """
  import assert from 'node:assert/strict';
  const { startNewChat, NEW_CHAT_TIMEOUT_MS, NEW_CHAT_ATTEMPTS } = await import(process.argv[1]);
  const body = { action: 'context_checkpoint', capsule_id: 'rocko', checkpoint_id: 'nc-1', trigger: 'manual',
                 summary: 'x', retain_recent: false, command_id: 'nc-1' };
  const timeout = () => Object.assign(new Error('timed out'), { code: 'ui.request_timeout' });
  let calls = [];
  const flaky = async (path, options) => { calls.push([path, options]); if (calls.length === 1) throw timeout(); return { replayed: true }; };
  assert.deepEqual(await startNewChat(flaky, body), { replayed: true });
  assert.equal(calls.length, 2);
  for (const [path, options] of calls) {
    assert.equal(path, '/orchestrators/actions');
    assert.equal(options.method, 'POST');
    assert.equal(options.timeoutMs, NEW_CHAT_TIMEOUT_MS);
    assert.equal(options.body, body);
  }
  assert.ok(NEW_CHAT_TIMEOUT_MS > 30000);
  calls = [];
  const refused = async (path, options) => { calls.push(path); throw Object.assign(new Error('no'), { code: 'conflict' }); };
  await assert.rejects(startNewChat(refused, body), { code: 'conflict' });
  assert.equal(calls.length, 1);
  calls = [];
  const slow = async (path, options) => { calls.push(path); throw timeout(); };
  await assert.rejects(startNewChat(slow, body), { code: 'ui.request_timeout' });
  assert.equal(calls.length, NEW_CHAT_ATTEMPTS);
  await assert.rejects(startNewChat(flaky, { ...body, retain_recent: true }), TypeError);
"""


def test_the_new_chat_request_waits_long_and_asks_again_with_the_same_command():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped UI client")
    result = subprocess.run([node, "--input-type=module", "--eval", SCRIPT, (UI / "orchestrator-client.js").as_uri()],
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_the_button_uses_it():
    page = (UI / "app.js").read_text(encoding="utf-8")
    assert 'import { OrchestratorClient, startNewChat } from "./orchestrator-client.js";' in page
    start = page.index('const newChat = element("button"')
    handler = page[start:page.index("actions.append(", start)]
    assert "startNewChat(" in handler and 'action: "context_checkpoint"' in handler
    assert 'applicationClient.invoke("/orchestrators/actions"' not in handler
