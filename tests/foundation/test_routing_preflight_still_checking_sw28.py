"""sw28: while the server is still checking an agent's history (the check stopped at its deadline and kept its
progress), the chat's routing notice shows the server's own words, not "Could not check"; Send stays open and the
retry timing is unchanged. Runs the shipped page module in Node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

import agent_rocko

MODULE = Path(agent_rocko.__file__).resolve().parent / "ui/conversation-routing-preflight.js"
WORDS = "Still checking this agent's history (512 of 6003 events verified, 8%); ask again."
SCRIPT = """
  import assert from 'node:assert/strict';
  const { createConversationRoutingPreflight } = await import(process.argv[1]);
  const words = process.argv[2];
  async function run(error) {
    const states = [], timers = [];
    const preflight = createConversationRoutingPreflight({
      invoke: async () => { throw error; }, capsuleId: "rocko", sessionId: "session-1",
      onState: state => states.push(state), isMounted: () => true,
      later: (run, ms) => { timers.push(ms); return () => {}; }});
    await preflight.check();
    preflight.dispose();
    return { last: states.at(-1), timers };
  }
  const still = Object.assign(new Error(words), { code: "orchestrators.read.routing_check_unfinished", status: 503 });
  const checking = await run(still);
  assert.equal(checking.last.message, words);                 // The server's own words.
  assert.equal(checking.last.requiresUpdate, false);          // Send is not held back.
  assert.equal(checking.last.pending, false);
  assert.deepEqual(checking.timers, [10000]);                 // The retry timing is unchanged.
  const failed = await run(Object.assign(new Error("boom"), { code: "ui.request_failed", status: 500 }));
  assert.match(failed.last.message, /^Could not check this agent's instructions\\./);
  assert.deepEqual(failed.timers, [10000]);
  const unbounded = await run(Object.assign(new Error("x".repeat(301)), { code: still.code }));
  assert.match(unbounded.last.message, /^Could not check/);   // Only bounded server words are shown.
"""


def test_still_checking_shows_the_servers_words_and_keeps_send_and_the_retry():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped page module")
    done = subprocess.run([node, "--input-type=module", "--eval", SCRIPT, MODULE.as_uri(), WORDS],
                          text=True, capture_output=True, timeout=30)
    assert done.returncode == 0, done.stderr
