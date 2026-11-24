import assert from 'node:assert/strict';
import test from 'node:test';
import {observeSelectedTabVisibility, revealSelectedTab} from '../../src/agent_rocko/ui/secondary-tab-visibility.js';

test('selected tab remains visible when the status chip narrows the rail, without changing focus', () => {
  let callback;
  let observed;
  let disconnected = false;
  class Observer {
    constructor(notify) { callback = notify; }
    observe(node) { observed = node; }
    disconnect() { disconnected = true; }
  }
  let right = 884;
  let offset = 575;
  const active = {isConnected: true, getBoundingClientRect() {
    return {left: 260 + offset - rail.scrollLeft, right: 341 + offset - rail.scrollLeft};
  }};
  const rail = {isConnected: true, scrollLeft: 0,
    querySelector() { return active; },
    getBoundingClientRect() { return {left: 260, right, width: right - 260}; }};
  const observer = observeSelectedTabVisibility(rail, Observer);
  assert.equal(observed, rail);
  revealSelectedTab(rail);
  assert.ok(active.getBoundingClientRect().right <= right);
  for (right of [874, 681]) {
    callback();
    assert.ok(active.getBoundingClientRect().right <= right);
    assert.ok(active.getBoundingClientRect().left >= 260);
  }
  // A later selection must use the current tab rather than a retained old node.
  offset = 4;
  callback();
  assert.equal(active.getBoundingClientRect().left, 260);
  rail.isConnected = false;
  const previous = rail.scrollLeft;
  right = 300;
  callback();
  assert.equal(rail.scrollLeft, previous);
  observer.disconnect();
  assert.equal(disconnected, true);
});

test('a hidden or unavailable rail does not scroll or require an observer', () => {
  const rail = {isConnected: true, scrollLeft: 7,
    querySelector() { return {isConnected: true, getBoundingClientRect: () => ({left: -100, right: 100})}; },
    getBoundingClientRect: () => ({left: 0, right: 0, width: 0})};
  revealSelectedTab(rail);
  assert.equal(rail.scrollLeft, 7);
  assert.equal(observeSelectedTabVisibility(rail, null), null);
  assert.equal(observeSelectedTabVisibility(null), null);
});
