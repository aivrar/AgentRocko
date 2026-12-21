import assert from "node:assert/strict";
import test from "node:test";

import { RecursivePollScheduler } from "../../src/agent_rocko/ui/poll-scheduler.js";

class FakeTimers {
  constructor() {
    this.nextId = 1;
    this.entries = new Map();
  }

  setTimeout(callback, delay) {
    const id = this.nextId++;
    this.entries.set(id, { callback, delay });
    return id;
  }

  clearTimeout(id) {
    this.entries.delete(id);
  }

  take() {
    assert.equal(this.entries.size, 1);
    const [id, entry] = this.entries.entries().next().value;
    this.entries.delete(id);
    return entry;
  }
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((accept, decline) => {
    resolve = accept;
    reject = decline;
  });
  return { promise, resolve, reject };
}

async function settle() {
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
}

test("one recursive timer never overlaps an in-flight task", async () => {
  const timers = new FakeTimers();
  const gate = deferred();
  let calls = 0;
  const scheduler = new RecursivePollScheduler(
    () => {
      calls += 1;
      return gate.promise;
    },
    {
      intervalMs: 1000,
      setTimeoutImpl: timers.setTimeout.bind(timers),
      clearTimeoutImpl: timers.clearTimeout.bind(timers),
      jitterRatio: 0
    }
  );
  scheduler.start();
  const immediate = timers.take();
  assert.equal(immediate.delay, 0);
  immediate.callback();
  await settle();
  assert.equal(calls, 1);
  assert.equal(scheduler.inFlight, true);
  scheduler.start();
  assert.equal(timers.entries.size, 0);
  gate.resolve();
  await settle();
  assert.equal(scheduler.inFlight, false);
  assert.equal(timers.take().delay, 1000);
});

test("failures use bounded backoff and successful work resets it", async () => {
  const timers = new FakeTimers();
  const errors = [];
  let shouldFail = true;
  const scheduler = new RecursivePollScheduler(
    async () => {
      if (shouldFail) throw new Error("temporary");
    },
    {
      intervalMs: 100,
      maximumBackoffMs: 400,
      jitterRatio: 0,
      setTimeoutImpl: timers.setTimeout.bind(timers),
      clearTimeoutImpl: timers.clearTimeout.bind(timers),
      onError: (error) => errors.push(error.message)
    }
  );
  scheduler.start();
  timers.take().callback();
  await settle();
  assert.deepEqual(errors, ["temporary"]);
  const retry = timers.take();
  assert.equal(retry.delay, 200);
  shouldFail = false;
  retry.callback();
  await settle();
  assert.equal(timers.take().delay, 100);
});

test("suspend, resume, and dispose deterministically own their timer", async () => {
  const timers = new FakeTimers();
  let calls = 0;
  const scheduler = new RecursivePollScheduler(
    () => { calls += 1; },
    {
      intervalMs: 500,
      setTimeoutImpl: timers.setTimeout.bind(timers),
      clearTimeoutImpl: timers.clearTimeout.bind(timers),
      jitterRatio: 0
    }
  );
  scheduler.start({ immediate: false });
  assert.equal(timers.entries.size, 1);
  assert.equal(scheduler.suspend(), true);
  assert.equal(timers.entries.size, 0);
  scheduler.resume();
  const immediate = timers.take();
  assert.equal(immediate.delay, 0);
  immediate.callback();
  await settle();
  assert.equal(calls, 1);
  assert.equal(timers.entries.size, 1);
  assert.equal(scheduler.dispose(), true);
  assert.equal(timers.entries.size, 0);
  assert.equal(scheduler.dispose(), false);
  assert.throws(() => scheduler.resume(), /disposed/);
});

test("resume({ immediate: false }) while prior-epoch work is in flight waits intervalMs", async () => {
  const timers = new FakeTimers();
  const gate = deferred();
  const scheduler = new RecursivePollScheduler(() => gate.promise, {
    intervalMs: 1000,
    setTimeoutImpl: timers.setTimeout.bind(timers),
    clearTimeoutImpl: timers.clearTimeout.bind(timers),
    jitterRatio: 0
  });
  scheduler.start();
  timers.take().callback();
  await settle();
  assert.equal(scheduler.inFlight, true);
  assert.equal(scheduler.suspend(), true);
  scheduler.resume({ immediate: false });
  assert.equal(timers.entries.size, 0);
  gate.resolve();
  await settle();
  assert.equal(timers.take().delay, 1000);
});

test("throwing random() callback falls back to midpoint jitter instead of stalling", async () => {
  const timers = new FakeTimers();
  const scheduler = new RecursivePollScheduler(
    async () => { throw new Error("boom"); },
    {
      intervalMs: 200,
      maximumBackoffMs: 800,
      jitterRatio: 0.2,
      random: () => { throw new Error("bad rng"); },
      setTimeoutImpl: timers.setTimeout.bind(timers),
      clearTimeoutImpl: timers.clearTimeout.bind(timers)
    }
  );
  scheduler.start();
  timers.take().callback();
  await settle();
  assert.equal(timers.take().delay, 400);
});
