"""cardfix1: a turn waiting on a card always shows it. A stream left open after the host paused the turn is let go when
the host does not list the request and the saved turn shows a new pause or an end; the saved turn is read and the card
shows. When its details cannot be loaded the panel still says what waits; an expired approval reads as one plain line."""
from pathlib import Path
import shutil
import subprocess

import pytest

UI = Path(__file__).resolve().parents[2] / "src/agent_rocko/ui"

SCRIPT = """
  import assert from 'node:assert/strict';
  const { ConversationClient, approvalSubject, waitingApprovalLine, expiredApprovalLine } =
    await import(process.argv[1]);
  const timers = [];
  let active = [];          // what the host lists as working
  const saved = {};         // capsule -> its saved turn: null (none yet), or {id, status, pause}
  let streams = 0;
  const transcriptReads = { count: 0 };
  const user = (sequence) => ({ sequence, occurred_at_ns: 1_000 + sequence, content: 'make the image' });
  const pauseRow = (id) => ({ pause_id: id, reason: 'exact_tool_approval_required',
                              tool_id: 'application.comfy.manage', action: 'model_search' });
  const transcript = (capsuleId) => {
    const turn = saved[capsuleId] ?? null;
    const empty = { schema_version: 1, capsule_id: capsuleId, session_id: 'session-' + capsuleId,
      has_older: false, older_before_sequence: null, has_newer: false, newer_after_sequence: null };
    if (turn === null) return { ...empty, stream_sequence: 0, stream_head_sha256: null, turns: [] };
    return { ...empty, stream_sequence: 9, stream_head_sha256: 'a'.repeat(64),
      turns: [{ request_id: turn.id, first_sequence: 1, last_sequence: 9, submitted_at_ns: 1_001,
        status: turn.status, user: user(1), assistant: null, result: null,
        pause: turn.status === 'waiting_approval' ? pauseRow(turn.pause) : null, failure: null }] };
  };
  const applicationClient = {
    async invoke(path, options) {
      const capsuleId = new URLSearchParams(path.split('?')[1] ?? '').get('capsule_id');
      if (path.includes('action=chat_work_activity')) return { schema_version: 2, capsule_id: capsuleId,
        session_id: 'session-' + capsuleId, stream_sequence: 0, active_requests: active,
        delegated_work: { state: 'available', workflows: [] } };
      if (path.includes('action=transcript')) { transcriptReads.count += 1; return transcript(capsuleId); }
      throw new Error('unexpected call ' + path);
    },
    stream(path, options) {   // the turn's stream: it never ends by itself
      streams += 1;
      return new Promise((_, reject) => options.signal.addEventListener('abort',
        () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' }))));
    },
  };
  const client = new ConversationClient({ applicationClient,
    orchestratorClient: { resolveCapsule: async (id) => ({ capsuleId: id, sessionId: 'session-' + id,
      status: 'active', capsuleKind: 'master_orchestrator' }) },
    setTimeoutImpl: (fn, delay) => { const t = { fn, delay, done: false }; timers.push(t); return t; },
    clearTimeoutImpl: (t) => { if (t) t.done = true; } });
  const settle = async () => { for (let i = 0; i < 6; i++) await new Promise((r) => setImmediate(r)); };
  const fire = async () => {  // run the stream watch's due read (5 s pace), then let promises settle
    const due = timers.filter((t) => !t.done && t.delay === 5000);
    for (const t of due) { t.done = true; await t.fn(); }
    await settle();
    return due.length;
  };
  const stop = async (handle, run) => { handle.controller?.abort(); await run.catch(() => {}); await settle(); };

  // 1. A resume after card 2: the saved turn still shows card 2 until the host saves card 3.
  saved.rocko = { id: 'r-3', status: 'waiting_approval', pause: 'inv-2' };
  const handle = await client.open('rocko');
  assert.equal(handle.phase, 'waiting_approval');
  const run = client._executeTurn(handle, 'r-3', 'make the image');
  await settle();
  assert.equal(handle.phase, 'streaming');
  active = [{ request_id: 'r-3', status: 'working' }];
  assert.equal(await fire(), 1);
  assert.equal(handle.phase, 'streaming');            // listed: nothing changes
  active = [];
  assert.equal(await fire(), 1);
  assert.equal(handle.phase, 'streaming');            // not listed, but still on the card it answered: kept
  saved.rocko = { id: 'r-3', status: 'waiting_approval', pause: 'inv-3' };  // the host pauses on card 3
  assert.equal(await fire(), 1);                      // not listed and a new pause saved: let go
  await run;
  await settle();
  assert.equal(handle.phase, 'waiting_approval');     // the card shows
  const snapshot = client._snapshot(handle);
  assert.equal(snapshot.turns.at(-1).pause.pauseId, 'inv-3');
  assert.equal(approvalSubject(snapshot.turns.at(-1).pause), 'application.comfy.manage (model_search)');
  assert.equal(waitingApprovalLine(snapshot),
    'Waiting for your approval of application.comfy.manage (model_search). Its details could not be loaded; retry the review.');
  assert.equal(streams, 1);                           // nothing was sent again
  assert.equal(timers.filter((t) => !t.done && t.delay === 5000).length, 0);  // the watch stopped

  // 2. A resume that pauses again before the first read: never seen listed, let go on the first read.
  saved.quick = { id: 'r-q', status: 'waiting_approval', pause: 'inv-a' };
  const quick = await client.open('quick');
  const runQuick = client._executeTurn(quick, 'r-q', 'again');
  await settle();
  active = [];
  saved.quick = { id: 'r-q', status: 'waiting_approval', pause: 'inv-b' };
  assert.equal(await fire(), 1);
  await runQuick;
  await settle();
  assert.equal(quick.phase, 'waiting_approval');
  assert.equal(client._snapshot(quick).turns.at(-1).pause.pauseId, 'inv-b');

  // 3. A new message the host has not saved yet (not listed, no saved turn): kept.
  saved.fresh = null;
  const fresh = await client.open('fresh');
  const runFresh = client._executeTurn(fresh, 'r-f', 'new');
  await settle();
  for (let i = 0; i < 3; i++) await fire();
  assert.equal(fresh.phase, 'streaming');
  // Saved and still running (unresolved): kept.
  saved.fresh = { id: 'r-f', status: 'unresolved' };
  for (let i = 0; i < 2; i++) await fire();
  assert.equal(fresh.phase, 'streaming');
  // Ended while the stream stayed open: let go, and the ended turn is read.
  saved.fresh = { id: 'r-f', status: 'cancelled' };
  await fire();
  await runFresh;
  await settle();
  assert.equal(fresh.phase, 'ready');

  // 4. A stream the host still lists is never let go, and no saved turn is read for it.
  saved.long = null;
  const long = await client.open('long');
  const runLong = client._executeTurn(long, 'r-l', 'long');
  await settle();
  active = [{ request_id: 'r-l', status: 'working' }];
  const before = transcriptReads.count;
  for (let i = 0; i < 4; i++) await fire();
  assert.equal(long.phase, 'streaming');
  assert.equal(transcriptReads.count, before);
  await stop(long, runLong);

  // Plain words without a saved tool label, and for an expired approval.
  assert.equal(approvalSubject(null), 'a tool request');
  assert.equal(expiredApprovalLine({ toolId: 'application.comfy.manage', action: 'model_search' }),
    'The approval for application.comfy.manage (model_search) expired before it was given. Nothing ran. Send again to retry.');
"""


def _node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is needed to run the shipped UI client")
    return node


def test_a_card_shows_when_the_host_paused_the_turn_while_its_stream_stayed_open():
    result = subprocess.run([_node(), "--input-type=module", "--eval", SCRIPT,
                             (UI / "conversation-client.js").as_uri()],
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_the_page_says_what_waits_and_what_expired():
    page = (UI / "app.js").read_text(encoding="utf-8")
    assert "Waiting for your approval of ${approvalSubject(turn.pause)}." in page
    failed = page.index("if (turn.failure.expiredApproval) {")
    assert 'title = "Approval expired";' in page[failed:failed + 200]
    assert "detail = expiredApprovalLine(turn.failure.expiredApproval);" in page[failed:failed + 200]
    review = page.index('showError(cause instanceof Error ? cause.message : "Approval review failed");')
    assert "approvalCopy.textContent = waitingApprovalLine(latest);" in page[review:review + 200]
