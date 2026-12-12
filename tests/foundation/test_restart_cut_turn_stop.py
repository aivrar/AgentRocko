"""stuckfix1: a chat turn a restart cut (started, no saved end, nothing owns it) is closed with Stop through cancel_chat,
and the page says so in plain words; a turn a live handler owns, and a ready chat, are as before."""
from pathlib import Path
import shutil
import subprocess

import pytest

UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui"

SCRIPT = """
  import assert from 'node:assert/strict';
  const { ConversationClient, restartCutTurn } = await import(process.argv[1]);
  const client = Object.create(ConversationClient.prototype);
  const turn = (requestId, status) => ({ requestId, status, user: { content: 'hi' }, assistant: null });
  const handle = (phase, last, extra = {}) => ({
    key: 'k', capsule: { capsuleId: 'rocko', sessionId: 's', status: 'active' }, phase,
    remoteRequests: [], delegatedWork: [], activityError: null, activeTurn: null, followUp: null,
    turns: [turn('r-0', 'completed'), last], activityTurns: [], hasOlder: false, streamSequence: 3,
    streamHeadSha256: null, error: null, hydrated: true, hot: true, subscribers: new Set(['page']),
    activityWatcher: { references: 1, checking: false }, ...extra });
  const view = (h) => client._snapshot(h);

  // 1. Cut by a restart, no live handler: Stop is on, Send stays off, and the words say what to do.
  const cut = handle('unresolved', turn('r-cut', 'unresolved'));
  assert.equal(view(cut).stopAllowed, true);
  assert.equal(view(cut).sendAllowed, false);
  assert.equal(restartCutTurn(view(cut)), true);

  // 2. Unresolved, but a live handler owns it (a working remote request): unchanged.
  const owned = handle('unresolved', turn('r-own', 'unresolved'),
                       { remoteRequests: [{ request_id: 'r-own', status: 'working' }] });
  assert.equal(client._cancellableCutTurn(owned), null);
  assert.equal(restartCutTurn(view(owned)), false);
  // Its activity could not be read: not a cut turn either.
  const unknown = handle('unresolved', turn('r-unk', 'unresolved'), { activityError: { code: 'x', message: 'y' } });
  assert.equal(client._cancellableCutTurn(unknown), null);
  assert.equal(restartCutTurn(view(unknown)), false);
  // Still checking its activity: not yet.
  const checking = handle('unresolved', turn('r-chk', 'unresolved'),
                          { activityWatcher: { references: 1, checking: true } });
  assert.equal(client._cancellableCutTurn(checking), null);

  // 3. Ready: unchanged (Send on, Stop off, no words).
  const ready = handle('ready', turn('r-done', 'completed'));
  assert.equal(view(ready).stopAllowed, false);
  assert.equal(view(ready).sendAllowed, true);
  assert.equal(restartCutTurn(view(ready)), false);

  // Stop on the cut turn asks the server to cancel exactly that request, then reads the transcript again.
  const calls = [];
  let reread = 0;
  Object.assign(client, {
    _ensureLive() {}, _resolveHandle: (h) => h, _pauseActivity() {}, _publish() {}, _scheduleActivity() {},
    async _hydrateTail(h) { reread += 1; h.turns = [h.turns[0], turn('r-cut', 'cancelled')]; h.phase = 'ready'; },
    _applicationClient: { invoke: async (path, options) => { calls.push([path, options.body]);
      return { capsule_id: 'rocko', session_id: 's', request_id: 'r-cut', status: 'cancelled', accepted: true }; } },
  });
  assert.equal(await client.cancel(cut), true);
  assert.deepEqual(calls.map(([, body]) => body), [{ action: 'cancel', capsule_id: 'rocko', request_id: 'r-cut' }]);
  assert.equal(reread, 1);
  assert.equal(view(cut).sendAllowed, true);
  assert.equal(view(cut).stopAllowed, false);
  // Nothing to stop on a ready chat: no call.
  assert.equal(await client.cancel(ready), false);
  assert.equal(calls.length, 1);
"""


def test_a_turn_a_restart_cut_is_closed_with_stop_and_the_page_says_so():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped UI client")
    result = subprocess.run([node, "--input-type=module", "--eval", SCRIPT,
                             (UI / "conversation-client.js").as_uri()],
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_the_page_shows_the_restart_words_from_that_rule():
    page = (UI / "app.js").read_text(encoding="utf-8")
    imports = page[:page.index('} from "./conversation-client.js";')]
    assert "  restartCutTurn," in imports[imports.rindex("import {"):]
    start = page.index("if (restartCutTurn(snapshot))")
    assert ("This turn was cut off by a restart. Press Stop to close it, then send again."
            in page[start:start + 300])
    assert "unresolved: \"The result is not yet confirmed. Refresh to check before sending again.\"" in page
