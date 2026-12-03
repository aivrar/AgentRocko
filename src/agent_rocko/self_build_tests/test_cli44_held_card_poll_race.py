"""Check held decisions against late activity responses after reload."""

import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


SCRIPT = r"""
import assert from 'node:assert/strict';
const { ConversationClient } = await import(UI_MODULE);
const hash = 'a'.repeat(64);
const invocation = {
  schema_version: '1.0.0', invocation_id: 'inv-1', operation_id: 'op-1',
  workload_id: 'work-1', workload_attempt: 1, tool_id: 'demo', tool_version: '1',
  arguments: {}, routing_receipt_sha256: hash, role_id: 'role', selected_skill_ids: [],
  lease_id: 'lease', fencing_token: 1, created_at_ns: 1
};
const activity = id => ({
  schema_version: 2, capsule_id: 'main', session_id: 'session-main', stream_sequence: 0,
  active_requests: [{request_id: id, status: 'working', card: 'held'}],
  delegated_work: {state: 'available', workflows: []}
});
let resolveStale, signal, reads = 0;
const timers = new Map();
const client = new ConversationClient({
  orchestratorClient: {async resolveCapsule() {
    return {capsuleId: 'main', sessionId: 'session-main', capsuleKind: 'master_orchestrator', status: 'active'};
  }},
  applicationClient: {
    stream() { throw Error('unexpected stream'); },
    async invoke(path, options) {
      if (path.includes('action=transcript')) return {
        schema_version: 1, capsule_id: 'main', session_id: 'session-main', stream_sequence: 0,
        stream_head_sha256: null, turns: [], has_older: false, older_before_sequence: null,
        has_newer: false, newer_after_sequence: null
      };
      if (path.includes('action=chat_work_activity')) {
        reads++;
        if (reads === 2) {
          signal = options.signal;
          return new Promise(resolve => { resolveStale = resolve; });
        }
        return activity(reads === 1 ? 'remote-1' : 'remote-2');
      }
      assert.equal(options.body.action, ACTION);
      if (REJECT) throw Error('POST rejected');
      const result = {invocation, invocation_sha256: hash, resume_required: false};
      if (ACTION === 'decline') return {...result, receipt: {status: 'failed', error_code: 'approval_declined'}};
      return {...result, approval: {schema_version: '1.0.0', approval_id: 'grant', invocation_sha256: hash,
        approved_by: 'user', granted_at_ns: 1, expires_at_ns: 2}};
    }
  },
  setTimeoutImpl(fn) { const id = Symbol(); timers.set(id, fn); return id; },
  clearTimeoutImpl(id) { timers.delete(id); }
});
const flush = () => new Promise(resolve => setImmediate(resolve));
async function tick() {
  assert.equal(timers.size, 1);
  const [id, fn] = timers.entries().next().value;
  timers.delete(id);
  fn();
  await flush();
}
const handle = await client.open('main');
client.subscribe(handle, () => {});
client.watchActivity(handle);
await tick();
assert.equal(handle.activeTurn, null);
assert.equal(client.state(handle).heldCard, 'remote-1');
await tick();
assert.equal(signal.aborted, false);
client.heldApproval = async () => ({requestId: 'remote-1', invocation: {invocationId: 'inv-1'}, invocationSha256: hash});
const answer = client[ACTION + 'Held'](handle, {
  invocationId: 'inv-1', expectedInvocationSha256: hash, approvalId: 'grant'
});
if (REJECT) await assert.rejects(answer, /POST rejected/);
else await answer;
resolveStale(activity('remote-1'));
await flush();
if (!REJECT) {
  assert.equal(client.state(handle).heldCard, null);
  assert.ok(handle.remoteRequests.every(row => row.card !== 'held'));
}
assert.equal(signal.aborted, true);
assert.equal(handle.activityWatcher.suspensions, 0);
await tick();
assert.equal(client.state(handle).heldCard, 'remote-2');
client.disposeAll();
"""


def test_held_card_poll_race():
    module = Path(__file__).resolve().parents[1] / 'ui' / 'conversation-client.js'
    for action, reject in [('approve', False), ('decline', False), ('approve', True)]:
        script = (f'const UI_MODULE = {json.dumps(module.as_uri())}, '
                  f'ACTION = {json.dumps(action)}, REJECT = {json.dumps(reject)};\n')
        result = subprocess.run(javascript_test_command() + ['--input-type=module'],
                                input=script + SCRIPT, capture_output=True, text=True, timeout=30)
        unittest.TestCase().assertEqual(result.returncode, 0, result.stderr)


class HeldCardPollRaceTests(unittest.TestCase):
    test_held_card_poll_race = staticmethod(test_held_card_poll_race)
