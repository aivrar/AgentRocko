import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const source = readFileSync(process.env.AR_SCROLL_APP_SOURCE ||
  new URL('../../src/agent_rocko/ui/app.js', import.meta.url), 'utf8');
const start = source.indexOf('  const updateTranscript = (snapshot) => {');
const end = source.indexOf('  const updateConnectionControls = () => {', start);
assert.ok(start >= 0 && end > start);

function fixture() {
  const frames = [];
  let mounted = true, top = 0;
  const transcript = {
    children: [], clientHeight: 180,
    get scrollHeight() { return this.children.reduce((n, child) => n + child.height, 0); },
    get scrollTop() { return top; },
    set scrollTop(value) { top = Math.max(0, Math.min(value, this.scrollHeight - this.clientHeight)); },
    replaceChildren() { this.children = []; },
    append(child) { this.children.push(child); },
  };
  const pending = source.includes('let transcriptFollowPending = false;')
    ? 'let transcriptFollowPending = false;' : '';
  const intent = source.includes('let transcriptScrollEpoch = 0;')
    ? 'let transcriptScrollEpoch = 0; let transcriptExpectedScrollTop = transcript.scrollTop;' : '';
  const update = vm.runInNewContext(`
    let renderedTurns = null, renderedActiveRequestId = null, renderedRemoteSignature = null;
    let activeDraft = null, activeMeta = null;
    ${pending}
    ${intent}
    ${source.slice(start, end)}
    updateTranscript`, {
    transcript, isMounted: () => mounted,
    requestAnimationFrame: fn => frames.push(fn),
    sameConversationTurns: (a, b) => a !== null && a.length === b.length && a.every((v, i) => v === b[i]),
    conversationTurn: turn => ({ height: turn.height }),
  });
  return {
    transcript,
    publish(turns, remoteRequests = []) { update({ turns, activeTurn: null, remoteRequests }); },
    flush() { while (frames.length) frames.shift()(); },
    unmount() { mounted = false; },
  };
}

test('background delivery and activity settlement before one frame keep the latest answer in view', () => {
  const f = fixture(), queued = { height: 240 }, completed = { height: 600 };
  f.publish([queued]); f.flush();
  assert.equal(f.transcript.scrollTop, 60);
  f.publish([queued, completed], [{ request_id: 'delivery', status: 'working' }]);
  f.publish([queued, completed], []);
  f.flush();
  assert.equal(f.transcript.scrollTop, 660, 'the second render must not restore the pre-answer position');
});

test('a reader above the latest message keeps their position across the same update sequence', () => {
  const f = fixture(), first = { height: 240 }, second = { height: 600 };
  f.publish([first, second]); f.flush();
  f.transcript.scrollTop = 20;
  const later = { height: 200 };
  f.publish([first, second, later], [{ request_id: 'delivery', status: 'working' }]);
  f.publish([first, second, later], []); f.flush();
  assert.equal(f.transcript.scrollTop, 20);
});

test('loading earlier history preserves the visible position relative to existing messages', () => {
  const f = fixture(), current = { height: 240 }, older = { height: 120 };
  f.publish([current]); f.flush();
  f.publish([older, current]); f.flush();
  assert.equal(f.transcript.scrollTop, 180);
});

test('unmounted transcript ignores pending scroll callbacks', () => {
  const f = fixture(), current = { height: 240 };
  f.publish([current]); f.flush();
  f.publish([current, { height: 600 }]);
  f.unmount(); f.flush();
  assert.equal(f.transcript.scrollTop, 60);
});

test('reader movement between delivery and settlement supersedes both queued scrolls', () => {
  const f = fixture(), queued = { height: 240 }, completed = { height: 600 };
  f.publish([queued]); f.flush();
  f.publish([queued, completed], [{ request_id: 'delivery', status: 'working' }]);
  f.transcript.scrollTop = 20;
  f.publish([queued, completed], []);
  f.flush();
  assert.equal(f.transcript.scrollTop, 20);
});

test('reader movement after the last render still cancels an already queued follow', () => {
  const f = fixture(), queued = { height: 240 }, completed = { height: 600 };
  f.publish([queued]); f.flush();
  f.publish([queued, completed]);
  f.transcript.scrollTop = 20;
  f.flush();
  assert.equal(f.transcript.scrollTop, 20);
});
