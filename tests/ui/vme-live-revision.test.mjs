import assert from "node:assert/strict";
import test from "node:test";
import {createProjectRevisionWatch} from "../../src/agent_rocko/ui/project-workspaces.js";

const loaded = (revision = 1, selector = {kind: "named", name: "Story"}) =>
  ({selector, revision, change_token: `token-${revision}`, project: {revision}});
const page = (events = [], extra = {}) => ({event_page: {
  generation: "generation-1", next_cursor: 2, has_more: false,
  replacement_snapshot: null, events, ...extra
}});
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
};
function harness(client = {}) {
  const state = {loaded: loaded(), visible: true, editable: true};
  const jobs = new Map(), applied = [], errors = [], reads = [];
  let next = 0;
  const watch = createProjectRevisionWatch({
    client: {
      async timelineEvents(selector, options) { reads.push({selector, options}); return page(); },
      async loadProject() { throw new Error("Unexpected reload"); },
      ...client
    },
    getLoaded: () => state.loaded, canApply: () => state.editable,
    visible: () => state.visible,
    apply: value => { state.loaded = value; applied.push(value); },
    onError: error => errors.push(error),
    schedule: (fn, delay) => { const id = ++next; jobs.set(id, {fn, delay}); return id; },
    unschedule: id => jobs.delete(id)
  });
  async function tick(expectedDelay) {
    assert.equal(jobs.size, 1, "a view must have just one scheduled observation");
    const [id, job] = jobs.entries().next().value;
    jobs.delete(id);
    if (expectedDelay !== undefined) assert.equal(job.delay, expectedDelay);
    await job.fn();
  }
  return {state, jobs, applied, errors, reads, watch, tick};
}

test("idle and historical events advance the cursor without reloading or redrawing", async () => {
  const h = harness();
  h.watch.start(); h.watch.start();
  await h.tick(0); await h.tick(3000);
  assert.equal(h.reads.length, 2);
  assert.equal(h.reads[1].options.afterCursor, 2);
  assert.equal(h.reads[1].options.generation, "generation-1");
  assert.deepEqual(h.applied, []);
  h.watch.stop(); assert.equal(h.jobs.size, 0);
});

test("an API edit reloads once and preserves independent cursors in two open views", async () => {
  let revision = 2, reloads = 0;
  const client = {
    async timelineEvents() { return page([{project_revision: revision}]); },
    async loadProject() { reloads += 1; return loaded(revision, {name: "Story", kind: "named"}); }
  };
  const a = harness(client), b = harness(client);
  a.watch.start(); b.watch.start();
  await a.tick(); await b.tick();
  assert.equal(reloads, 2);
  assert.equal(a.state.loaded.revision, 2); assert.equal(b.state.loaded.revision, 2);
  await a.tick(); await b.tick();
  assert.equal(reloads, 2, "historical revisions need no project fetch");
  revision = 3;
  await a.tick(); await b.tick();
  assert.equal(reloads, 4);
  a.watch.stop(); b.watch.stop();
});

test("a busy, hidden or focused editor leaves the cursor untouched until it can safely apply", async () => {
  const h = harness(); h.watch.start();
  h.state.editable = false; await h.tick(); assert.equal(h.reads.length, 0);
  h.state.editable = true; h.state.visible = false; await h.tick(); assert.equal(h.reads.length, 0);
  h.state.visible = true; await h.tick(); assert.equal(h.reads[0].options.afterCursor, 0);
  h.watch.stop();
});

test("manual revision changes discard an in-flight observation without consuming its cursor", async () => {
  const pending = deferred(); let first = true;
  const h = harness({async timelineEvents(selector, options) {
    h.reads.push({selector, options});
    if (first) {first = false; return pending.promise;}
    return page();
  }});
  h.watch.start(); const read = h.tick();
  h.state.loaded = loaded(7); pending.resolve(page([{project_revision: 2}]));
  await read; await h.tick();
  assert.equal(h.reads[1].options.afterCursor, 0);
  assert.deepEqual(h.applied, []);
  h.watch.stop();
});

test("changing view or stopping aborts a pending reload and ignores its late result", async () => {
  const pending = deferred(); let signal;
  const h = harness({
    async timelineEvents() {return page([{project_revision: 2}]);},
    async loadProject(selector, options) {signal = options.signal; return pending.promise;}
  });
  h.watch.start(); const reading = h.tick();
  await Promise.resolve(); await Promise.resolve();
  assert.ok(signal);
  h.watch.stop(); assert.equal(signal.aborted, true);
  pending.resolve(loaded(2)); await reading;
  assert.deepEqual(h.applied, []); assert.equal(h.jobs.size, 0);
});

test("evicted cursors reload from the replacement page and drain remaining pages", async () => {
  let call = 0;
  const h = harness({
    async timelineEvents() {
      return ++call === 1 ? page([], {replacement_snapshot: loaded(9), has_more: true}) : page();
    },
    async loadProject() {return loaded(9);}
  });
  h.watch.start(); await h.tick(); await h.tick(0);
  assert.equal(h.state.loaded.revision, 9); assert.equal(h.applied.length, 1);
  h.watch.stop();
});

test("errors back off, then recover, without replacing an edited view", async () => {
  let fail = true;
  const h = harness({async timelineEvents() {
    if (fail) {fail = false; throw new Error("network unavailable");}
    return page();
  }});
  h.watch.start(); await h.tick();
  assert.equal(h.errors[0].message, "network unavailable");
  await h.tick(15000); assert.equal(h.errors.at(-1), null);
  h.watch.stop();
});

test("a late failure never redraws a different project or a focused form", async () => {
  const pending = deferred();
  const h = harness({async timelineEvents() {return pending.promise;}});
  h.watch.start(); const reading = h.tick();
  h.state.editable = false; pending.reject(new Error("old request failed"));
  await reading; assert.deepEqual(h.errors, []);
  h.watch.stop();
});
