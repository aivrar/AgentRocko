import json
from pathlib import Path
import subprocess
import unittest

from agent_rocko.javascript_runtime import javascript_test_command


class ChatWorkActivityTests(unittest.TestCase):
    def test_delegated_activity_ownership_and_validation(self):
        ui = Path(__file__).resolve().parents[1] / 'ui'
        script = r'''
import assert from 'node:assert/strict';
const { ConversationClient } = await import(new URL('conversation-client.js', UI_URL));
const capsule = id => ({capsuleId: id, sessionId: 'session-' + id, capsuleKind: 'master_orchestrator', status: 'active'});
const activity = (id = 'main', state = 'available', workflows = [{workflow_id: 'work-a', state: 'working'}]) => ({
  schema_version: 2, capsule_id: id, session_id: 'session-' + id,
  stream_sequence: 0, active_requests: [], delegated_work: {state, workflows}
});
let reply = activity();
let readFailure = false;
let pending = null;
let transcriptReads = 0;
let activityReads = 0;
let timerId = 0;
const timers = new Map();
const paths = [];
const client = new ConversationClient({
  applicationClient: {
    stream() { throw Error('No chat stream belongs to delegated work'); },
    async invoke(path) {
      const url = new URL(path, 'https://local.invalid');
      const id = url.searchParams.get('capsule_id');
      if (url.searchParams.get('action') === 'transcript') {
        transcriptReads++;
        return {schema_version: 1, capsule_id: id, session_id: 'session-' + id,
          stream_sequence: 0, stream_head_sha256: null, turns: [], has_older: false,
          older_before_sequence: null, has_newer: false, newer_after_sequence: null};
      }
      activityReads++; paths.push(path);
      if (pending) return pending;
      if (readFailure) throw Error('offline');
      // Both routes receive a valid response for their own version on baseline.
      if (url.searchParams.get('action') === 'chat_activity') {
        const {delegated_work, ...legacy} = reply;
        return {...legacy, schema_version: 1};
      }
      return structuredClone(reply);
    }
  },
  orchestratorClient: {async resolveCapsule(id) { return capsule(id); }},
  setTimeoutImpl(fn, delay) { const id = ++timerId; timers.set(id, {fn, delay}); return id; },
  clearTimeoutImpl(id) { timers.delete(id); }
});
const flush = async () => { for (let i = 0; i < 24; i++) await Promise.resolve(); };
const tick = async () => {
  assert.equal(timers.size, 1, 'one shared activity timer');
  const [id, timer] = timers.entries().next().value;
  timers.delete(id); timer.fn(); await flush();
};
const handle = await client.open('main');
let publications = 0;
const unsubscribe = client.subscribe(handle, () => publications++);
const stopWatching = client.watchActivity(handle);
const stopSecond = client.watchActivity(handle);
await tick();
let snapshot = client.state(handle);
assert.equal(snapshot.phase, 'ready', 'valid activity must reconcile normally');
assert.equal(snapshot.sendAllowed, true);
assert.equal(snapshot.stopAllowed, false);
assert.deepEqual(snapshot.delegatedWork, reply.delegated_work, 'team work must be exposed separately from a completed parent turn');
assert.equal(snapshot.activeTurn, null);
assert.deepEqual(snapshot.remoteRequests, []);
assert.ok(paths.every(path => path.startsWith('/orchestrators?action=chat_work_activity&')));
assert.ok(Object.isFrozen(snapshot.delegatedWork));
assert.ok(Object.isFrozen(snapshot.delegatedWork.workflows));
assert.ok(Object.isFrozen(snapshot.delegatedWork.workflows[0]));
const hydrated = transcriptReads;
for (const state of ['queued', 'returning', 'finishing', 'cleanup_required']) {
  reply = activity('main', 'available', [{workflow_id: 'work-a', state}]);
  await tick();
  assert.equal(client.state(handle).delegatedWork.workflows[0].state, state);
  assert.equal(client.state(handle).sendAllowed, true);
  assert.equal(client.state(handle).stopAllowed, false);
}
assert.equal(transcriptReads, hydrated, 'workflow state changes must not hydrate transcript');
reply = activity('main', 'unconfirmed', []);
await tick();
assert.equal(client.state(handle).delegatedWork.state, 'unconfirmed');
assert.equal(client.state(handle).sendAllowed, true, 'delegated uncertainty alone has no chat ownership');
const malformed = [
  {...activity(), capsule_id: 'other'},
  {...activity(), session_id: 'wrong'},
  {...activity(), stream_sequence: -1},
  {...activity(), extra: true},
  activity('main', 'idle'),
  activity('main', 'available', [{workflow_id: 'work-a', state: 'completed'}]),
  activity('main', 'available', [{workflow_id: 'work-a', state: 'working', extra: true}]),
  activity('main', 'available', [{workflow_id: 'work-a', state: 'working'}, {workflow_id: 'work-a', state: 'working'}]),
  activity('main', 'available', [{workflow_id: 'work-z', state: 'working'}, {workflow_id: 'work-a', state: 'working'}]),
  activity('main', 'available', Array.from({length: 17}, (_, i) => ({workflow_id: 'work-' + String(i).padStart(2, '0'), state: 'queued'})))
];
for (const bad of malformed) {
  reply = bad; await tick(); snapshot = client.state(handle);
  assert.equal(snapshot.phase, 'activity_unavailable');
  assert.equal(snapshot.delegatedWork.state, 'unconfirmed');
  assert.equal(snapshot.sendAllowed, false, 'real activity errors preserve chat safety');
  assert.equal(snapshot.stopAllowed, false);
  reply = activity(); await tick();
  assert.equal(client.state(handle).sendAllowed, true);
}
readFailure = true; await tick();
snapshot = client.state(handle);
assert.equal(snapshot.delegatedWork.state, 'unconfirmed');
assert.equal(snapshot.delegatedWork.workflows[0].workflow_id, 'work-a');
assert.equal(snapshot.sendAllowed, false);
readFailure = false; reply = activity(); await tick();
let resolvePending;
pending = new Promise(resolve => { resolvePending = resolve; });
await tick();
stopWatching(); stopSecond(); unsubscribe();
const beforeLate = publications;
const other = await client.open('other');
resolvePending(activity('main', 'available', [])); await flush(); pending = null;
assert.equal(publications, beforeLate, 'switched view receives no late publication');
assert.equal(client.state(handle).delegatedWork.state, 'unconfirmed');
assert.equal(client.state(other).delegatedWork.state, 'unconfirmed');
reply = activity('other');
const unsubscribeOther = client.subscribe(other, () => publications++);
const stopOther = client.watchActivity(other);
await tick();
assert.equal(client.state(other).delegatedWork.workflows.length, 1);
pending = new Promise(resolve => { resolvePending = resolve; });
await tick();
client.disposeAll();
const beforeDisposed = publications;
resolvePending(activity('other', 'available', [])); await flush();
assert.equal(publications, beforeDisposed, 'disposed client receives no late publication');
assert.equal(timers.size, 0);
assert.ok(activityReads > 10);
unsubscribeOther(); stopOther();
'''.replace('UI_URL', json.dumps(ui.as_uri() + '/'))
        result = subprocess.run(
            javascript_test_command() + ['--input-type=module'],
            input=script, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-6000:])
